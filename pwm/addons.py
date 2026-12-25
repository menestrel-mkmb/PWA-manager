"""Storage de add-ons (uBlock) — Plano A de docs/scripts-tab-enhanced-v2.md.

Formato no disco (confirmado por engenharia reversa + StructuredClone.cpp):

- `object_data.key` = bytes da chave +1 (obfuscação da Gecko); leitura −1;
- `object_data.data` = stream Snappy (varint inicial = tamanho original) do
  structured clone do SpiderMonkey (JS_STRUCTURED_CLONE_VERSION 5+);
- clone = [par HEADER (data=3)] + pares do valor, em pares de 8 bytes
  (u64 LE: data u32 + tag u32; double escrito como 8 bytes crus);
- string latin1: par STRING com data = len | 0x80000000 e chars latin1;
  string two-byte: data = len (em code units) e chars UTF-16LE;
- `data` INTEGER 4294967296 = blob externo em `idb/.files/` (cache do uBlock)
  — pulado no export e no import (A2).

Subconjunto decode/encode (A4): string, number, bool, null, array, object e
Date (Date ⇔ wrapper `{"$date": "<ISO 8601 UTC>"}` no JSON do envelope).
Strings são re-encodadas como latin1 quando possível — canonicamente
equivalentes (a escolha latin1/two-byte é interna do SM e invisível ao
addon). Import sempre com backup raw anterior (A1), escrita, re-verificação
(A3) e rollback automático em divergência.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import struct
import tempfile
import zipfile
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from pwm import config, external, policy, profiles_io
from pwm.errors import PwmError
from pwm.logging_config import get_logger
from pwm.oplock import profile_ops
from pwm.paths import InvalidPathError, safe_component

log = get_logger("addons")

FORMAT = "pwm-addon-storage"
FORMAT_VERSION = 2
LEGACY_FORMAT_VERSIONS = (1,)
STORE_NAME = "storage-local-data"
SYNC_DB_NAME = "storage-sync-v2.sqlite"
CACHE_REASON = "cache-blob"
CLONE_UNSUPPORTED_REASON = "unsupported-clone"
SYNC_UNREADABLE_REASON = "sync-unreadable"
# A2: cache é tudo sob /cache/ e /filters/ (inline ou blob externo) — o addon
# rebaixa/recompila esses dados, então não vai para o envelope.
CACHE_PREFIXES = ("/cache/", "/filters/")
DATE_KEY = "$date"
HISTORY_LIMIT = 20
# Retenção dos backups raw por (perfil, addon). O rollback só lista o que
# existe; 5 cobre o uso normal e impede o crescimento sem fim.
ADDON_BACKUP_KEEP = 5
ADDON_TAR_AES_SUFFIX = ".tar.aes"

# Seed de instalação (docs/addons-ui-v2.md, D6): o store `storage.local` da
# Gecko vive em `storage/default/moz-extension+++<uuid>^userContextId=…/idb/`
# com NOME DE ARQUIVO CONSTANTE (derivado do nome do db, não da origin —
# confirmado em todos os perfis reais) e pragmas fixos (user_version/WAL/
# auto_vacuum capturados de store real em 2026-10-08).
UUIDS_PREF = "extensions.webextensions.uuids"
_UUIDS_RE = re.compile(r'user_pref\("extensions\.webextensions\.uuids",\s*"(.*)"\);')
GECKO_DB_NAME = "3647222921wleabcEoxlt-eengsairo.sqlite"
_GECKO_SUFFIX = "^userContextId=4294967295"
_GECKO_USER_VERSION = 416

_GECKO_IDB_SCHEMA = """
CREATE TABLE database( name TEXT PRIMARY KEY, origin TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 0, last_vacuum_time INTEGER NOT NULL DEFAULT 0, last_analyze_time INTEGER NOT NULL DEFAULT 0, last_vacuum_size INTEGER NOT NULL DEFAULT 0) WITHOUT ROWID;
CREATE TABLE file (id INTEGER PRIMARY KEY, refcount INTEGER NOT NULL);
CREATE TABLE object_store( id INTEGER PRIMARY KEY, auto_increment INTEGER NOT NULL DEFAULT 0, name TEXT NOT NULL, key_path TEXT);
CREATE TABLE object_store_index( id INTEGER PRIMARY KEY, object_store_id INTEGER NOT NULL, name TEXT NOT NULL, key_path TEXT NOT NULL, unique_index INTEGER NOT NULL, multientry INTEGER NOT NULL, locale TEXT, is_auto_locale BOOLEAN NOT NULL, FOREIGN KEY (object_store_id) REFERENCES object_store(id) );
CREATE TABLE object_data( object_store_id INTEGER NOT NULL, key BLOB NOT NULL, index_data_values BLOB DEFAULT NULL, file_ids TEXT, data BLOB NOT NULL, PRIMARY KEY (object_store_id, key), FOREIGN KEY (object_store_id) REFERENCES object_store(id) ) WITHOUT ROWID;
CREATE TABLE index_data( index_id INTEGER NOT NULL, value BLOB NOT NULL, object_data_key BLOB NOT NULL, object_store_id INTEGER NOT NULL, value_locale BLOB, PRIMARY KEY (index_id, value, object_data_key), FOREIGN KEY (index_id) REFERENCES object_store_index(id) , FOREIGN KEY (object_store_id, object_data_key) REFERENCES object_data(object_store_id, key) ) WITHOUT ROWID;
CREATE TABLE unique_index_data( index_id INTEGER NOT NULL, value BLOB NOT NULL, object_store_id INTEGER NOT NULL, object_data_key BLOB NOT NULL, value_locale BLOB, PRIMARY KEY (index_id, value), FOREIGN KEY (index_id) REFERENCES object_store_index(id) , FOREIGN KEY (object_store_id, object_data_key) REFERENCES object_data(object_store_id, key) ) WITHOUT ROWID;
CREATE INDEX index_data_value_locale_index ON index_data (index_id, value_locale, object_data_key, value) WHERE value_locale IS NOT NULL;
CREATE INDEX unique_index_data_value_locale_index ON unique_index_data (index_id, value_locale, object_data_key, value) WHERE value_locale IS NOT NULL;
CREATE TRIGGER file_update_trigger AFTER UPDATE ON file FOR EACH ROW WHEN NEW.refcount = 0 BEGIN DELETE FROM file WHERE id = OLD.id; END;
CREATE TRIGGER object_data_delete_trigger AFTER DELETE ON object_data FOR EACH ROW WHEN OLD.file_ids IS NOT NULL BEGIN SELECT update_refcount(OLD.file_ids, NULL); END;
CREATE TRIGGER object_data_insert_trigger AFTER INSERT ON object_data FOR EACH ROW WHEN NEW.file_ids IS NOT NULL BEGIN SELECT update_refcount(NULL, NEW.file_ids); END;
CREATE TRIGGER object_data_update_trigger AFTER UPDATE OF file_ids ON object_data FOR EACH ROW WHEN OLD.file_ids IS NOT NULL OR NEW.file_ids IS NOT NULL BEGIN SELECT update_refcount(OLD.file_ids, NEW.file_ids); END;
"""

# ------------------------------------------------------------------ codec SM

_SCTAG_HEADER = 0xFFF10000
_SCTAG_NULL = 0xFFFF0000
_SCTAG_UNDEF = 0xFFFF0001
_SCTAG_BOOL = 0xFFFF0002
_SCTAG_INT32 = 0xFFFF0003
_SCTAG_STRING = 0xFFFF0004
_SCTAG_DATE = 0xFFFF0005
_SCTAG_ARRAY = 0xFFFF0007
_SCTAG_OBJECT = 0xFFFF0008
_SCTAG_ENDKEYS = 0xFFFF0013
_SCTAG_FLOAT_MAX = 0xFFF00000

_INT32_MIN = -(2**31)
_INT32_MAX = 2**31 - 1


class _SCError(Exception):
    pass


class AddonError(PwmError, ValueError):
    """Envelope/store inválido — mesmo espelho de ScriptError (400 na API)."""

    code = "addons.invalid_request"
    default_message = "Invalid add-on data."
    backup_ts: str | None = None


def _pair(data: int, tag: int) -> bytes:
    return struct.pack("<Q", ((tag & 0xFFFFFFFF) << 32) | (data & 0xFFFFFFFF))


def _read_pair(d: bytes, pos: int) -> tuple[int, int, int]:
    if pos + 8 > len(d):
        raise _SCError(f"truncated pair @{pos}")
    u = struct.unpack_from("<Q", d, pos)[0]
    return u & 0xFFFFFFFF, u >> 32, pos + 8


def _pad8(n: int) -> int:
    return (8 - (n % 8)) % 8


def _iso_from_ms(ms: float) -> str:
    dt = datetime.fromtimestamp(ms / 1000.0, tz=UTC)
    if ms % 1000 == 0:
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{int(ms) % 1000:03d}Z"


def _ms_from_iso(iso: str) -> float:
    s = iso[:-1] + "+00:00" if iso.endswith("Z") else iso
    return datetime.fromisoformat(s).timestamp() * 1000.0


def _read_string(data: int, d: bytes, pos: int) -> tuple[str, int]:
    """Par STRING decodificado (bit 31 = latin1, bit 30 = useBuffer)."""
    if data & 0x40000000:  # useBuffer só existe em clone in-memory
        raise _SCError(f"string with useBuffer @{pos - 8}")
    latin1 = bool(data & 0x80000000)
    n = data & 0x3FFFFFFF
    nbytes = n if latin1 else 2 * n
    if pos + nbytes > len(d):
        raise _SCError(f"truncated string @{pos}")
    try:
        if latin1:
            s = d[pos : pos + n].decode("latin1")
        else:
            try:
                s = d[pos : pos + nbytes].decode("utf-16-le")
            except UnicodeDecodeError:
                s = d[pos : pos + nbytes].decode("utf-16-le", "surrogatepass")
    except Exception as e:
        raise _SCError(f"invalid string @{pos}") from e
    return s, pos + nbytes + _pad8(nbytes)


def decode_value(d: bytes, pos: int, depth: int = 0) -> tuple[Any, int]:
    """Lê UM valor do subconjunto a partir de `pos`; retorna (valor, fim)."""
    if depth > 64:
        raise _SCError("depth")
    data, tag, pos = _read_pair(d, pos)
    if tag < _SCTAG_FLOAT_MAX:
        # double: os 8 bytes do par são o próprio double
        return struct.unpack("<d", struct.pack("<Q", (tag << 32) | data))[0], pos
    if tag == _SCTAG_NULL:
        return None, pos
    if tag == _SCTAG_UNDEF:
        raise _SCError(f"undefined outside subset @{pos - 8}")
    if tag == _SCTAG_BOOL:
        return bool(data), pos
    if tag == _SCTAG_INT32:
        return data if data < 0x80000000 else data - 0x100000000, pos
    if tag == _SCTAG_STRING:
        return _read_string(data, d, pos)
    if tag == _SCTAG_DATE:
        if pos + 8 > len(d):
            raise _SCError(f"truncated date @{pos}")
        ms = struct.unpack_from("<d", d, pos)[0]
        return {DATE_KEY: _iso_from_ms(ms)}, pos + 8
    if tag in (_SCTAG_ARRAY, _SCTAG_OBJECT):
        items: list[tuple[Any, Any]] = []
        while True:
            kdata, ktag, kpos = _read_pair(d, pos)
            if ktag == _SCTAG_ENDKEYS:
                pos = kpos
                break
            if ktag == _SCTAG_INT32:  # índice (array)
                key: Any = kdata if kdata < 0x80000000 else kdata - 0x100000000
                pos = kpos
            elif ktag == _SCTAG_STRING:
                key, pos = _read_string(kdata, d, kpos)
            else:
                raise _SCError(f"key tag {ktag:#010x} @{pos}")
            val, pos = decode_value(d, pos, depth + 1)
            items.append((key, val))
        if tag == _SCTAG_ARRAY:
            if data != len(items):
                raise _SCError(f"array {data} != {len(items)} items @{pos}")
            return [v for _, v in items], pos
        return {k: v for k, v in items}, pos
    raise _SCError(f"tag outside subset {tag:#010x} @{pos - 8}")


def decode_clone(raw: bytes) -> Any:
    """Clone SM completo → valor (exige par HEADER inicial)."""
    _data, tag, pos = _read_pair(raw, 0)
    if tag != _SCTAG_HEADER:
        raise _SCError(f"clone without header (tag {tag:#010x})")
    val, end = decode_value(raw, pos)
    if end != len(raw):
        raise _SCError(f"bytes remaining after value: {len(raw) - end}")
    return val


def _encode_string(s: str) -> bytes:
    try:
        b = s.encode("latin1")
        return _pair(len(b) | 0x80000000, _SCTAG_STRING) + b + b"\x00" * _pad8(len(b))
    except UnicodeEncodeError:
        b = s.encode("utf-16-le")
        return _pair(len(b) // 2, _SCTAG_STRING) + b + b"\x00" * _pad8(len(b))


def _encode(v: Any) -> bytes:
    if isinstance(v, bool):
        return _pair(1 if v else 0, _SCTAG_BOOL)
    if isinstance(v, int):
        if _INT32_MIN <= v <= _INT32_MAX:
            return _pair(v & 0xFFFFFFFF, _SCTAG_INT32)
        return struct.pack("<d", float(v))
    if isinstance(v, float):
        return struct.pack("<d", v)
    if isinstance(v, str):
        return _encode_string(v)
    if v is None:
        return _pair(0, _SCTAG_NULL)
    if isinstance(v, dict):
        if set(v.keys()) == {DATE_KEY}:
            return _pair(0, _SCTAG_DATE) + struct.pack(
                "<d", float(_ms_from_iso(v[DATE_KEY]))
            )
        out = [_pair(0, _SCTAG_OBJECT)]
        for k, val in v.items():
            out.append(_encode_string(k))
            out.append(_encode(val))
        out.append(_pair(0, _SCTAG_ENDKEYS))
        return b"".join(out)
    if isinstance(v, list):
        out = [_pair(len(v), _SCTAG_ARRAY)]
        for i, val in enumerate(v):
            out.append(_pair(i, _SCTAG_INT32))
            out.append(_encode(val))
        out.append(_pair(0, _SCTAG_ENDKEYS))
        return b"".join(out)
    raise _SCError(f"value outside subset: {type(v).__name__}")




# ------------------------------------------------------------------- snappy


def _varint(d: bytes, i: int) -> tuple[int, int]:
    r, shift = 0, 0
    while True:
        c = d[i]
        i += 1
        r |= (c & 0x7F) << shift
        if not c & 0x80:
            return r, i
        shift += 7


def snappy_decompress(blob: bytes) -> bytes:
    """Snappy raw-format (o mesmo que o Gecko usa para `object_data.data`)."""
    expected, i = _varint(blob, 0)
    out = bytearray()
    n = len(blob)
    while i < n:
        tag = blob[i]
        i += 1
        kind = tag & 3
        if kind == 0:  # literal
            low5 = tag >> 2
            if low5 < 60:
                ln = low5 + 1
            else:
                extra = low5 - 59
                if i + extra > n:
                    raise _SCError("snappy: truncated literal")
                ln = int.from_bytes(blob[i : i + extra], "little") + 1
                i += extra
            if i + ln > n:
                raise _SCError("snappy: truncated literal")
            out += blob[i : i + ln]
            i += ln
        else:
            if kind == 1:
                ln = 4 + ((tag >> 2) & 7)
                off = ((tag >> 5) << 8) | blob[i]
                i += 1
            elif kind == 2:
                ln = (tag >> 2) + 1
                off = int.from_bytes(blob[i : i + 2], "little")
                i += 2
            else:
                ln = (tag >> 2) + 1
                off = int.from_bytes(blob[i : i + 4], "little")
                i += 4
            start = len(out) - off
            if start < 0:
                raise _SCError("snappy: negative copy offset")
            if off >= ln:
                out += out[start : start + ln]
            else:
                for k in range(ln):
                    out.append(out[start + k])
    if len(out) != expected:
        raise _SCError(f"snappy: size {len(out)} != {expected}")
    return bytes(out)


def snappy_compress(raw: bytes) -> bytes:
    """Compressão literal-only: stream Snappy válido, sem dependências.

    O Gecko descomprime qualquer stream válido; byte-identidade com o
    RawCompress do libsnappy não é necessária (A3 verifica por re-leitura
    canônica, não por bytes).
    """
    out = bytearray()
    v = len(raw)
    while True:
        b = v & 0x7F
        v >>= 7
        out.append(b | 0x80 if v else b)
        if not v:
            break
    i = 0
    n = len(raw)
    while i < n:
        chunk = raw[i : i + 60]
        ln = len(chunk)
        out.append((ln - 1) << 2)  # tag literal: len-1 nos bits 2..4
        out += chunk
        i += ln
    return bytes(out)


# ------------------------------------------------------------------ canônico


def canonical(value: Any) -> Any:
    """Forma canônica p/ comparação (Date → ms epoch float)."""
    if isinstance(value, dict):
        if set(value.keys()) == {DATE_KEY}:
            return float(_ms_from_iso(value[DATE_KEY]))
        return {k: canonical(v) for k, v in value.items()}
    if isinstance(value, list):
        return [canonical(v) for v in value]
    return value


def obfuscate(key: str) -> bytes:
    """Chave real → bytes da coluna `key` (+1 por byte)."""
    return bytes(ord(c) + 1 for c in key)


def deobfuscate(key: bytes) -> str:
    """Coluna `key` → chave real (−1 por byte)."""
    return "".join(chr(b - 1) for b in key)


# ----------------------------------------------------------- store da Gecko


def _parse_uuids(escaped: str) -> dict[str, str]:
    """Desfaz o escape do literal prefs.js e parseia o mapa JSON."""
    try:
        return json.loads(json.loads(f'"{escaped}"'))
    except ValueError:
        return {}


def _uuids_literal(mapping: dict[str, str]) -> str:
    """Linha `user_pref` do mapa de uuids (escape JS do valor JSON)."""
    inner = json.dumps(mapping, ensure_ascii=False)
    escaped = inner.replace("\\", "\\\\").replace('"', '\\"')
    return f'user_pref("{UUIDS_PREF}", "{escaped}");'


def _atomic_write_text(path: Path, text: str, mode: int = 0o600) -> None:
    """Escrita atômica (tempfile + os.replace) — padrão de persist_envelope."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _uuid_for_addon(profile_dir: Path, addon_id: str) -> str | None:
    prefs = profile_dir / "prefs.js"
    if not prefs.is_file():
        return None
    text = prefs.read_text(encoding="utf-8", errors="replace")
    m = _UUIDS_RE.search(text)
    if not m:
        return None
    return _parse_uuids(m.group(1)).get(addon_id)


