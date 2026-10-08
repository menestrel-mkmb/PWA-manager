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
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pwm import config, external, profiles_io
from pwm.logging_config import get_logger
from pwm.oplock import profile_ops

log = get_logger("addons")

FORMAT = "pwm-addon-storage"
FORMAT_VERSION = 1
STORE_NAME = "storage-local-data"
CACHE_REASON = "cache-blob"
# A2: cache é tudo sob /cache/ e /filters/ (inline ou blob externo) — o addon
# rebaixa/recompila esses dados, então não vai para o envelope.
CACHE_PREFIXES = ("/cache/", "/filters/")
DATE_KEY = "$date"
HISTORY_LIMIT = 20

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


class AddonError(ValueError):
    """Envelope/store inválido — mesmo espelho de ScriptError (400 na API)."""


def _pair(data: int, tag: int) -> bytes:
    return struct.pack("<Q", ((tag & 0xFFFFFFFF) << 32) | (data & 0xFFFFFFFF))


def _read_pair(d: bytes, pos: int) -> tuple[int, int, int]:
    if pos + 8 > len(d):
        raise _SCError(f"par truncado @{pos}")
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
        raise _SCError(f"string com useBuffer @{pos - 8}")
    latin1 = bool(data & 0x80000000)
    n = data & 0x3FFFFFFF
    nbytes = n if latin1 else 2 * n
    if pos + nbytes > len(d):
        raise _SCError(f"string truncada @{pos}")
    try:
        if latin1:
            s = d[pos : pos + n].decode("latin1")
        else:
            try:
                s = d[pos : pos + nbytes].decode("utf-16-le")
            except UnicodeDecodeError:
                s = d[pos : pos + nbytes].decode("utf-16-le", "surrogatepass")
    except Exception as e:
        raise _SCError(f"string inválida @{pos}") from e
    return s, pos + nbytes + _pad8(nbytes)


def decode_value(d: bytes, pos: int, depth: int = 0) -> tuple[Any, int]:
    """Lê UM valor do subconjunto a partir de `pos`; retorna (valor, fim)."""
    if depth > 64:
        raise _SCError("profundidade")
    data, tag, pos = _read_pair(d, pos)
    if tag < _SCTAG_FLOAT_MAX:
        # double: os 8 bytes do par são o próprio double
        return struct.unpack("<d", struct.pack("<Q", (tag << 32) | data))[0], pos
    if tag == _SCTAG_NULL:
        return None, pos
    if tag == _SCTAG_UNDEF:
        raise _SCError(f"undefined fora do subconjunto @{pos - 8}")
    if tag == _SCTAG_BOOL:
        return bool(data), pos
    if tag == _SCTAG_INT32:
        return data if data < 0x80000000 else data - 0x100000000, pos
    if tag == _SCTAG_STRING:
        return _read_string(data, d, pos)
    if tag == _SCTAG_DATE:
        if pos + 8 > len(d):
            raise _SCError(f"date truncado @{pos}")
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
                raise _SCError(f"tag de chave {ktag:#010x} @{pos}")
            val, pos = decode_value(d, pos, depth + 1)
            items.append((key, val))
        if tag == _SCTAG_ARRAY:
            if data != len(items):
                raise _SCError(f"array {data} != {len(items)} itens @{pos}")
            return [v for _, v in items], pos
        return {k: v for k, v in items}, pos
    raise _SCError(f"tag fora do subconjunto {tag:#010x} @{pos - 8}")


def decode_clone(raw: bytes) -> Any:
    """Clone SM completo → valor (exige par HEADER inicial)."""
    _data, tag, pos = _read_pair(raw, 0)
    if tag != _SCTAG_HEADER:
        raise _SCError(f"clone sem header (tag {tag:#010x})")
    val, end = decode_value(raw, pos)
    if end != len(raw):
        raise _SCError(f"bytes restantes após o valor: {len(raw) - end}")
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
    raise _SCError(f"valor fora do subconjunto: {type(v).__name__}")


def encode_clone(value: Any) -> bytes:
    """Valor (subconjunto JSON-ish) → clone SM completo."""
    return _pair(3, _SCTAG_HEADER) + _encode(value)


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
                    raise _SCError("snappy: literal truncado")
                ln = int.from_bytes(blob[i : i + extra], "little") + 1
                i += extra
            if i + ln > n:
                raise _SCError("snappy: literal truncado")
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
                raise _SCError("snappy: offset de cópia negativo")
            if off >= ln:
                out += out[start : start + ln]
            else:
                for k in range(ln):
                    out.append(out[start + k])
    if len(out) != expected:
        raise _SCError(f"snappy: tamanho {len(out)} != {expected}")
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