def _storage_dirs(profile_dir: Path, uuid: str) -> list[Path]:
    root = profile_dir / "storage" / "default"
    dirs = sorted(root.glob(f"moz-extension+++{uuid}*"))
    # A store `storage-local-data` observada vive no diretório particionado
    # (^userContextId=4294967295); esse variante tem precedência.
    dirs.sort(key=lambda p: (not p.name.endswith("^userContextId=4294967295"), p.name))
    return [d for d in dirs if d.is_dir()]


def _stores_in_db(db_path: Path) -> dict[int, str]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return dict(con.execute("SELECT id, name FROM object_store").fetchall())
    finally:
        con.close()


def resolve_store(profile_dir: Path, addon_id: str) -> tuple[Path, int]:
    """Acha o DB + store_id de `storage-local-data` do addon."""
    uuid = _uuid_for_addon(profile_dir, addon_id)
    if uuid is None:
        raise AddonError(
            code="addons.store.uuid_missing", params={"addon": addon_id}
        )
    idb_dirs = []
    for d in _storage_dirs(profile_dir, uuid):
        idb = d / "idb"
        if idb.is_dir():
            idb_dirs.append(idb)
    if not idb_dirs:
        raise AddonError(
            code="addons.store.idb_missing",
            params={"addon": addon_id, "profile": profile_dir},
        )
    for idb in idb_dirs:
        for db_path in sorted(idb.glob("*.sqlite")):
            try:
                stores = _stores_in_db(db_path)
            except sqlite3.Error as e:
                log.debug("unreachable idb (%s): %s", db_path.name, e)
                continue
            for sid, name in stores.items():
                if name == STORE_NAME:
                    return db_path, sid
    raise AddonError(
        code="addons.store.not_found",
        params={"addon": addon_id, "store": STORE_NAME},
    )


def _open_ro(db_path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)


_EXTERNAL = object()
_UNREADABLE = object()


def read_records(db_path: Path, store_id: int) -> Iterator[tuple[str, Any, str | None]]:
    """Lê e decodifica os registros do store (read-only).

    `key` já deobfuscada; `data` decodificado do subconjunto (A4);
    `_EXTERNAL` para blob externo (`data` INTEGER/`file_ids` — cache, A2) e
    para prefixos de cache (sem tentar decodificar); `_UNREADABLE` para
    clone fora do subconjunto, que o export registra em `skipped`.
    """
    con = _open_ro(db_path)
    try:
        rows = con.execute(
            "SELECT key, data, file_ids FROM object_data"
            " WHERE object_store_id = ? ORDER BY key",
            (store_id,),
        ).fetchall()
    finally:
        con.close()
    for key_bytes, data, file_ids in rows:
        key = deobfuscate(key_bytes)
        if key.startswith(CACHE_PREFIXES) or isinstance(data, int) or (
            file_ids is not None and file_ids != ""
        ):
            yield key, _EXTERNAL, file_ids
            continue
        try:
            val = decode_clone(snappy_decompress(data))
        except _SCError:
            yield key, _UNREADABLE, file_ids
            continue
        yield key, val, file_ids


# ----------------------------------------------------- storage.sync (v2)
# Firefox persiste `browser.storage.sync` em `<profile>/storage-sync-v2.sqlite`
# (tabela storage_sync_data: ext_id -> data JSON). Dark Reader guarda a config
# principal lá; storage.local só tem chaves locais. O envelope v2 carrega as
# duas áreas (`keys` = local, `sync_keys` = sync).

_SYNC_SCHEMA = """
CREATE TABLE IF NOT EXISTS storage_sync_data (
    ext_id TEXT NOT NULL PRIMARY KEY,
    data TEXT,
    sync_change_counter INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS storage_sync_mirror (
    guid TEXT NOT NULL PRIMARY KEY,
    ext_id TEXT UNIQUE,
    data TEXT,
    CHECK((ext_id IS NULL AND data IS NULL) OR (ext_id IS NOT NULL AND data IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value NOT NULL
) WITHOUT ROWID;
"""


def _sync_db_path(profile_dir: Path) -> Path:
    return profile_dir / SYNC_DB_NAME


def _json_key(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _load_sync_data(profile_dir: Path, addon_id: str) -> dict:
    """Lê o objeto storage.sync do addon; {} se ausente (nunca cria o DB)."""
    path = _sync_db_path(profile_dir)
    if not path.is_file():
        return {}
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            has = con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table'"
                " AND name='storage_sync_data'"
            ).fetchone()
            if not has:
                return {}
            row = con.execute(
                "SELECT data FROM storage_sync_data WHERE ext_id = ?",
                (addon_id,),
            ).fetchone()
        finally:
            con.close()
    except sqlite3.Error as e:
        raise AddonError(code="addons.store.sync_unreadable") from e
    if not row or row[0] is None:
        return {}
    try:
        data = json.loads(row[0])
    except (TypeError, ValueError) as e:
        raise AddonError(code="addons.store.sync_unreadable") from e
    if not isinstance(data, dict):
        raise AddonError(code="addons.store.sync_unreadable")
    return data


def _ensure_sync_schema(con: sqlite3.Connection) -> None:
    con.executescript(_SYNC_SCHEMA)


def _write_sync_keys(
    profile_dir: Path, addon_id: str, wanted: dict[str, Any]
) -> dict[str, int]:
    """Upsert das chaves de storage.sync (merge no objeto existente)."""
    if not wanted:
        return {"written": 0, "kept": 0}
    path = _sync_db_path(profile_dir)
    con = sqlite3.connect(path)
    try:
        _ensure_sync_schema(con)
        row = con.execute(
            "SELECT data, sync_change_counter FROM storage_sync_data"
            " WHERE ext_id = ?",
            (addon_id,),
        ).fetchone()
        existing: dict[str, Any] = {}
        if row and row[0] is not None:
            try:
                loaded = json.loads(row[0])
            except (TypeError, ValueError) as e:
                raise AddonError(code="addons.store.sync_unreadable") from e
            if not isinstance(loaded, dict):
                raise AddonError(code="addons.store.sync_unreadable")
            existing = loaded
        written = kept = 0
        merged = dict(existing)
        for key, value in wanted.items():
            if key in existing and _json_key(existing[key]) == _json_key(value):
                kept += 1
                continue
            merged[key] = value
            written += 1
        if written:
            counter = int(row[1]) + 1 if row and row[1] is not None else 1
            con.execute(
                "INSERT INTO storage_sync_data (ext_id, data, sync_change_counter)"
                " VALUES (?, ?, ?)"
                " ON CONFLICT(ext_id) DO UPDATE SET"
                " data = excluded.data, sync_change_counter = excluded.sync_change_counter",
                (addon_id, json.dumps(merged, ensure_ascii=False), counter),
            )
            con.commit()
        return {"written": written, "kept": kept}
    finally:
        con.close()


def _verify_sync_keys(
    profile_dir: Path, addon_id: str, wanted: dict[str, Any]
) -> list[str]:
    if not wanted:
        return []
    try:
        current = _load_sync_data(profile_dir, addon_id)
    except AddonError:
        return [f"sync:{key}" for key in wanted]
    return [
        f"sync:{key}"
        for key, value in wanted.items()
        if key not in current or _json_key(current[key]) != _json_key(value)
    ]


# ------------------------------------------------------------ backup raw (A1)


def _backup_base(profile_id: str, addon_id: str, ts: str) -> Path:
    return (
        config.BACKUP_DIR / "addon-store" / profile_id / addon_id.replace("/", "_") / ts
    )


def _prune_addon_backups(profile_id: str, addon_id: str) -> list[Path]:
    """Mantém os últimos ADDON_BACKUP_KEEP grupos (`<ts>/` ou `<ts>.tar.aes`).

    O selo dos metadados troca o diretório pelo `.tar.aes`; agrupar pelo nome
    sem o sufixo garante que o par não fique órfão.
    """
    root = (
        config.BACKUP_DIR / "addon-store" / profile_id / addon_id.replace("/", "_")
    )
    if not root.is_dir():
        return []
    groups: dict[str, list[Path]] = {}
    for entry in root.iterdir():
        key = entry.name.removesuffix(ADDON_TAR_AES_SUFFIX)
        groups.setdefault(key, []).append(entry)
    removed: list[Path] = []
    for key in sorted(groups)[:-ADDON_BACKUP_KEEP]:
        for path in groups[key]:
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink(missing_ok=True)
            removed.append(path)
    return removed


def _firefox_version(profile_dir: Path) -> str | None:
    ini = profile_dir / "compatibility.ini"
    if not ini.is_file():
        return None
    for line in ini.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("LastVersion="):
            return line.split("=", 1)[1].split("/")[0]
    return None


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _envelope_hash(envelope: dict) -> str:
    return hashlib.sha256(
        json.dumps(envelope, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def backup_store(
    profile_id: str,
    addon_id: str,
    profile_dir: Path,
    dirs: list[Path],
    envelope: dict,
    extra_files: list[Path] | None = None,
) -> Path:
    """Cópia byte a byte dos diretórios do store (A1) + arquivos extras
    (ex.: storage-sync-v2.sqlite) + manifest.json.

    Retorna o diretório do backup (`.../<ts>/`); o manifest amarra
    backup ↔ import pelo hash canônico do envelope.
    """
    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    base = _backup_base(profile_id, addon_id, ts)
    # R5 (docs/addons-ui-v2.md): ts tem resolução de 1 s — duas ações no mesmo
    # perfil no mesmo segundo colidiriam; sufixo mantém o rollback por nome.
    n = 0
    while base.exists():
        n += 1
        base = _backup_base(profile_id, addon_id, f"{ts}-{n}")
    base.mkdir(parents=True, mode=0o700)
    files_meta: list[dict] = []
    roots = [str(d.relative_to(profile_dir)) for d in dirs]
    for d in dirs:
        # árvore do backup = caminhos relativos ao perfil (igual ao manifest)
        dest_root = base / d.relative_to(profile_dir)
        dest_root.mkdir(parents=True)
        for src in sorted(d.rglob("*")):
            if src.is_symlink():
                continue
            rel = src.relative_to(d)
            dst = dest_root / rel
            if src.is_dir():
                dst.mkdir(parents=True, exist_ok=True)
                continue
            if not src.is_file():
                continue
            shutil.copy2(src, dst)
            files_meta.append(
                {
                    "path": str(src.relative_to(profile_dir)),
                    "size": dst.stat().st_size,
                    "sha256": _sha256(dst),
                }
            )
    seen = {meta["path"] for meta in files_meta}
    absent: list[str] = []
    for extra in extra_files or ():
        extra_rel = str(extra.relative_to(profile_dir))
        if extra_rel in seen or extra_rel in absent:
            continue
        if not extra.is_file():
            absent.append(extra_rel)
            continue
        dst = base / extra_rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(extra, dst)
        files_meta.append(
            {
                "path": extra_rel,
                "size": dst.stat().st_size,
                "sha256": _sha256(dst),
            }
        )
        seen.add(extra_rel)
    manifest = {
        "profile": profile_id,
        "addon": addon_id,
        "captured_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "firefox_version": _firefox_version(profile_dir),
        "envelope_sha256": _envelope_hash(envelope),
        "files": files_meta,
        "roots": roots,
        "absent": absent,
    }
    (base / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    )
    _prune_addon_backups(profile_id, addon_id)
    log.info("raw backup: %s (%d file(s))", base, len(files_meta))
    return base


def restore_backup(
    backup_dir: Path, profile_dir: Path, verify_hash: bool = True
) -> int:
    """Restaura bytes crus do backup; retorna nº de arquivos restaurados.

    Verifica o hash de cada arquivo do manifest antes de tocar no destino;
    arquivos do destino que o backup não conhece (ex. `-wal`/`-shm` de
    sessões posteriores) são removidos para restauração byte-exata.
    """
    mpath = backup_dir / "manifest.json"
    if not mpath.is_file():
        raise AddonError(
            code="addons.backup.manifest_missing", params={"dir": backup_dir}
        )
    manifest = json.loads(mpath.read_text(encoding="utf-8"))
    files = manifest.get("files", [])

    def _safe(base: Path, rel: str) -> Path:
        if not isinstance(rel, str) or not rel or Path(rel).is_absolute():
            raise AddonError(
                code="addons.backup.path_escape", params={"path": rel}
            )
        candidate = base / rel
        if not candidate.resolve().is_relative_to(base.resolve()):
            raise AddonError(
                code="addons.backup.path_escape", params={"path": rel}
            )
        return candidate

    if verify_hash:
        for meta in files:
            rel = meta.get("path")
            p = _safe(backup_dir, rel)
            if not p.is_file() or _sha256(p) != meta["sha256"]:
                raise AddonError(
                    code="addons.backup.hash_mismatch",
                    params={"path": rel},
                )
    kept = {meta["path"] for meta in files}
    for meta in files:
        p = _safe(backup_dir, meta["path"])
        dst = _safe(profile_dir, meta["path"])
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.is_file():
            dst.unlink()
        shutil.copy2(p, dst)
    # Remove arquivos que o backup não conhece apenas dentro das árvores
    # copiadas (dirs do store). Manifestos antigos não têm `roots`: usa o
    # diretório pai de cada arquivo, nunca a raiz do perfil.
    if "roots" in manifest:
        roots = [_safe(profile_dir, r) for r in manifest.get("roots", []) if r]
    else:
        roots = sorted({_safe(profile_dir, str(Path(m["path"]).parent))
                        for m in files if m.get("path")})
    for root in roots:
        if root == profile_dir or not root.is_dir():
            continue
        for f in sorted(root.rglob("*")):
            if f.is_file() and str(f.relative_to(profile_dir)) not in kept:
                f.unlink()
    # Arquivos que não existiam antes do backup e foram criados pela operação
    for rel in manifest.get("absent", []):
        if not isinstance(rel, str) or rel in kept:
            continue
        _safe(profile_dir, rel).unlink(missing_ok=True)
    # Sidecars SQLite de arquivos restaurados (ex.: storage-sync-v2.sqlite)
    for meta in files:
        rel = meta.get("path", "")
        if not str(rel).endswith(".sqlite"):
            continue
        for suffix in ("-wal", "-shm"):
            side = f"{rel}{suffix}"
            if side not in kept and side not in manifest.get("absent", []):
                _safe(profile_dir, side).unlink(missing_ok=True)
    log.info("backup restored: %s (%d file(s))", backup_dir, len(files))
    return len(files)


# ------------------------------------------------------------------ estados (A5)


def _state_path() -> Path:
    # config.DATA_DIR lido a cada acesso (monkeypatchável nos testes)
    return config.DATA_DIR / "addon-state.json"


def load_states() -> dict:
    p = _state_path()
    if not p.is_file():
        return {"version": 1, "entries": {}}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        log.warning("invalid addon-state.json - starting empty")
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("entries"), dict):
        return {"version": 1, "entries": {}}
    return data


def save_states(data: dict) -> None:
    p = _state_path()
    p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=p.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, p)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _entry_id(profile_id: str, addon_id: str) -> str:
    return f"{profile_id}|{addon_id}"