def _uuid_for_addon(profile_dir: Path, addon_id: str) -> str | None:
    prefs = profile_dir / "prefs.js"
    if not prefs.is_file():
        return None
    text = prefs.read_text(encoding="utf-8", errors="replace")
    m = re.search(r'user_pref\("extensions\.webextensions\.uuids",\s*"(.*)"\);', text)
    if not m:
        return None
    try:
        inner = json.loads(f'"{m.group(1)}"')  # desfaz o escape do literal prefs.js
        return json.loads(inner).get(addon_id)
    except ValueError:
        return None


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
            f"Addon '{addon_id}' sem UUID em prefs.js do perfil (não instalado?)"
        )
    idb_dirs = []
    for d in _storage_dirs(profile_dir, uuid):
        idb = d / "idb"
        if idb.is_dir():
            idb_dirs.append(idb)
    if not idb_dirs:
        raise AddonError(
            f"Addon '{addon_id}': sem idb/ em {profile_dir}/storage/default/"
        )
    for idb in idb_dirs:
        for db_path in sorted(idb.glob("*.sqlite")):
            try:
                stores = _stores_in_db(db_path)
            except sqlite3.Error as e:
                log.debug("idb inacessível (%s): %s", db_path.name, e)
                continue
            for sid, name in stores.items():
                if name == STORE_NAME:
                    return db_path, sid
    raise AddonError(f"Addon '{addon_id}': store '{STORE_NAME}' não encontrado")


def _open_ro(db_path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)


_EXTERNAL = object()