def record_state(
    profile_id: str,
    addon_id: str,
    state: str,
    reason: str | None = None,
    **extra: Any,
) -> dict:
    """Transição de estado (A4): `never → exported → verified` etc."""
    data = load_states()
    eid = _entry_id(profile_id, addon_id)
    now = datetime.now(UTC).isoformat(timespec="seconds")
    entry = data["entries"].get(eid, {})
    history = entry.get("history", [])
    history.append({"state": state, "reason": reason, "ts": now})
    entry.update({"profile": profile_id, "addon": addon_id, "state": state})
    if reason is not None:
        entry["reason"] = reason
    else:
        entry.pop("reason", None)
    entry.update(extra)
    entry["history"] = history[-HISTORY_LIMIT:]
    entry["updated_at"] = now
    data["entries"][eid] = entry
    save_states(data)
    log.info("addon %s [%s]: %s", addon_id, profile_id, state)
    return entry


def get_state(profile_id: str, addon_id: str) -> dict | None:
    return load_states()["entries"].get(_entry_id(profile_id, addon_id))


def status_rows() -> list[dict]:
    """Linhas para `pwm addon status` (estado por perfil × addon)."""
    entries = load_states()["entries"]
    return sorted(entries.values(), key=lambda e: (e["profile"], e["addon"]))


# ------------------------------------------------------------------ export (A2)


def _addon_name(profile_dir: Path, addon_id: str) -> str | None:
    path = profile_dir / "extensions.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return None
    for ext in data.get("addons", []):
        if ext.get("id") == addon_id:
            return (ext.get("defaultLocale") or {}).get("name")
    return None


def _profiles_with_addon(addon_id: str) -> list[str]:
    root = profiles_io.REAL_PROFILES_DIR
    if not root.is_dir():
        return []
    return [
        d.name
        for d in sorted(root.iterdir())
        if d.is_dir() and _uuid_for_addon(d, addon_id) is not None
    ]


def guard_profile(profile_id: str, *, require_closed: bool = True) -> Path:
    """Perfil disponível para operação de add-on.

    Escrita direta no perfil (captura/injeção/rollback/seed) exige o PWA
    fechado; instalação por diálogo ou policy é feita pelo próprio Firefox e
    aceita PWA aberto (`require_closed=False`).
    """
    d = profiles_io.profile_path(profile_id)
    if profiles_io.archive_path(profile_id).exists():
        raise AddonError(
            code="addons.profile.encrypted", params={"profile": profile_id}
        )
    if not d.is_dir():
        raise AddonError(
            code="addons.profile.missing", params={"profile": profile_id}
        )
    if require_closed and profiles_io.is_profile_in_use(profile_id):
        raise AddonError(
            code="addons.profile.in_use", params={"profile": profile_id}
        )
    return d


def export_addon(addon_id: str, profile_id: str | None = None) -> dict:
    """Lê o store do addon e monta o envelope (A-2). Erro = `AddonError`."""
    if profile_id is None:
        found = _profiles_with_addon(addon_id)
        if not found:
            raise AddonError(
                code="addons.addon.not_found_any_profile",
                params={"addon": addon_id},
            )
        if len(found) > 1:
            raise AddonError(
                code="addons.addon.multiple_profiles",
                params={
                    "addon": addon_id,
                    "count": len(found),
                    "profiles": ", ".join(found),
                },
            )
        profile_id = found[0]
    profile_dir = guard_profile(profile_id)
    db_path, store_id = resolve_store(profile_dir, addon_id)
    keys: dict[str, Any] = {}
    skipped: list[dict] = []
    try:
        for key, val, _file_ids in read_records(db_path, store_id):
            if val is _EXTERNAL:
                skipped.append({"key": key, "reason": CACHE_REASON})
                continue
            if val is _UNREADABLE:
                skipped.append({"key": key, "reason": CLONE_UNSUPPORTED_REASON})
                continue
            keys[key] = val
    except AddonError as e:
        record_state(profile_id, addon_id, "failed", reason=str(e))
        raise
    try:
        sync_keys = _load_sync_data(profile_dir, addon_id)
    except AddonError:
        sync_keys = {}
        skipped.append({"key": "storage.sync", "reason": SYNC_UNREADABLE_REASON})
    envelope = {
        "format": FORMAT,
        "version": FORMAT_VERSION,
        "addon_id": addon_id,
        "addon_name": _addon_name(profile_dir, addon_id) or addon_id,
        "source_profile": profile_id,
        "captured_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "keys": keys,
        "sync_keys": sync_keys,
        "skipped": skipped,
    }
    persisted = persist_envelope(envelope)
    record_state(
        profile_id,
        addon_id,
        "exported (partial)" if skipped else "exported",
        envelope_path=str(persisted),
    )
    log.info(
        "export addon %s from %s: %d local key(s), %d sync key(s), %d skipped",
        addon_id,
        profile_id,
        len(keys),
        len(sync_keys),
        len(skipped),
    )
    return envelope


# ---------------------------------------------------- envelope persistido (A3)


def _envelope_file(addon_id: str) -> Path:
    return (
        config.DATA_DIR / "addon-envelopes" / f"{addon_id.replace('/', '_')}.json"
    )


def persist_envelope(envelope: dict) -> Path:
    """Grava o último envelope capturado por addon (D-1/A3).

    Serve ao `verify` sem arquivo explícito e ao bundle rescue
    (`addons/<addon-id>.json` em docs/addon-tab.md, D-2).
    """
    path = _envelope_file(envelope["addon_id"])
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    _atomic_write_text(
        path,
        json.dumps(envelope, ensure_ascii=False, indent=2) + "\n",
    )
    return path


def resolve_persisted_envelope(addon_id: str) -> Path | None:
    """Caminho do último envelope persistido do addon (D-1)."""
    p = _envelope_file(addon_id)
    return p if p.is_file() else None


# ------------------------------------------------------------------ import (A3)


def _validate_envelope(payload: Any) -> dict:
    if not isinstance(payload, dict):
        raise AddonError(code="addons.envelope.invalid")
    if payload.get("format") != FORMAT:
        raise AddonError(
            code="addons.envelope.format_unknown",
            params={"format": payload.get("format")},
        )
    version = payload.get("version")
    if version != FORMAT_VERSION and version not in LEGACY_FORMAT_VERSIONS:
        raise AddonError(
            code="addons.envelope.version_unsupported",
            params={"version": version},
        )
    if not isinstance(payload.get("addon_id"), str) or not payload["addon_id"]:
        raise AddonError(code="addons.envelope.addon_id_missing")
    if not isinstance(payload.get("keys"), dict):
        raise AddonError(code="addons.envelope.keys_missing")
    sync_keys = payload.get("sync_keys", {})
    if not isinstance(sync_keys, dict):
        raise AddonError(code="addons.envelope.sync_keys_invalid")
    env = dict(payload)
    env["sync_keys"] = sync_keys
    return env


def _write_keys(
    con: sqlite3.Connection,
    store_id: int,
    wanted: dict[str, Any],
) -> dict[str, int]:
    """Upsert das chaves do envelope. Chave canonicamente igual fica
    intocada (bytes preservados). Retorna {written, kept}."""
    written = kept = 0
    for key, value in wanted.items():
        obf = obfuscate(key)
        row = con.execute(
            "SELECT data, file_ids FROM object_data"
            " WHERE object_store_id = ? AND key = ?",
            (store_id, obf),
        ).fetchone()
        header = _pair(3, _SCTAG_HEADER)
        if row is not None and not isinstance(row[0], int):
            try:
                clone = snappy_decompress(row[0])
                if canonical(decode_clone(clone)) == canonical(value):
                    kept += 1
                    continue
                header = clone[:8]
            except _SCError:
                pass
        blob = snappy_compress(header + _encode(value))
        if row is None:
            con.execute(
                "INSERT INTO object_data"
                " (object_store_id, key, index_data_values, file_ids, data)"
                " VALUES (?, ?, NULL, NULL, ?)",
                (store_id, obf, blob),
            )
        else:
            con.execute(
                "UPDATE object_data SET data = ?, file_ids = NULL"
                " WHERE object_store_id = ? AND key = ?",
                (blob, store_id, obf),
            )
        written += 1
    return {"written": written, "kept": kept}


def _verify_keys(db_path: Path, store_id: int, wanted: dict[str, Any]) -> list[str]:
    """Reabre e re-decodifica; retorna chaves divergentes (vazio = ok)."""
    con = _open_ro(db_path)
    try:
        rows = dict(
            con.execute(
                "SELECT key, data FROM object_data WHERE object_store_id = ?",
                (store_id,),
            ).fetchall()
        )
    finally:
        con.close()
    bad: list[str] = []
    for key, value in wanted.items():
        data = rows.get(obfuscate(key))
        if data is None or isinstance(data, int):
            bad.append(key)
            continue
        try:
            current = decode_clone(snappy_decompress(data))
        except _SCError:
            bad.append(key)
            continue
        if canonical(current) != canonical(value):
            bad.append(key)
    return bad


def import_addon(
    envelope: Any,
    profile_id: str,
    envelope_path: str | None = None,
) -> dict:
    """Backup raw → escrita → verificação → estados (A-3). Erro = AddonError."""
    env = _validate_envelope(envelope)
    addon_id = env["addon_id"]
    profile_dir = guard_profile(profile_id)
    wanted = dict(env["keys"])
    sync_wanted = dict(env["sync_keys"])
    # valida TODAS as chaves antes de qualquer backup/escrita (A4)
    for key, value in wanted.items():
        try:
            _encode(value)
        except _SCError as e:
            raise AddonError(
                code="addons.envelope.value_invalid", params={"key": key}
            ) from e
    for key, value in sync_wanted.items():
        if not isinstance(key, str) or not key:
            raise AddonError(
                code="addons.envelope.value_invalid",
                params={"key": f"sync:{key}"},
            )
        try:
            _json_key(value)
        except (TypeError, ValueError) as e:
            raise AddonError(
                code="addons.envelope.value_invalid",
                params={"key": f"sync:{key}"},
            ) from e

    uuid = _uuid_for_addon(profile_dir, addon_id) or ""
    dirs = _storage_dirs(profile_dir, uuid)
    db_path = store_id = None
    if wanted:
        db_path, store_id = resolve_store(profile_dir, addon_id)
    sync_path = _sync_db_path(profile_dir)
    sync_existed = sync_path.exists()
    extra_files = []
    if sync_wanted:
        extra_files = [
            sync_path,
            sync_path.with_name(sync_path.name + "-wal"),
            sync_path.with_name(sync_path.name + "-shm"),
        ]

    def _cleanup_created_sync() -> None:
        if sync_wanted and not sync_existed:
            for p in (
                sync_path,
                sync_path.with_name(sync_path.name + "-wal"),
                sync_path.with_name(sync_path.name + "-shm"),
            ):
                p.unlink(missing_ok=True)

    with profile_ops():
        external.assert_writable(profiles_io.REAL_PROFILES_DIR)
        backup_dir = backup_store(
            profile_id, addon_id, profile_dir, dirs, env, extra_files=extra_files
        )
        counts = {"written": 0, "kept": 0}
        try:
            if wanted:
                assert db_path is not None and store_id is not None
                con = sqlite3.connect(db_path)
                # noop p/ trigger da Gecko (`update_refcount` é função registrada
                # em runtime pela Gecko, não existe no sqlite puro); `_write_keys`
                # grava file_ids=NULL (triggers não disparam) — mas uma chave
                # legada com file_ids derrubaria o import sem isso.
                con.create_function("update_refcount", 2, lambda *_a: None)
                try:
                    with con:
                        local_counts = _write_keys(con, store_id, wanted)
                finally:
                    con.close()
                counts["written"] += local_counts["written"]
                counts["kept"] += local_counts["kept"]
            if sync_wanted:
                sync_counts = _write_sync_keys(profile_dir, addon_id, sync_wanted)
                counts["written"] += sync_counts["written"]
                counts["kept"] += sync_counts["kept"]
            bad: list[str] = []
            if wanted:
                assert db_path is not None and store_id is not None
                bad += _verify_keys(db_path, store_id, wanted)
            bad += _verify_sync_keys(profile_dir, addon_id, sync_wanted)
        except (sqlite3.Error, OSError, AddonError, ValueError) as e:
            restore_backup(backup_dir, profile_dir)
            _cleanup_created_sync()
            err = AddonError(f"Store write failed: {e}")
            err.backup_ts = backup_dir.name  # p/ UI oferecer rollback (F… stage 0)
            raise err from e
        if bad:
            restore_backup(backup_dir, profile_dir)
            _cleanup_created_sync()
            reason = "key verification failed: " + ", ".join(bad)
            record_state(
                profile_id,
                addon_id,
                "failed",
                reason=reason,
                backup=str(backup_dir),
            )
            err = AddonError(
                f"Import of '{addon_id}' diverged from re-read"
                f" ({', '.join(bad)}) - backup restored"
            )
            err.backup_ts = backup_dir.name
            raise err
    entry = record_state(
        profile_id,
        addon_id,
        "verified",
        envelope_path=envelope_path,
        backup=str(backup_dir),
        written=counts["written"],
        kept=counts["kept"],
    )
    log.info(
        "import addon %s into %s: %d written, %d kept",
        addon_id,
        profile_id,
        counts["written"],
        counts["kept"],
    )
    return entry


# --------------------------------------------------------- verify / rollback


def _load_envelope_file(path: str | None, addon_id: str) -> dict:
    try:
        raw = Path(path).read_text(encoding="utf-8") if path else None
    except OSError as e:
        raise AddonError(
            code="addons.envelope.unreadable", params={"path": path}
        ) from e
    if raw is None:
        raise AddonError(code="addons.envelope.required")
    try:
        env = _validate_envelope(json.loads(raw))
    except ValueError as e:
        raise AddonError(code="addons.envelope.parse_invalid") from e
    if env["addon_id"] != addon_id:
        raise AddonError(
            code="addons.envelope.addon_mismatch",
            params={"found": env["addon_id"], "expected": addon_id},
        )
    return env


def verify_addon(
    profile_id: str,
    addon_id: str,
    envelope_path: str | None = None,
) -> dict:
    """Re-leitura + compare canônico contra o envelope (A-3 passo 5).

    Ordem do envelope: argumento explícito → `envelope_path` do estado →
    último envelope persistido por um export (D-1).
    """
    entry = get_state(profile_id, addon_id)
    path = (
        envelope_path
        or (entry or {}).get("envelope_path")
        or (
            str(p)
            if (p := resolve_persisted_envelope(addon_id)) is not None
            else None
        )
    )
    env = _load_envelope_file(path, addon_id)
    profile_dir = guard_profile(profile_id)
    bad: list[str] = []
    if env["keys"]:
        db_path, store_id = resolve_store(profile_dir, addon_id)
        bad += _verify_keys(db_path, store_id, env["keys"])
    bad += _verify_sync_keys(profile_dir, addon_id, env["sync_keys"])
    if bad:
        reason = "divergent keys: " + ", ".join(bad)
        record_state(
            profile_id,
            addon_id,
            "failed",
            reason=reason,
            envelope_path=path,
        )
        raise AddonError(
            code="addons.verify.failed",
            params={"addon": addon_id, "keys": ", ".join(bad)},
        )
    record_state(profile_id, addon_id, "verified", envelope_path=path)
    return {
        "state": "verified",
        "keys": len(env["keys"]) + len(env["sync_keys"]),
    }


def rollback_addon(
    profile_id: str,
    addon_id: str,
    to: str | None = None,
) -> dict:
    """Restaura o backup raw (bytes) — `--to <ts>` ou o mais recente."""
    profile_dir = guard_profile(profile_id)
    root = config.BACKUP_DIR / "addon-store" / profile_id / addon_id.replace("/", "_")
    if not root.is_dir():
        raise AddonError(
            code="addons.rollback.no_backups",
            params={"addon": addon_id, "profile": profile_id},
        )
    candidates = sorted(d for d in root.iterdir() if d.is_dir())
    if to:
        chosen = root / to if re.fullmatch(r"\d{8}T\d{6}Z(?:-\d+)?", to) else None
        if (
            chosen is None
            or not chosen.resolve().is_relative_to(root.resolve())
            or not chosen.is_dir()
        ):
            names = ", ".join(d.name for d in candidates)
            raise AddonError(
                code="addons.rollback.backup_missing",
                params={"to": to, "available": names},
            )
    else:
        chosen = candidates[-1]
    with profile_ops():
        external.assert_writable(profiles_io.REAL_PROFILES_DIR)
        n = restore_backup(chosen, profile_dir)
    entry = record_state(
        profile_id,
        addon_id,
        "rolled-back",
        backup=str(chosen),
        restored_files=n,
    )
    log.info("rollback addon %s [%s]: %s", addon_id, profile_id, chosen)
    return entry


# ------------------------------------------------- seed install (D6, v2.2)
# docs/addons-ui-v2.md: instalação do add-on num perfil fechado = XPI do
# template + merge do uuid no prefs.js + store IDB vazio da Gecko. A linha
# fica instalada e injetável na hora; o marker `seeded` (record_state **extra)
# permite o uninstall = stage 0. Aceite manual (Etapa 1.5) obrigatório antes
# de expor na UI: confirmar que a Gecko adota o store semeado.


def _has_store_dir(profile_dir: Path, uuid: str) -> bool:
    """Barato: existe `idb/*.sqlite` em algum dir de storage do uuid."""
    for d in _storage_dirs(profile_dir, uuid):
        if (d / "idb").is_dir() and any((d / "idb").glob("*.sqlite")):
            return True
    return False


def installed_uuid(profile_id: str, addon_id: str) -> str | None:
    """UUID do addon no prefs.js do perfil (superfície pública p/ API)."""
    d = profiles_io.profile_path(profile_id)
    if not d.is_dir():
        return None
    return _uuid_for_addon(d, addon_id)


def _seed_store(profile_dir: Path, uuid: str) -> Path:
    """Cria o store IDB vazio da Gecko (schema real + origin com o uuid).

    Pragmas/tabela `database` capturados de store real: user_version 416,
    WAL, auto_vacuum incremental, UTF-8. Uma linha `object_store`
    `storage-local-data`; sem chaves (o import preenche).
    """
    # dir PLAIN + dir particionado: a Gecko mantém os dois (o store fica no
    # particionado; o plain fica vazio até o addon rodar)
    for name in (f"moz-extension+++{uuid}", f"moz-extension+++{uuid}{_GECKO_SUFFIX}"):
        (profile_dir / "storage" / "default" / name / "idb").mkdir(
            parents=True, exist_ok=True
        )
    return _seed_store_db(profile_dir, uuid)


_STORAGE_DB_USER_VERSION = 131075  # storage.sqlite real (LibreWolf, 2026-10-08)

_STORAGE_DB_SCHEMA = """
CREATE TABLE cache( valid INTEGER NOT NULL DEFAULT 0, build_id TEXT NOT NULL DEFAULT '');
CREATE TABLE database( cache_version INTEGER NOT NULL DEFAULT 0);
CREATE TABLE repository( id INTEGER PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE origin( repository_id INTEGER NOT NULL, suffix TEXT, group_ TEXT NOT NULL, origin TEXT NOT NULL, client_usages TEXT NOT NULL, usage INTEGER NOT NULL, last_access_time INTEGER NOT NULL, last_maintenance_date INTEGER NOT NULL, accessed INTEGER NOT NULL, persisted INTEGER NOT NULL, PRIMARY KEY (repository_id, origin), FOREIGN KEY (repository_id) REFERENCES repository(id) );
"""