def read_records(db_path: Path, store_id: int) -> Iterator[tuple[str, Any, str | None]]:
    """Lê e decodifica os registros do store (read-only).

    `key` já deobfuscada; `data` decodificado do subconjunto (A4); valor
    `_EXTERNAL` para registros com blob externo (`data` INTEGER ou
    `file_ids` não vazio — cache do addon, A2). Chave com clone ilegível
    ⇒ `AddonError` com a chave no motivo (A4: export failed listando).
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
        if isinstance(data, int) or (file_ids is not None and file_ids != ""):
            yield key, _EXTERNAL, file_ids
            continue
        try:
            val = decode_clone(snappy_decompress(data))
        except _SCError as e:
            raise AddonError(f"Chave '{key}': clone ilegível ({e})") from e
        yield key, val, file_ids


# ------------------------------------------------------------ backup raw (A1)


def _backup_base(profile_id: str, addon_id: str, ts: str) -> Path:
    return (
        config.BACKUP_DIR / "addon-store" / profile_id / addon_id.replace("/", "_") / ts
    )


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
) -> Path:
    """Cópia byte a byte dos diretórios do store (A1) + manifest.json.

    Retorna o diretório do backup (`.../<ts>/`); o manifest amarra
    backup ↔ import pelo hash canônico do envelope.
    """
    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    base = _backup_base(profile_id, addon_id, ts)
    base.mkdir(parents=True, mode=0o700)
    files_meta: list[dict] = []
    for d in dirs:
        # árvore do backup = caminhos relativos ao perfil (igual ao manifest)
        dest_root = base / d.relative_to(profile_dir)
        dest_root.mkdir(parents=True)
        for src in sorted(d.rglob("*")):
            rel = src.relative_to(d)
            dst = dest_root / rel
            if src.is_dir():
                dst.mkdir(parents=True, exist_ok=True)
                continue
            shutil.copy2(src, dst)
            files_meta.append(
                {
                    "path": str(src.relative_to(profile_dir)),
                    "size": dst.stat().st_size,
                    "sha256": _sha256(dst),
                }
            )
    manifest = {
        "profile": profile_id,
        "addon": addon_id,
        "captured_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "firefox_version": _firefox_version(profile_dir),
        "envelope_sha256": _envelope_hash(envelope),
        "files": files_meta,
    }
    (base / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    )
    log.info("backup raw: %s (%d arquivo(s))", base, len(files_meta))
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
        raise AddonError(f"Manifest ausente no backup: {backup_dir}")
    manifest = json.loads(mpath.read_text(encoding="utf-8"))
    files = manifest.get("files", [])
    if verify_hash:
        for meta in files:
            p = backup_dir / meta["path"]
            if not p.is_file() or _sha256(p) != meta["sha256"]:
                raise AddonError(f"Hash divergente no backup: {meta['path']}")
    kept = {meta["path"] for meta in files}
    roots: set[Path] = set()
    for meta in files:
        p = backup_dir / meta["path"]
        dst = profile_dir / meta["path"]
        dst.parent.mkdir(parents=True, exist_ok=True)
        roots.add(dst.parent)
        if dst.is_file():
            dst.unlink()
        shutil.copy2(p, dst)
    for root in roots:
        for f in sorted(root.rglob("*")):
            if f.is_file() and str(f.relative_to(profile_dir)) not in kept:
                f.unlink()
    log.info("backup restaurado: %s (%d arquivo(s))", backup_dir, len(files))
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
        log.warning("addon-state.json inválido — recomeçando vazio")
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


def guard_profile(profile_id: str) -> Path:
    d = profiles_io.profile_path(profile_id)
    if not d.is_dir():
        if profiles_io.archive_path(profile_id).exists():
            raise AddonError(f"Perfil '{profile_id}' criptografado")
        raise AddonError(f"Perfil '{profile_id}' ausente")
    if profiles_io.is_profile_in_use(profile_id):
        raise AddonError(
            f"Perfil '{profile_id}' está em uso — feche o PWA e tente novamente"
        )
    return d


def export_addon(addon_id: str, profile_id: str | None = None) -> dict:
    """Lê o store do addon e monta o envelope (A-2). Erro = `AddonError`."""
    if profile_id is None:
        found = _profiles_with_addon(addon_id)
        if not found:
            raise AddonError(f"Addon '{addon_id}' não encontrado em nenhum perfil")
        if len(found) > 1:
            raise AddonError(
                f"Addon '{addon_id}' está em {len(found)} perfis:"
                f" indique --profile ({', '.join(found)})"
            )
        profile_id = found[0]
    profile_dir = guard_profile(profile_id)
    db_path, store_id = resolve_store(profile_dir, addon_id)
    keys: dict[str, Any] = {}
    skipped: list[dict] = []
    try:
        for key, val, _file_ids in read_records(db_path, store_id):
            if val is _EXTERNAL or key.startswith(CACHE_PREFIXES):
                skipped.append({"key": key, "reason": CACHE_REASON})
                continue
            keys[key] = val
    except AddonError as e:
        record_state(profile_id, addon_id, "failed", reason=str(e))
        raise
    envelope = {
        "format": FORMAT,
        "version": FORMAT_VERSION,
        "addon_id": addon_id,
        "addon_name": _addon_name(profile_dir, addon_id) or addon_id,
        "source_profile": profile_id,
        "captured_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "keys": keys,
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
        "export addon %s de %s: %d chave(s), %d de cache",
        addon_id,
        profile_id,
        len(keys),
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
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(envelope, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return path


def resolve_persisted_envelope(addon_id: str) -> Path | None:
    """Caminho do último envelope persistido do addon (D-1)."""
    p = _envelope_file(addon_id)
    return p if p.is_file() else None


# ------------------------------------------------------------------ import (A3)


def _validate_envelope(payload: Any) -> dict:
    if not isinstance(payload, dict):
        raise AddonError("Envelope inválido: esperado objeto {format, version, keys}")
    if payload.get("format") != FORMAT:
        raise AddonError(f"Formato desconhecido: {payload.get('format')!r}")
    if payload.get("version") != FORMAT_VERSION:
        raise AddonError(f"Versão não suportada: {payload.get('version')!r}")
    if not isinstance(payload.get("addon_id"), str) or not payload["addon_id"]:
        raise AddonError("Envelope sem addon_id")
    if not isinstance(payload.get("keys"), dict):
        raise AddonError("Envelope sem objeto 'keys'")
    return payload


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
    db_path, store_id = resolve_store(profile_dir, addon_id)
    uuid = _uuid_for_addon(profile_dir, addon_id) or ""
    dirs = _storage_dirs(profile_dir, uuid)
    wanted = dict(env["keys"])
    # valida TODAS as chaves antes de qualquer backup/escrita (A4)
    for key, value in wanted.items():
        try:
            _encode(value)
        except _SCError as e:
            raise AddonError(f"Chave '{key}': valor fora do subconjunto ({e})") from e

    with profile_ops():
        external.assert_writable(profiles_io.REAL_PROFILES_DIR)
        backup_dir = backup_store(profile_id, addon_id, profile_dir, dirs, env)
        try:
            con = sqlite3.connect(db_path)
            try:
                with con:
                    counts = _write_keys(con, store_id, wanted)
            finally:
                con.close()
            bad = _verify_keys(db_path, store_id, wanted)
        except (sqlite3.Error, OSError) as e:
            raise AddonError(f"Escrita no store falhou: {e}") from e
        if bad:
            restore_backup(backup_dir, profile_dir)
            reason = "verificação falhou nas chaves: " + ", ".join(bad)
            record_state(
                profile_id,
                addon_id,
                "failed",
                reason=reason,
                backup=str(backup_dir),
            )
            raise AddonError(
                f"Import de '{addon_id}' divergiu da re-leitura"
                f" ({', '.join(bad)}) — backup restaurado"
            )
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
        "import addon %s em %s: %d escrita(s), %d intocada(s)",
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
        raise AddonError(f"Envelope ilegível: {path} ({e})") from e
    if raw is None:
        raise AddonError(
            "Sem envelope para verificar: passe o arquivo ou capture/importe antes"
        )
    try:
        env = _validate_envelope(json.loads(raw))
    except ValueError as e:
        raise AddonError(f"Envelope inválido: {e}") from e
    if env["addon_id"] != addon_id:
        raise AddonError(f"Envelope é de '{env['addon_id']}' (esperado '{addon_id}')")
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
    db_path, store_id = resolve_store(profile_dir, addon_id)
    bad = _verify_keys(db_path, store_id, env["keys"])
    if bad:
        reason = "chaves divergentes: " + ", ".join(bad)
        record_state(
            profile_id,
            addon_id,
            "failed",
            reason=reason,
            envelope_path=path,
        )
        raise AddonError(
            f"Verificação de '{addon_id}' falhou ({', '.join(bad)}) —"
            " rode `pwm addon rollback` para restaurar o backup"
        )
    record_state(profile_id, addon_id, "verified", envelope_path=path)
    return {"state": "verified", "keys": len(env["keys"])}


def rollback_addon(
    profile_id: str,
    addon_id: str,
    to: str | None = None,
) -> dict:
    """Restaura o backup raw (bytes) — `--to <ts>` ou o mais recente."""
    profile_dir = guard_profile(profile_id)
    root = config.BACKUP_DIR / "addon-store" / profile_id / addon_id.replace("/", "_")
    if not root.is_dir():
        raise AddonError(f"Sem backups de addon para '{addon_id}' em '{profile_id}'")
    candidates = sorted(d for d in root.iterdir() if d.is_dir())
    if to:
        chosen = root / to
        if not chosen.is_dir():
            names = ", ".join(d.name for d in candidates)
            raise AddonError(f"Backup '{to}' não existe (disponíveis: {names})")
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


# ------------------------------------------------------------------ overview (D-3)


def addons_installed(profile_dir: Path) -> dict[str, str]:
    """Todos os add-ons com UUID no `prefs.js` deste perfil (presença-lite)."""
    prefs = profile_dir / "prefs.js"
    if not prefs.is_file():
        return {}
    text = prefs.read_text(encoding="utf-8", errors="replace")
    m = re.search(r'user_pref\("extensions\.webextensions\.uuids",\s*"(.*)"\);', text)
    if not m:
        return {}
    try:
        inner = json.loads(f'"{m.group(1)}"')
        return json.loads(inner)
    except ValueError:
        return {}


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
            pids.add(r["profile_id"])
            names.setdefault(r["profile_id"], r["name"])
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
    entries = {(e["profile"], e["addon"]): e for e in status_rows()}
    installed: dict[str, list[str]] = {}
    addon_names: dict[str, str] = {}
    for pid in sorted(pids):
        d = profiles_io.profile_path(pid)
        if not d.is_dir():
            continue
        uuids = addons_installed(d)
        for aid in uuids:
            installed.setdefault(aid, []).append(pid)
            if aid not in addon_names:
                addon_names[aid] = _addon_name(d, aid) or aid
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
                "archived": archived,
                "in_use": profiles_io.is_profile_in_use(pid),
                "state": entry["state"] if entry else "never",
                "reason": entry.get("reason") if entry else None,
                "updated_at": entry.get("updated_at") if entry else None,
                "backups": backup_list(pid, aid) if not archived else [],
            })
        items.append({"addon_id": aid, "addon_name": addon_names.get(aid, aid),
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