def _storage_origin_rows(profile_dir: Path, uuid: str | None = None) -> list[tuple]:
    """Linhas de origins de add-on no storage.sqlite (p/ testes e status)."""
    path = profile_dir / "storage.sqlite"
    if not path.is_file():
        return []
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        if not con.execute(
            "SELECT name FROM sqlite_master WHERE name='origin'"
        ).fetchone():
            return []
        if uuid:
            return con.execute(
                "SELECT suffix, persisted, group_ FROM origin"
                " WHERE group_ IN (?, ?) ORDER BY suffix",
                (uuid, f"{uuid}{_GECKO_SUFFIX}"),
            ).fetchall()
        return con.execute(
            "SELECT suffix, persisted, group_ FROM origin"
            " WHERE origin LIKE 'moz-extension://%' ORDER BY suffix"
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        con.close()


def _register_storage_origins(profile_dir: Path, uuid: str) -> bool:
    """Registra os origins do add-on no `storage.sqlite` (quotas da Gecko).

    Sem o registro, a manutenção do Firefox pode tratar os dirs semeados
    como órfãos e EVITÁ-LOS — quebra a adoção do seed (Etapa 1.5). Linhas
    replicadas de store real (repository 2 = 'default', persisted=1 no
    particionado, onde vive a config do store).
    """
    path = profile_dir / "storage.sqlite"
    con = sqlite3.connect(path)
    try:
        if not con.execute(
            "SELECT name FROM sqlite_master WHERE name='origin'"
        ).fetchone():
            con.executescript(_STORAGE_DB_SCHEMA)
            con.execute(f"PRAGMA user_version = {_STORAGE_DB_USER_VERSION}")
        for rid, name in ((0, "persistent"), (1, "temporary"),
                          (2, "default"), (3, "private")):
            if not con.execute(
                "SELECT 1 FROM repository WHERE id = ?", (rid,)
            ).fetchone():
                con.execute(
                    "INSERT INTO repository (id, name) VALUES (?, ?)", (rid, name)
                )
        now_us = int(datetime.now(UTC).timestamp() * 1_000_000)
        for suffix, persisted in (("", 0), (_GECKO_SUFFIX, 1)):
            origin = f"moz-extension://{uuid}{suffix}"
            con.execute(
                "INSERT OR REPLACE INTO origin (repository_id, suffix, group_,"
                " origin, client_usages, usage, last_access_time,"
                " last_maintenance_date, accessed, persisted)"
                " VALUES (2, ?, ?, ?, 'I0', 0, ?, 0, 1, ?)",
                (suffix, f"{uuid}{suffix}", origin, now_us, persisted),
            )
        con.commit()
    finally:
        con.close()
    return path.is_file()


def _unregister_storage_origins(profile_dir: Path, uuid: str) -> None:
    """Remove os origins registrados pelo seed (best-effort, uninstall)."""
    path = profile_dir / "storage.sqlite"
    if not path.is_file():
        return
    try:
        con = sqlite3.connect(path)
        try:
            con.execute(
                "DELETE FROM origin WHERE group_ IN (?, ?)",
                (uuid, f"{uuid}{_GECKO_SUFFIX}"),
            )
            con.commit()
        finally:
            con.close()
    except sqlite3.Error:
        pass


def _seed_store_db(profile_dir: Path, uuid: str) -> Path:
    """Cria o db do store (idb) no diretório particionado."""
    d = profile_dir / "storage" / "default" / f"moz-extension+++{uuid}{_GECKO_SUFFIX}"
    idb = d / "idb"
    idb.mkdir(parents=True, exist_ok=True)
    db_path = idb / GECKO_DB_NAME
    con = sqlite3.connect(db_path)
    try:
        con.execute("PRAGMA page_size = 4096")
        con.execute("PRAGMA auto_vacuum = 2")
        con.execute("PRAGMA journal_mode = WAL")
        con.executescript(_GECKO_IDB_SCHEMA)
        con.execute(
            "INSERT INTO database (name, origin, version) VALUES (?, ?, 1)",
            ("webExtensions-storage-local", f"moz-extension://{uuid}{_GECKO_SUFFIX}"),
        )
        con.execute(
            "INSERT INTO object_store (id, auto_increment, name, key_path)"
            " VALUES (1, 0, ?, NULL)",
            (STORE_NAME,),
        )
        con.execute(f"PRAGMA user_version = {_GECKO_USER_VERSION}")
        con.commit()
    finally:
        con.close()
    return db_path


def _copy_xpi(profile_dir: Path, addon_id: str, created: dict[str, bool]) -> bool:
    """Copia o XPI do template do firefoxpwa. Sem template = não fatal
    (a política `normal_installed` + AMO instalam na abertura do perfil)."""
    try:
        src = resolve_xpi_source(addon_id)
    except AddonError:
        log.warning(
            "XPI unavailable for '%s' (template and known profiles) -"
            " seeding without XPI: Gecko will not adopt it"
            " (docs/addons-ui-v2.md §0 E3)",
            addon_id,
        )
        return False
    dest_dir = profile_dir / "extensions"
    if not dest_dir.is_dir():
        dest_dir.mkdir()
        created["created_extensions_dir"] = True
    shutil.copy2(src, dest_dir / f"{addon_id}.xpi")
    return True


# ------------------------------------------------------- instalação (D14)

XPI_CACHE_NAME = "addon-xpi"


def resolve_xpi_source(addon_id: str) -> Path:
    """Fonte honesta do XPI: template do firefoxpwa → extensão de qualquer
    perfil conhecido → `AddonError` (E3/E7 — nada de promessa falsa)."""
    candidates: list[Path] = []
    tpl = external.template_dir()
    if tpl:
        candidates.append(tpl / "extensions" / f"{addon_id}.xpi")
    root = profiles_io.REAL_PROFILES_DIR
    if root.is_dir():
        for d in sorted(root.iterdir()):
            candidates.append(d / "extensions" / f"{addon_id}.xpi")
    for c in candidates:
        if c.is_file():
            return c
    raise AddonError(
        code="addons.xpi.unavailable", params={"addon": addon_id}
    )


def _xpi_cache_dir() -> Path:
    return config.DATA_DIR / XPI_CACHE_NAME


def ensure_xpi_cache(addon_id: str) -> Path:
    """Copia o XPI resolvido para o cache do data dir (durável p/ file:// e
    p/ a rota pública `/api/addons/xpi/`)."""
    src = resolve_xpi_source(addon_id)
    cache = _xpi_cache_dir()
    try:
        cache.mkdir(parents=True, exist_ok=True)
        dest = cache / f"{addon_id}.xpi"
        shutil.copy2(src, dest)
    except OSError as e:
        raise AddonError(
            code="addons.xpi.cache_failed", params={"addon": addon_id}
        ) from e
    return dest




# -------------------------------------------------- estado de instalação

_INSTALL_STATE_NAME = "addon-install.json"


def _install_state_path() -> Path:
    # lazy: com PWM_DATA_DIR sandboxed no import (testes), a constante
    # hardened no import apontaria pro data dir real (anti-padrão ES)
    return config.DATA_DIR / _INSTALL_STATE_NAME


def _load_install_state() -> dict:
    try:
        return json.loads(
            _install_state_path().read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return {"dialog": {}, "silent": {}}


def _save_install_state(data: dict) -> None:
    path = _install_state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(
        path,
        json.dumps(data, indent=1, sort_keys=True) + "\n",
        0o600,
    )


# ------------------------------------------------------- modo: diálogo

def _spawn_launch(site_id: str, url: str) -> bool:
    """Abre o PWA na `url` **fora da cgroup do serviço**.

    Prioridade: unidade transitória
    `systemd-run --user --collect -p KillMode=process` — o sandbox da unit
    (`MemoryDenyWriteExecute`) dá SIGSEGV no Gecko e `KillMode=process`
    evita que a unit derrube o Firefox quando o `site launch` desacopla
    (Incidente 2026-10-09, docs/addons-ui-v2.md §0). O user manager já
    fornece `DISPLAY`/`XAUTHORITY`. Fallback: Popen direto (só sobrevive
    se a unit estiver relaxada)."""
    import subprocess

    exe = shutil.which("firefoxpwa")
    if not exe:
        log.warning("firefoxpwa missing - launch skipped")
        return False
    argv = [exe, "site", "launch", "--url", url, site_id]
    runner = shutil.which("systemd-run")
    if runner:
        unit = f"pwm-launch-{uuid4().hex[:8]}"
        try:
            p = subprocess.run(
                [runner, "--user", "--collect", f"--unit={unit}",
                 "-p", "KillMode=process", *argv],
                capture_output=True, text=True, timeout=30, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            log.warning("systemd-run unavailable (%s) - direct Popen", e)
        else:
            if p.returncode == 0:
                log.info("launch via systemd-run unit=%s (site %s)", unit, site_id)
                return True
            log.warning(
                "systemd-run failed (%s): %s - direct Popen",
                p.returncode, p.stderr.strip() or p.stdout.strip() or "-",
            )
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        log.warning("direct launch skipped - no DISPLAY in service")
        return False
    try:
        subprocess.Popen(
            argv,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as e:
        log.warning("direct launch failed (%s)", e)
        return False
    log.info("direct launch: %s", " ".join(argv))
    return True


def _launch_site(site_id: str, url: str) -> str:
    """Prepara e abre o PWA na `url` do XPI (modo diálogo).

    Sempre troca o `start_url` do site para a `url` — **reserva manual**:
    se a janela não abrir, o usuário abre o PWA pelo atalho e o diálogo
    aparece (o `via=launch` puro foi exatamente o buraco do Incidente) —
    e tenta abrir a janela em seguida. Retorna:

    - `"launch+start-url"` — janela tentada E reserva trocada;
    - `"start-url"`        — só a reserva (launch falhou);
    - `"launch"`           — só a janela (swap falhou; sem restauração).

    Falha com `AddonError` se nada funcionar (erro honesto na UI)."""
    swapped = False
    try:
        _swap_start_url(site_id, url)
        swapped = True
    except AddonError as e:
        log.warning("start_url swap for '%s' failed (%s)", site_id, e)
    launched = _spawn_launch(site_id, url)
    if launched and swapped:
        return "launch+start-url"
    if launched:
        return "launch"
    if swapped:
        return "start-url"
    raise AddonError(code="addons.launch.failed")


def _site_of_profile(profile_id: str) -> tuple[str, dict] | None:
    """(site_id, site) do catálogo para o perfil — o launch precisa dele."""
    from pwm import firefoxpwa

    sites = firefoxpwa.read_sites()
    for sid, s in sites.items():
        if s.get("profile") == profile_id:
            return sid, s
    return None


def _swap_start_url(site_id: str, url: str) -> str:
    """O2: `firefoxpwa site update --start-url <url>` (config-only, sem GUI)."""
    import subprocess

    exe = shutil.which("firefoxpwa")
    if not exe:
        raise AddonError(code="addons.firefoxpwa.missing")
    p = subprocess.run(
        [exe, "site", "update", site_id, "--start-url", url],
        capture_output=True, text=True, timeout=60,
        check=False,
    )
    if p.returncode != 0:
        raise AddonError(
            code="addons.start_url.update_failed",
            params={"code": p.returncode},
        )
    return "start-url"


def _restore_start_url(site_id: str, original: str | None) -> None:
    """Restaura `start_url` do site ao valor pré-swap (O2)."""
    import subprocess

    exe = shutil.which("firefoxpwa")
    if not exe:
        log.warning("firefoxpwa missing - start_url of '%s' not restored", site_id)
        return
    argv = [exe, "site", "update", site_id, "--start-url"]
    if original:
        argv.append(original)
    p = subprocess.run(argv, capture_output=True, text=True, timeout=60, check=False)
    if p.returncode != 0:
        log.warning(
            "restoring start_url of '%s' failed (%s)", site_id, p.returncode
        )


def launch_dialog_install(profile_id: str, addon_id: str) -> dict:
    """Modo padrão (D14): copia o XPI para o cache e lança o PWA na URL do
    XPI ⇒ o Gecko mostra o diálogo "Adicionar X?" e a instalação é REAL
    (extensions.json + prefs + store criados pelo próprio Firefox)."""
    # O Gecko é quem instala; o PWA pode estar aberto (abre janela/diálogo).
    profile_dir = guard_profile(profile_id, require_closed=False)
    if _uuid_for_addon(profile_dir, addon_id):
        raise AddonError(
            code="addons.install.already_installed",
            params={"addon": addon_id, "profile": profile_id},
        )
    external.assert_writable(profiles_io.REAL_PROFILES_DIR)
    cache_xpi = ensure_xpi_cache(addon_id)  # AddonError honesto se falha
    found = _site_of_profile(profile_id)
    if not found:
        raise AddonError(
            code="addons.install.profile_without_site",
            params={"profile": profile_id},
        )
    site_id, site = found
    url = cache_xpi.as_uri()
    via = _launch_site(site_id, url)
    original = (site.get("config") or {}).get("start_url")
    pending = _load_install_state()
    pending.setdefault("dialog", {}).setdefault(addon_id, {})[profile_id] = {
        "site_id": site_id,
        "original_start_url": original,
        "via": via,
        "ts": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    _save_install_state(pending)
    why = (
        "awaiting confirmation in the PWA"
        if "launch" in via
        else "window did not open - open the PWA manually (start_url swapped)"
    )
    record_state(profile_id, addon_id, "awaiting", reason=why, via=via)
    log.info(
        "install-dialog: '%s' -> '%s' via %s (xpi=%s)", addon_id, profile_id, via, url
    )
    return {"profile_id": profile_id, "site_id": site_id, "url": url, "via": via}


# -------------------------------------------------------- modo: silencioso

def _xpi_install_url(addon_id: str) -> str:
    """URL local do XPI servida pelo adapter (dispensa AMO/rede; §0 E5 +
    Q2). O Gecko baixa daqui para `normal_installed`."""
    from urllib.parse import quote

    port = os.environ.get("PWM_PORT", "8765")
    return f"http://127.0.0.1:{port}/api/addons/xpi/{quote(addon_id, safe='')}"


def install_silent(addon_id: str, targets: list[str]) -> dict:
    """Modo silencioso (D14): registra a ENTRADA temporária na policy
    `runtime/distribution/policies.json` — cada perfil (aqui e os demais
    enquanto a entrada existir) instala o add-on ao abrir. Entrada é
    removida quando todos os alvos forem detectados instalados."""
    if not targets:
        raise AddonError(code="addons.install.target_required")
    ensure_xpi_cache(addon_id)
    url = _xpi_install_url(addon_id)
    policy_state = policy.add_extension_setting(addon_id, install_url=url)
    pending = _load_install_state()
    sec = pending.setdefault("silent", {}).setdefault(
        addon_id, {"targets": [], "ts": ""}
    )
    known = sec["targets"]
    for pid in targets:
        # Policy é global e o Gecko aplica na próxima abertura: não exige
        # PWA fechado (nem toca no perfil).
        profile_dir = guard_profile(pid, require_closed=False)
        external.assert_writable(profiles_io.REAL_PROFILES_DIR)
        if _uuid_for_addon(profile_dir, addon_id):
            continue  # já instalado — nada a registrar
        if pid not in known:
            known.append(pid)
        record_state(
            pid,
            addon_id,
            "awaiting",
            reason="registered in policy - open the PWA on next launch",
            via="policy",
        )
    sec["ts"] = datetime.now(UTC).isoformat(timespec="seconds")
    _save_install_state(pending)
    log.info(
        "install-silent: '%s' policy=%s targets=%d", addon_id, policy_state, len(targets)
    )
    return {
        "policy": policy_state,
        "targets": known,
        "install_url": url,
    }


def install_status(addon_id: str) -> dict:
    """Detecção dos pendentes de install (diálogo × silencioso).

    Per alvo: `installed` (uuid no prefs ⇒ prova em disco — D14) e `in_use`.
    Perfis instalados saem do pendente e o estado vira `installed`. Sobres
    silenciosos 100% detectados ⇒ remove a ENTRADA da policy (Q1 temporária)."""
    data = _load_install_state()
    changed = False

    dlg = data.get("dialog", {}).get(addon_id, {})
    dres: list[dict] = []
    for pid, info in list(dlg.items()):
        installed = installed_uuid(pid, addon_id) is not None
        in_use = profiles_io.is_profile_in_use(pid)
        if installed:
            record_state(pid, addon_id, "installed", reason="confirmed in the PWA")
            original = info.get("original_start_url")
            if "start-url" in (info.get("via") or "") and info.get("site_id"):
                _restore_start_url(info["site_id"], original)
            del dlg[pid]
            changed = True
        elif in_use:
            if not info.get("seen_open"):
                info["seen_open"] = True
                changed = True
            record_state(
                pid,
                addon_id,
                "awaiting",
                reason="PWA open - confirm the dialog",
                via="dialog",
            )
        elif info.get("seen_open"):
            # abriu e fechou SEM instalar ⇒ recusado/expirado no PWA —
            # cancela o pendente (a fila não fica presa no timeout, E1)
            record_state(
                pid,
                addon_id,
                "cancelled",
                reason="PWA closed without confirming installation",
            )
            if "start-url" in (info.get("via") or "") and info.get("site_id"):
                _restore_start_url(info["site_id"], info.get("original_start_url"))
            del dlg[pid]
            changed = True
        dres.append({"profile_id": pid, "installed": installed, "in_use": in_use})

    sil = data.get("silent", {}).get(addon_id, {})
    sres: list[dict] = []
    for pid in list(sil.get("targets", [])):
        installed = installed_uuid(pid, addon_id) is not None
        in_use = profiles_io.is_profile_in_use(pid)
        if installed:
            record_state(pid, addon_id, "installed", reason="policy applied")
            sil["targets"].remove(pid)
            changed = True
        sres.append({"profile_id": pid, "installed": installed, "in_use": in_use})
    policy_removed = False
    if sil.get("targets") == []:
        policy_removed = policy.remove_extension_setting(addon_id)
        data.get("silent", {}).pop(addon_id, None)
        changed = True

    if changed:
        _save_install_state(data)
    return {
        "dialog": dres,
        "silent": sres,
        "policy_removed": policy_removed,
        "policy_active": policy.managed_entry(addon_id) is not None,
        "pending": {"dialog": dlg, "silent": sil.get("targets", [])},
    }


def remove_policy_entry(addon_id: str) -> dict:
    """Remove SÓ a entrada gerenciada da policy (D14/Q1 + pedido do usuário
    de 2026-10-09: "remover policy AMO" sem desinstalar).

    - A entrada `ExtensionSettings[id]` sai de `policies.json` (somente as
      que NÓS criamos — terceiros como uBlock intactos); **add-ons já
      instalados permanecem instalados** (remover policy ≠ desinstalar).
    - Pendentes silenciosos ainda não instalados viram `cancelled` (motivo
      honesto); os já instalados ficam `installed`."""
    removed = policy.remove_extension_setting(addon_id)
    data = _load_install_state()
    cancelled: list[str] = []
    done: list[str] = []
    sil = data.get("silent", {}).get(addon_id)
    if sil:
        for pid in list(sil.get("targets", [])):
            if installed_uuid(pid, addon_id) is not None:
                record_state(pid, addon_id, "installed", reason="policy applied")
                done.append(pid)
            else:
                record_state(
                    pid,
                    addon_id,
                    "cancelled",
                    reason="policy removed by the user (not uninstalled)",
                )
                cancelled.append(pid)
        data["silent"].pop(addon_id, None)
        _save_install_state(data)
    log.info(
        "policy-remove: '%s' removed=%s cancelled=%d installed=%d",
        addon_id, removed, len(cancelled), len(done),
    )
    return {
        "policy_removed": removed,
        "cancelled": cancelled,
        "done": done,
    }


def install_cancel(profile_id: str, addon_id: str) -> dict:
    """Cancela um pendente (diálogo de um perfil OU todos os de silent).

    Regras (D14/sandbox): pendente diálogo cancelado → estado `cancelled`
    (e restauro start_url se aplicável); silencioso cancelado → remove a
    entrada da policy e marca `cancelled` nos que ainda não instalaram.
    Perfis já instalados continuam instalados (a remoção real é do Gecko —
    about:addons / policy), e o pendente deles é só concluído."""
    data = _load_install_state()
    dlg = data.get("dialog", {}).get(addon_id, {})
    sil = data.get("silent", {}).get(addon_id)

    cancelled: list[str] = []
    done: list[str] = []
    if profile_id in dlg:
        info = dlg[profile_id]
        if installed_uuid(profile_id, addon_id) is None:
            if "start-url" in (info.get("via") or "") and info.get("site_id"):
                _restore_start_url(info["site_id"], info.get("original_start_url"))
            record_state(profile_id, addon_id, "cancelled", reason="cancelled")
            cancelled.append(profile_id)
        else:
            record_state(profile_id, addon_id, "installed", reason="confirmed in the PWA")
            done.append(profile_id)
        del dlg[profile_id]
        _save_install_state(data)

    if sil:
        for pid in list(sil.get("targets", [])):
            if profile_id and pid != profile_id:
                continue
            sil["targets"].remove(pid)
            if installed_uuid(pid, addon_id) is None:
                record_state(pid, addon_id, "cancelled", reason="cancelled")
                cancelled.append(pid)
            else:
                record_state(pid, addon_id, "installed", reason="policy applied")
                done.append(pid)
        if not sil.get("targets"):
            policy.remove_extension_setting(addon_id)
        _save_install_state(data)
    log.info(
        "install-cancel: '%s' profile=%s cancelled=%d done=%d",
        addon_id, profile_id, len(cancelled), len(done),
    )
    return {"cancelled": cancelled, "done": done}


def _write_uuids_pref(
    profile_dir: Path, addon_id: str, uuid: str, created: dict[str, bool]
) -> str | None:
    """Merge do uuid no mapa `UUIDS_PREF` do prefs.js (ponto sem volta).

    Retorna o snapshot (linha original do pref) para o marker `seeded`;
    `None` quando o pref não existia. Escrita atômica; snapshot permite o
    restauro byte a byte do uninstall 〔F3, docs/addons-ui-v2.md〕.
    """
    prefs = profile_dir / "prefs.js"
    snapshot: str | None = None
    if prefs.is_file():
        text = prefs.read_text(encoding="utf-8")  # estrito: falha → cleanup
        m = _UUIDS_RE.search(text)
        if m:
            snapshot = m.group(0)
            mapping = _parse_uuids(m.group(1))
            mapping[addon_id] = uuid
            _atomic_write_text(prefs, text.replace(m.group(0), _uuids_literal(mapping)), 0o644)
        else:
            _atomic_write_text(
                prefs,
                text.rstrip("\n") + "\n" + _uuids_literal({addon_id: uuid}) + "\n",
                0o644,
            )
    else:
        created["created_prefs"] = True
        prefs.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write_text(prefs, _uuids_literal({addon_id: uuid}) + "\n", 0o644)
    return snapshot


def _restore_uuids_pref(
    profile_dir: Path,
    addon_id: str,
    snapshot: str | None,
    created_prefs: bool = False,
    uuid: str | None = None,
) -> None:
    """Desfaz o merge do uninstall: byte a byte do snapshot quando o arquivo
    está intocado; merge reverso quando o Firefox reescreveu desde o seed;
    parse quebrado ⇒ snapshot (nunca perde os outros uuids, 〔F3〕)."""
    prefs = profile_dir / "prefs.js"
    if not prefs.is_file():
        return
    try:
        text = prefs.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return
    if created_prefs and uuid and text.strip() == _uuids_literal({addon_id: uuid}):
        prefs.unlink()
        return
    m = _UUIDS_RE.search(text)
    if m is None:
        return
    current = m.group(0)
    if snapshot is not None and current == snapshot:
        return  # já é o original
    mapping = _parse_uuids(m.group(1))
    if mapping:
        mapping.pop(addon_id, None)
        replacement = _uuids_literal(mapping) if mapping else ""
        new_text = text.replace(current, replacement) if replacement else (
            text.replace(current + "\n", "").replace(current, "")
        )
    elif snapshot is not None:
        new_text = text.replace(current, snapshot)
    else:
        new_text = text.replace(current + "\n", "").replace(current, "")
    _atomic_write_text(prefs, new_text, 0o644)


def _cleanup_seed(profile_dir: Path, addon_id: str, uuid: str, created: dict) -> None:
    """Remove o que o seed criou ANTES do pref (fase que falhou)."""
    for d in _storage_dirs(profile_dir, uuid):
        shutil.rmtree(d, ignore_errors=True)
    if created.get("copied_xpi"):
        (profile_dir / "extensions" / f"{addon_id}.xpi").unlink(missing_ok=True)
    if created.get("created_extensions_dir"):
        ext = profile_dir / "extensions"
        if ext.is_dir() and not any(ext.iterdir()):
            ext.rmdir()
    if created.get("created_prefs"):
        (profile_dir / "prefs.js").unlink(missing_ok=True)


def seed_install(profile_id: str, addon_id: str) -> dict:
    """Seed de instalação do add-on num perfil fechado (docs/addons-ui-v2.md, D6).

    Ordem: store → XPI → pref (ponto sem volta). Falha antes do pref ⇒ tudo
    criado é removido. `seeded` no marker guarda uuid/flags/snapshot/`prev_entry`
    para o `uninstall_seed` = stage 0.
    """
    profile_dir = guard_profile(profile_id)
    if _uuid_for_addon(profile_dir, addon_id):
        raise AddonError(
            code="addons.install.already_installed",
            params={"addon": addon_id, "profile": profile_id},
        )
    uuid = str(uuid4())
    created: dict[str, bool] = {
        "copied_xpi": False,
        "created_extensions_dir": False,
        "created_prefs": False,
    }
    with profile_ops():
        external.assert_writable(profiles_io.REAL_PROFILES_DIR)
        try:
            _seed_store(profile_dir, uuid)
            _register_storage_origins(profile_dir, uuid)
            created["copied_xpi"] = _copy_xpi(profile_dir, addon_id, created)
            snapshot = _write_uuids_pref(profile_dir, addon_id, uuid, created)
        except (AddonError, OSError, sqlite3.Error, ValueError) as e:
            _cleanup_seed(profile_dir, addon_id, uuid, created)
            _unregister_storage_origins(profile_dir, uuid)
            raise AddonError(
                code="addons.seed.failed",
                params={"addon": addon_id, "profile": profile_id},
            ) from e
    return record_state(
        profile_id,
        addon_id,
        "installed",
        seeded={
            "uuid": uuid,
            "xpi_copied": created["copied_xpi"],
            "created_extensions_dir": created["created_extensions_dir"],
            "created_prefs": created["created_prefs"],
            "prefs_snapshot": snapshot,
            "prev_entry": get_state(profile_id, addon_id),
        },
    )


def _restore_state_entry(profile_id: str, addon_id: str, prev: dict | None) -> None:
    """Volta a entrada de estado ao snapshot pré-seed (stage 0, D8)."""
    data = load_states()
    eid = _entry_id(profile_id, addon_id)
    if prev:
        data["entries"][eid] = prev
    else:
        data["entries"].pop(eid, None)
    save_states(data)


def uninstall_seed(profile_id: str, addon_id: str) -> dict:
    """Desfaz o `seed_install` (rollback de grupo 2, docs/addons-ui-v2.md D8).

    Exige o marker `seeded` — nunca desinstala o que o usuário instalou
    manualmente. Restaura o pref byte a byte (snapshot), remove store/XPI e
    devolve a entrada de estado ao `prev_entry` (ou a apaga ⇒ `never`).
    """
    profile_dir = guard_profile(profile_id)
    entry = get_state(profile_id, addon_id) or {}
    seeded = entry.get("seeded")
    if not isinstance(seeded, dict) or "uuid" not in seeded:
        raise AddonError(
            code="addons.uninstall.not_managed",
            params={"addon": addon_id, "profile": profile_id},
        )
    uuid = seeded["uuid"]
    with profile_ops():
        external.assert_writable(profiles_io.REAL_PROFILES_DIR)
        for d in _storage_dirs(profile_dir, uuid):
            shutil.rmtree(d, ignore_errors=True)
        _unregister_storage_origins(profile_dir, uuid)
        _restore_uuids_pref(
            profile_dir,
            addon_id,
            seeded.get("prefs_snapshot"),
            created_prefs=seeded.get("created_prefs", False),
            uuid=uuid,
        )
        if seeded.get("xpi_copied"):
            (profile_dir / "extensions" / f"{addon_id}.xpi").unlink(missing_ok=True)
        if seeded.get("created_extensions_dir"):
            ext = profile_dir / "extensions"
            if ext.is_dir() and not any(ext.iterdir()):
                ext.rmdir()
    prev = seeded.get("prev_entry")
    _restore_state_entry(profile_id, addon_id, prev)
    log.info("uninstall seed addon %s from %s", addon_id, profile_id)
    return {
        "profile_id": profile_id,
        "state": (prev or {}).get("state", "never"),
    }


# ------------------------------------------ settings: modo de instalação (D14)
ADDON_INSTALL_KEY = "addon_install"


def addon_install_settings() -> dict:
    """Modo de instalação global + consentimento (runtime_state).

    Invariante: `silent` exige `consent=true`; estado divergente degrada
    para `dialog` na leitura.
    """
    from pwm.db import get_runtime_state

    state = get_runtime_state(ADDON_INSTALL_KEY) or {}
    mode = state.get("mode", "dialog")
    if mode not in ("dialog", "silent"):
        mode = "dialog"
    consent = bool(state.get("consent", False))
    if mode == "silent" and not consent:
        mode = "dialog"
    return {"mode": mode, "consent": consent}


def set_addon_install_settings(
    *, mode: str | None = None, consent: bool | None = None
) -> dict:
    """Atualiza modo e/ou consentimento; nunca aceita silent sem consent."""
    from pwm.db import set_runtime_state

    cur = addon_install_settings()
    new_consent = cur["consent"] if consent is None else bool(consent)
    new_mode = cur["mode"] if mode is None else mode
    if new_mode not in ("dialog", "silent"):
        raise AddonError(
            code="addons.install.mode_unknown", params={"mode": new_mode}
        )
    if consent is False and mode is None:
        new_mode = "dialog"
    if new_mode == "silent" and not new_consent:
        raise AddonError(code="addons.install.consent_required")
    set_runtime_state(
        ADDON_INSTALL_KEY, {"mode": new_mode, "consent": new_consent}
    )
    return addon_install_settings()


# ------------------------------------------------------------------ overview (D-3)

_STORAGELESS_CACHE: dict[str, tuple[int, bool]] = {}
# Window localStorage de página de extensão persiste no mesmo originDir do
# armazenamento do add-on, então também conta. False positivo (referência
# em content script) só deixa de rotular — seguro (mantém a mensagem de
# store ausente).
_STORAGE_PAT = re.compile(
    r"browser\.storage|chrome\.storage|\bindexedDB\b|\blocalStorage\b|\bsessionStorage\b"
)


def addon_storageless(addon_id: str) -> bool | None:
    """Verdadeiramente **sem** storage: o XPI não usa nem pode usar API de
    armazenamento — não há (e nunca haverá) config a capturar. `None`
    quando não é possível decidir (XPI ausente/ilegível)."""
    xpi = config.DATA_DIR / "addon-xpi" / f"{addon_id}.xpi"
    if not xpi.is_file():
        return None
    try:
        sig = xpi.stat().st_mtime_ns
    except OSError:
        return None
    hit = _STORAGELESS_CACHE.get(addon_id)
    if hit and hit[0] == sig:
        return hit[1]
    storageless = True
    try:
        with zipfile.ZipFile(xpi) as zf:
            for name in zf.namelist():
                if not name.lower().endswith((".js", ".json")):
                    continue
                if "/META-INF/" in name or name.startswith("META-INF/"):
                    continue  # assinatura, não código
                text = zf.read(name).decode("utf-8", errors="replace")
                if _STORAGE_PAT.search(text):
                    storageless = False
                    break
    except (zipfile.BadZipFile, OSError, UnicodeError):
        return None
    _STORAGELESS_CACHE[addon_id] = (sig, storageless)
    return storageless


def addons_installed(profile_dir: Path) -> dict[str, str]:
    """Todos os add-ons com UUID no `prefs.js` deste perfil (presença-lite)."""
    prefs = profile_dir / "prefs.js"
    if not prefs.is_file():
        return {}
    text = prefs.read_text(encoding="utf-8", errors="replace")
    m = _UUIDS_RE.search(text)
    if not m:
        return {}
    return _parse_uuids(m.group(1))


def backup_list(profile_id: str, addon_id: str) -> list[str]:
    """Timestamps de backups raw disponíveis para (perfil, addon)."""
    root = config.BACKUP_DIR / "addon-store" / profile_id / addon_id.replace("/", "_")
    if not root.is_dir():
        return []
    return sorted(d.name for d in root.iterdir() if d.is_dir())


def _site_names() -> tuple[set[str], dict[str, str]]:
    from pwm.db import get_connection

    pids: set[str] = set()
    names: dict[str, str] = {}
    with get_connection() as conn:
        for r in conn.execute(
            "SELECT name, profile_id FROM sites"
            " WHERE profile_id IS NOT NULL"
            " ORDER BY name COLLATE NOCASE"
        ).fetchall():
            pid = r["profile_id"]
            try:
                safe_component(pid, field="profile id")
            except InvalidPathError:
                continue
            pids.add(pid)
            names.setdefault(pid, r["name"])
    return pids, names


def overview() -> dict:
    """Payload do `GET /api/addons` (D-3 de docs/addon-tab.md).

    Presença-lite (A6): perfis dos sites + dirs reais; estado de
    `addon-state.json`; backups por (perfil × addon). Perfis ausentes no
    disco entram como `installed=False` (criptografado/backup pendente).
    """
    site_pids, names = _site_names()
    pids = set(site_pids)
    root = profiles_io.REAL_PROFILES_DIR
    if root.is_dir():
        pids.update(d.name for d in sorted(root.iterdir()) if d.is_dir())
    valid_pids: set[str] = set()
    for pid in pids:
        try:
            safe_component(pid, field="profile id")
        except InvalidPathError:
            continue
        valid_pids.add(pid)
    pids = valid_pids
    entries = {(e["profile"], e["addon"]): e for e in status_rows()}
    installed: dict[str, list[str]] = {}
    addon_names: dict[str, str] = {}
    stores: set[tuple[str, str]] = set()  # (pid, aid) com idb/*.sqlite
    for pid in sorted(pids):
        d = profiles_io.profile_path(pid)
        if not d.is_dir():
            continue
        uuids = addons_installed(d)
        for aid, uid in uuids.items():
            installed.setdefault(aid, []).append(pid)
            if aid not in addon_names:
                addon_names[aid] = _addon_name(d, aid) or aid
            if _has_store_dir(d, uid):
                stores.add((pid, aid))
    addon_ids = sorted(set(installed) | {e["addon"] for e in entries.values()})
    items: list[dict] = []
    for aid in addon_ids:
        profiles: list[dict] = []
        for pid in sorted(pids):
            entry = entries.get((pid, aid))
            archived = profiles_io.archive_path(pid).exists()
            profiles.append({
                "profile_id": pid,
                "site_name": names.get(pid),
                "installed": pid in installed.get(aid, ()),
                "has_store": (not archived) and (pid, aid) in stores,
                "archived": archived,
                "in_use": profiles_io.is_profile_in_use(pid),
                "state": entry["state"] if entry else "never",
                "reason": entry.get("reason") if entry else None,
                "updated_at": entry.get("updated_at") if entry else None,
                "backups": backup_list(pid, aid) if not archived else [],
            })
        items.append({"addon_id": aid, "addon_name": addon_names.get(aid, aid),
                      "storageless": addon_storageless(aid),
                      "profiles": profiles})
    # A→Z por nome exibido (docs/refactor-async-life-cycles.md, §1.2): a ordem
    # anterior era por UUID da extensão; linhas de perfil por ULID.
    items.sort(key=lambda i: str(i["addon_name"]).casefold())
    for item in items:
        item["profiles"].sort(
            key=lambda p: (
                p["site_name"] is None,
                str(p["site_name"] or "").casefold(),
            )
        )
    return {"items": items}
