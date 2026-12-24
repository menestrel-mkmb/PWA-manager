"""Cópias de Quarentena: cápsulas cifradas, atômicas e restauráveis.

Uma cápsula é um único `.tar.aes` com `manifest.json` + payload cifrado por
uma DEK aleatória. A DEK é embrulhada duas vezes num sidecar `<id>.key`:
por `meta_key` (fluxo do manager) e por `HKDF(vault_key, "pwm-backup")`
(recuperação standalone só com cápsula + senha mestra).
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import tarfile
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from pwm import config, crypto, external
from pwm.db import get_connection
from pwm.errors import PwmError
from pwm.logging_config import get_logger
from pwm.oplock import INTERACTIVE_OPS_TIMEOUT, profile_ops

log = get_logger("quarantine")

QUARANTINE_DIRNAME = "quarantine"
CAPSULE_SUFFIX = ".tar.aes"
KEY_SUFFIX = ".key"
MANIFEST_VERSION = 1
BACKUP_INFO = b"pwm-backup"
_CHUNK = 1024 * 1024


class QuarantineError(PwmError):
    code = "backups.quarantine_error"
    default_message = "Quarantine capsule error."


class CapsuleMissing(QuarantineError):
    code = "backups.missing"
    default_message = "Quarantine capsule file is missing."


class CapsuleCorrupt(QuarantineError):
    code = "backups.corrupt"
    default_message = "Quarantine capsule is corrupted."


def quarantine_dir() -> Path:
    return config.BACKUP_DIR / QUARANTINE_DIRNAME


def derive_backup_key(vault_key: bytes) -> bytes:
    from pwm.config import get_settings

    return HKDF(
        algorithm=hashes.SHA256(),
        length=get_settings().aes_key_size,
        salt=None,
        info=BACKUP_INFO,
    ).derive(vault_key)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(_CHUNK):
            h.update(chunk)
    return h.hexdigest()


def _kdf_params() -> dict[str, Any]:
    from pwm import vault

    data = vault.load_vault()
    if data and data.get("salt_b64"):
        return {
            "salt_b64": data["salt_b64"],
            "iterations": int(data.get("iterations", 600_000)),
            "hash": "SHA-256",
            "key_size": 32,
        }
    return {
        "salt_b64": base64.b64encode(os.urandom(16)).decode(),
        "iterations": 600_000,
        "hash": "SHA-256",
        "key_size": 32,
    }


def _wrap_key(dek: bytes, wrap_key: bytes, aad: bytes) -> dict[str, str]:
    nonce = os.urandom(12)
    ct = AESGCM(wrap_key).encrypt(nonce, dek, aad)
    return {
        "nonce_b64": base64.b64encode(nonce).decode(),
        "ciphertext_b64": base64.b64encode(ct).decode(),
    }


def _unwrap_key(wrap: dict[str, Any], wrap_key: bytes, aad: bytes) -> bytes:
    try:
        nonce = base64.b64decode(wrap["nonce_b64"])
        ct = base64.b64decode(wrap["ciphertext_b64"])
        return AESGCM(wrap_key).decrypt(nonce, ct, aad)
    except (KeyError, ValueError, InvalidTag) as e:
        raise CapsuleCorrupt("Could not unwrap quarantine capsule key") from e


def _key_path_for(capsule_path: Path) -> Path:
    name = capsule_path.name
    if name.endswith(CAPSULE_SUFFIX):
        stem = name[: -len(CAPSULE_SUFFIX)]
    else:
        stem = capsule_path.stem
    return capsule_path.with_name(stem + KEY_SUFFIX)


def _ensure_under(root: Path, rel: str) -> Path:
    rel_path = Path(rel)
    if rel_path.is_absolute() or ".." in rel_path.parts:
        raise QuarantineError("Invalid relative path in capsule")
    target = root / rel_path
    root_r = root.resolve()
    target_r = target.resolve(strict=False)
    if target_r != root_r and root_r not in target_r.parents:
        raise QuarantineError("Path escapes restore root")
    return target


def target_path(root: str, rel: str) -> Path:
    """Resolve a raiz lógica do manifesto para o caminho atual do ambiente."""
    if root == "data":
        return _ensure_under(config.DATA_DIR, rel)
    if root == "profiles":
        return _ensure_under(config.PROFILES_DIR, rel)
    if root == "backups":
        return _ensure_under(config.BACKUP_DIR, rel)
    if root == "live_config":
        return config.LIVE_CONFIG_PATH
    if root == "real_profile":
        from pwm import profiles_io

        return _ensure_under(profiles_io.REAL_PROFILES_DIR, rel)
    raise QuarantineError(f"Unknown restore root: {root}")


def _root_relative(path: Path, root: str) -> str:
    if root == "live_config":
        return ""
    base = {
        "data": config.DATA_DIR,
        "profiles": config.PROFILES_DIR,
        "backups": config.BACKUP_DIR,
    }.get(root)
    if base is None and root == "real_profile":
        from pwm import profiles_io

        base = profiles_io.REAL_PROFILES_DIR
    if base is None:
        raise QuarantineError(f"Unknown restore root: {root}")
    return Path(os.path.relpath(path, base)).as_posix()


def _relative_to_data(path: Path) -> str:
    try:
        return path.resolve().relative_to(config.DATA_DIR.resolve()).as_posix()
    except ValueError:
        return str(path.resolve())


def _resolve_from_data(rel: str) -> Path:
    p = Path(rel)
    return p if p.is_absolute() else config.DATA_DIR / p


def _copy_entry(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.is_symlink():
        os.symlink(os.readlink(src), dst)
    elif src.is_dir():
        shutil.copytree(src, dst, symlinks=True)
    else:
        shutil.copy2(src, dst)


def _collect_tree(base: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if not base.is_dir():
        return items
    entries = sorted(base.rglob("*"), key=lambda p: p.as_posix())
    for p in entries:
        rel = p.relative_to(base).as_posix()
        if p.is_symlink():
            items.append({
                "rel": rel,
                "type": "symlink",
                "size": 0,
                "sha256": "",
                "target": os.readlink(p),
            })
        elif p.is_dir():
            items.append({"rel": rel, "type": "dir", "size": 0, "sha256": ""})
        else:
            items.append({
                "rel": rel,
                "type": "file",
                "size": p.stat().st_size,
                "sha256": _sha256_file(p),
            })
    return items


def _file_item(path: Path) -> dict[str, Any]:
    return {
        "rel": "",
        "type": "file",
        "size": path.stat().st_size,
        "sha256": _sha256_file(path),
    }


def _copy_sources(path_sources: list[dict[str, Any]], staging: Path) -> list[dict[str, Any]]:
    restore: list[dict[str, Any]] = []
    for idx, spec in enumerate(path_sources):
        kind = spec["kind"]
        root = spec["root"]
        rel = spec.get("path", "")
        payload_i = staging / "payload" / str(idx)
        payload_i.mkdir(parents=True, exist_ok=True)
        if kind == "file":
            src = Path(spec["source"])
            if not src.exists() and not src.is_symlink():
                raise FileNotFoundError(f"Quarantine source missing: {src}")
            shutil.copy2(src, payload_i / "item")
            restore.append({
                "kind": "file",
                "root": root,
                "path": rel,
                "items": [_file_item(payload_i / "item")],
            })
        elif kind == "dir":
            src = Path(spec["source"])
            if not src.is_dir():
                raise FileNotFoundError(f"Quarantine source directory missing: {src}")
            tree = payload_i / "tree"
            shutil.copytree(src, tree, symlinks=True)
            restore.append({
                "kind": "dir",
                "root": root,
                "path": rel,
                "items": _collect_tree(tree),
            })
        elif kind == "dir_items":
            source_dir = Path(spec["source_dir"])
            tree = payload_i / "tree"
            tree.mkdir(parents=True, exist_ok=True)
            for item_rel in spec.get("rel_items", []):
                if not item_rel:
                    continue
                src = _ensure_under(source_dir, item_rel)
                if not src.exists() and not src.is_symlink():
                    continue
                dst = _ensure_under(tree, item_rel)
                _copy_entry(src, dst)
            restore.append({
                "kind": "dir_items",
                "root": root,
                "path": rel,
                "items": _collect_tree(tree),
            })
        else:
            raise QuarantineError(f"Unknown source kind: {kind}")
    return restore


def _append_metadata(restore: list[dict[str, Any]], metadata: dict[str, list[dict[str, Any]]] | None) -> None:
    if not metadata:
        return
    tables = {k: v for k, v in metadata.items() if v}
    if tables:
        restore.append({"kind": "metadata", "tables": tables})


def _build_manifest(
    capsule_id: str,
    anomaly_type: str,
    action: str,
    origin: str,
    entity_id: str,
    entity_name: str,
    impact: str,
    restore: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "version": MANIFEST_VERSION,
        "id": capsule_id,
        "created_at": _now(),
        "anomaly_type": anomaly_type,
        "action": action,
        "origin": origin,
        "entity_id": entity_id,
        "entity_name": entity_name,
        "impact": impact,
        "restore": restore,
    }


def _sanitize_id_part(value: str) -> str:
    safe = "".join(c if (c.isalnum() or c in "._-") else "-" for c in value)
    return (safe or "item")[:48]


def _new_capsule_id(anomaly_type: str, entity_id: str) -> str:
    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return (
        f"{ts}-{_sanitize_id_part(anomaly_type)}-"
        f"{_sanitize_id_part(entity_id)}-{uuid.uuid4().hex[:8]}"
    )


def create_capsule(
    vault_key: bytes,
    *,
    anomaly_type: str,
    action: str,
    entity_id: str,
    entity_name: str = "",
    origin: str = "auto",
    impact: str = "",
    path_sources: list[dict[str, Any]] | None = None,
    metadata: dict[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Cria uma cápsula atômica e a registra no índice do DB.

    O chamador só deve mutar o estado vivo depois que esta função retornar.
    """
    path_sources = path_sources or []
    if not path_sources and not (metadata and any(metadata.values())):
        raise QuarantineError("Empty quarantine capsule")

    qdir = quarantine_dir()
    qdir.mkdir(parents=True, exist_ok=True, mode=0o700)
    capsule_id = _new_capsule_id(anomaly_type, entity_id)
    staging = Path(tempfile.mkdtemp(prefix=".tmp-capsule-", dir=qdir))
    os.chmod(staging, 0o700)
    final_capsule = qdir / f"{capsule_id}{CAPSULE_SUFFIX}"
    final_key = qdir / f"{capsule_id}{KEY_SUFFIX}"
    try:
        restore = _copy_sources(path_sources, staging)
        _append_metadata(restore, metadata)
        manifest = _build_manifest(
            capsule_id, anomaly_type, action, origin, entity_id,
            entity_name, impact, restore,
        )
        manifest_path = staging / "manifest.json"
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        tar_path = staging / "payload.tar"
        with tarfile.open(tar_path, "w", format=tarfile.PAX_FORMAT) as tar:
            tar.add(manifest_path, arcname="manifest.json")
            payload_root = staging / "payload"
            if payload_root.exists():
                tar.add(payload_root, arcname="payload")

        dek = os.urandom(32)
        enc_path = staging / "capsule.aes"
        crypto.encrypt_profile_from_file(tar_path, dek, enc_path)
        crypto.decrypt_check(enc_path, dek)

        from pwm import meta

        meta_key = meta.derive_meta_key(vault_key)
        backup_key = derive_backup_key(vault_key)
        aad = capsule_id.encode()
        header = {
            "version": 1,
            "capsule_id": capsule_id,
            "kdf": _kdf_params(),
            "wraps": {
                "meta": _wrap_key(dek, meta_key, aad),
                "master": _wrap_key(dek, backup_key, aad),
            },
        }
        key_tmp = staging / "capsule.key"
        key_tmp.write_text(
            json.dumps(header, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.chmod(key_tmp, 0o600)

        enc_path.replace(final_capsule)
        key_tmp.replace(final_key)
        size = final_capsule.stat().st_size
        sha = _sha256_file(final_capsule)
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    rel_capsule = _relative_to_data(final_capsule)
    rel_key = _relative_to_data(final_key)
    created = _now()
    try:
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO quarantine_index (id, created_at, anomaly_type,"
                " action, origin, entity_id, entity_name, rel_path,"
                " key_rel_path, size_bytes, capsule_sha256)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    capsule_id, created, anomaly_type, action, origin,
                    entity_id, entity_name, rel_capsule, rel_key, size, sha,
                ),
            )
    except Exception:
        final_capsule.unlink(missing_ok=True)
        final_key.unlink(missing_ok=True)
        raise
    return {
        "id": capsule_id,
        "created_at": created,
        "anomaly_type": anomaly_type,
        "action": action,
        "origin": origin,
        "entity_id": entity_id,
        "entity_name": entity_name,
        "rel_path": rel_capsule,
        "key_rel_path": rel_key,
        "path": str(final_capsule),
        "key_path": str(final_key),
        "size_bytes": size,
        "capsule_sha256": sha,
    }


def capture_live_config(
    vault_key: bytes,
    *,
    anomaly_type: str = "config_drift",
    action: str = "regenerate",
    entity_id: str = "",
    entity_name: str = "",
    origin: str = "manual",
) -> str | None:
    live = config.LIVE_CONFIG_PATH
    if not live.exists() or not live.is_file():
        return None
    eid = entity_id or live.name
    cap = create_capsule(
        vault_key,
        anomaly_type=anomaly_type,
        action=action,
        entity_id=eid,
        entity_name=entity_name or eid,
        origin=origin,
        impact="regenerated",
        path_sources=[{
            "kind": "file",
            "root": "live_config",
            "path": "",
            "source": live,
        }],
    )
    return cap["id"]


def _index_row(capsule_id: str) -> dict[str, Any]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM quarantine_index WHERE id = ?", (capsule_id,)
        ).fetchone()
    if row is None:
        raise FileNotFoundError(f"Quarantine capsule {capsule_id} not found")
    return dict(row)


def _capsule_paths(row: dict[str, Any]) -> tuple[Path, Path]:
    return _resolve_from_data(row["rel_path"]), _resolve_from_data(row["key_rel_path"])


def _item_map(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(i.get("rel")): i for i in items}


def _verify_payload(work_dir: Path, manifest: dict[str, Any]) -> None:
    payload_root = work_dir / "payload"
    for idx, desc in enumerate(manifest.get("restore", [])):
        kind = desc.get("kind")
        if kind == "metadata":
            continue
        expected = _item_map(desc.get("items", []))
        base = payload_root / str(idx)
        if kind == "file":
            item_path = base / "item"
            if not item_path.exists():
                raise CapsuleCorrupt(f"Missing payload file for {desc.get('path')}")
            actual = _file_item(item_path)
            if expected.get("") != actual:
                raise CapsuleCorrupt("Payload file differs from manifest")
            continue
        tree = base / "tree"
        actual_items = _collect_tree(tree) if tree.is_dir() else []
        actual_map = _item_map(actual_items)
        if set(actual_map) != set(expected):
            raise CapsuleCorrupt("Payload file count differs from manifest")
        for rel, exp in expected.items():
            if actual_map.get(rel) != exp:
                raise CapsuleCorrupt(f"Payload item differs from manifest: {rel}")


def extract_capsule(
    capsule_path: Path,
    key_path: Path | None,
    *,
    vault_key: bytes | None = None,
    password: bytes | None = None,
) -> tuple[dict[str, Any], Path]:
    """Decifra e valida a cápsula; retorna `(manifest, work_dir)`.

    `work_dir` é um diretório temporário sob `DATA_DIR` (o chamador remove).
    Usa `vault_key` (fluxo manager) ou `password` (standalone via wrap master).
    """
    if not capsule_path.exists():
        raise CapsuleMissing(f"Capsule file missing: {capsule_path}")
    key_path = key_path or _key_path_for(capsule_path)
    if not key_path.exists():
        raise CapsuleMissing(f"Capsule key file missing: {key_path}")
    try:
        header = json.loads(key_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise CapsuleCorrupt("Unreadable capsule key file") from e
    capsule_id = str(header.get("capsule_id") or "")
    if not capsule_id:
        raise CapsuleCorrupt("Capsule key file without id")
    aad = capsule_id.encode()
    wraps = header.get("wraps") or {}
    if vault_key is not None:
        from pwm import meta

        wrap_key = meta.derive_meta_key(vault_key)
        wrapped = wraps.get("meta")
    else:
        if password is None:
            raise QuarantineError("Password or vault key required")
        kdf = header.get("kdf") or {}
        try:
            salt = base64.b64decode(kdf["salt_b64"])
            iterations = int(kdf["iterations"])
        except (KeyError, ValueError) as e:
            raise CapsuleCorrupt("Capsule key file without KDF parameters") from e
        derived_vault_key = crypto.derive_key(password, salt, iterations=iterations)
        wrap_key = derive_backup_key(derived_vault_key)
        wrapped = wraps.get("master")
    if not isinstance(wrapped, dict):
        raise CapsuleCorrupt("Capsule has no usable key wrap")
    dek = _unwrap_key(wrapped, wrap_key, aad)
    if len(dek) != 32:
        raise CapsuleCorrupt("Invalid capsule content key")

    work_dir = Path(tempfile.mkdtemp(prefix=".q-restore-", dir=config.DATA_DIR))
    try:
        plain_tar = work_dir / "payload.tar"
        try:
            crypto.decrypt_profile_to_file(capsule_path, dek, plain_tar)
        except Exception as e:
            raise CapsuleCorrupt("Capsule decrypt failed (wrong key or corrupted)") from e
        unpacked = work_dir / "unpacked"
        unpacked.mkdir()
        try:
            from pwm import vault

            with tarfile.open(plain_tar, "r") as tar:
                vault.safe_extractall(tar, unpacked)
        except Exception as e:
            raise CapsuleCorrupt("Capsule tar extraction failed") from e
        finally:
            plain_tar.unlink(missing_ok=True)
        manifest_path = unpacked / "manifest.json"
        if not manifest_path.exists():
            raise CapsuleCorrupt("Capsule manifest missing")
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise CapsuleCorrupt("Capsule manifest unreadable") from e
        if manifest.get("id") != capsule_id:
            raise CapsuleCorrupt("Capsule manifest id mismatch")
        if manifest.get("version") != MANIFEST_VERSION:
            raise CapsuleCorrupt("Unsupported capsule manifest version")
        _verify_payload(unpacked, manifest)
        return manifest, unpacked
    except Exception:
        shutil.rmtree(work_dir, ignore_errors=True)
        raise


def extract_capsule_to_dir(
    capsule_path: Path,
    key_path: Path | None,
    *,
    vault_key: bytes | None = None,
    password: bytes | None = None,
    out_dir: Path,
) -> dict[str, Any]:
    manifest, unpacked = extract_capsule(
        capsule_path, key_path, vault_key=vault_key, password=password
    )
    try:
        out_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        shutil.copytree(unpacked, out_dir, dirs_exist_ok=True)
    finally:
        shutil.rmtree(unpacked.parent, ignore_errors=True)
    return manifest


def _capsule_status(row: dict[str, Any]) -> str:
    capsule, key = _capsule_paths(row)
    if not capsule.exists() or not key.exists():
        return "missing"
    try:
        if capsule.stat().st_size != int(row["size_bytes"]):
            return "corrupt"
        if _sha256_file(capsule) != row["capsule_sha256"]:
            return "corrupt"
    except OSError:
        return "corrupt"
    return "available"


def _tree_stats(path: Path) -> tuple[int, int]:
    if path.is_symlink() or path.is_file():
        try:
            return 1, path.lstat().st_size
        except OSError:
            return 0, 0
    if path.is_dir():
        count = 0
        size = 0
        for root, dirs, files in os.walk(path):
            for name in files:
                count += 1
                try:
                    size += (Path(root) / name).lstat().st_size
                except OSError:
                    pass
        return count, size
    return 0, 0


def legacy_inventory() -> list[dict[str, Any]]:
    root = config.BACKUP_DIR
    if not root.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for entry in sorted(root.iterdir(), key=lambda p: p.name):
        if entry.name == QUARANTINE_DIRNAME or entry.name.startswith("."):
            continue
        count, size = _tree_stats(entry)
        out.append({
            "name": entry.name,
            "path": str(entry),
            "entries": count,
            "size_bytes": size,
        })
    return out


def list_capsules() -> dict[str, Any]:
    with get_connection() as conn:
        rows = [
            dict(r) for r in conn.execute(
                "SELECT * FROM quarantine_index"
                " ORDER BY created_at DESC, rowid DESC"
            ).fetchall()
        ]
    items: list[dict[str, Any]] = []
    total = 0
    for row in rows:
        status = _capsule_status(row)
        capsule, key = _capsule_paths(row)
        item = {
            **row,
            "status": status,
            "path": str(capsule),
            "key_path": str(key),
        }
        items.append(item)
        if status != "missing":
            total += int(row.get("size_bytes") or 0)
    legacy = legacy_inventory()
    return {
        "items": items,
        "total_bytes": total,
        "legacy": legacy,
        "legacy_total_bytes": sum(x["size_bytes"] for x in legacy),
    }


def backup_issues() -> list[dict[str, Any]]:
    data = list_capsules()
    return [
        {
            "id": i["id"],
            "entity_id": i["entity_id"],
            "entity_name": i.get("entity_name") or "",
            "anomaly_type": i["anomaly_type"],
            "action": i["action"],
            "created_at": i["created_at"],
            "status": i["status"],
            "path": i["path"],
        }
        for i in data["items"]
        if i["status"] != "available"
    ]


def delete_capsule(capsule_id: str) -> dict[str, Any]:
    row = _index_row(capsule_id)
    capsule, key = _capsule_paths(row)
    size = int(row.get("size_bytes") or 0)
    capsule.unlink(missing_ok=True)
    key.unlink(missing_ok=True)
    with get_connection() as conn:
        conn.execute("DELETE FROM quarantine_index WHERE id = ?", (capsule_id,))
    return {"deleted": capsule_id, "size_bytes": size}


def delete_old_capsules(*, dry_run: bool = False) -> dict[str, Any]:
    with get_connection() as conn:
        rows = [
            dict(r) for r in conn.execute(
                "SELECT * FROM quarantine_index"
                " ORDER BY created_at DESC, rowid DESC"
            ).fetchall()
        ]
    keep: set[str] = set()
    seen: set[tuple[str, str]] = set()
    old: list[dict[str, Any]] = []
    for row in rows:
        group = (str(row["anomaly_type"]), str(row["entity_id"]))
        if group not in seen:
            seen.add(group)
            keep.add(str(row["id"]))
        else:
            old.append(row)
    total = sum(int(r.get("size_bytes") or 0) for r in old)
    if not dry_run:
        for row in old:
            capsule, key = _capsule_paths(row)
            capsule.unlink(missing_ok=True)
            key.unlink(missing_ok=True)
        if old:
            ids = [str(r["id"]) for r in old]
            placeholders = ",".join("?" * len(ids))
            with get_connection() as conn:
                conn.execute(
                    f"DELETE FROM quarantine_index WHERE id IN ({placeholders})",
                    ids,
                )
    return {
        "count": len(old),
        "size_bytes": total,
        "ids": [r["id"] for r in old],
        "dry_run": dry_run,
    }


def _unlink_target(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink(missing_ok=True)
    elif path.is_dir():
        shutil.rmtree(path)


def _ensure_dir_tracked(path: Path, created: list[Path]) -> None:
    missing: list[Path] = []
    current = path
    while not current.exists():
        missing.append(current)
        if current.parent == current:
            break
        current = current.parent
    for directory in reversed(missing):
        directory.mkdir(exist_ok=True)
        created.append(directory)


def _stage_path(src: Path, dst: Path) -> None:
    if src.is_symlink():
        os.symlink(os.readlink(src), dst)
    elif src.is_dir():
        shutil.copytree(src, dst, symlinks=True)
    else:
        shutil.copy2(src, dst)


def _stage_restore(
    unpacked: Path,
    manifest: dict[str, Any],
    token: str,
    staged_paths: list[Path],
    created_dirs: list[Path],
) -> list[tuple[Path, Path]]:
    """Copy every payload target to a sibling temp path before any swap."""
    payload_root = unpacked / "payload"
    planned: list[tuple[Path, Path]] = []
    for idx, desc in enumerate(manifest.get("restore", [])):
        kind = desc.get("kind")
        if kind == "metadata":
            continue
        target = target_path(desc["root"], desc["path"])
        base = payload_root / str(idx)
        if kind == "file":
            _ensure_dir_tracked(target.parent, created_dirs)
            staged = target.with_name(f".{target.name}.restore-new-{token}")
            _stage_path(base / "item", staged)
            staged_paths.append(staged)
            planned.append((staged, target))
        elif kind == "dir":
            _ensure_dir_tracked(target.parent, created_dirs)
            staged = target.with_name(f".{target.name}.restore-new-{token}")
            _stage_path(base / "tree", staged)
            staged_paths.append(staged)
            planned.append((staged, target))
        elif kind == "dir_items":
            _ensure_dir_tracked(target, created_dirs)
            tree = base / "tree"
            for item in desc.get("items", []):
                rel = item["rel"]
                src = _ensure_under(tree, rel)
                dst = _ensure_under(target, rel)
                if src.is_dir() and not src.is_symlink():
                    _ensure_dir_tracked(dst, created_dirs)
                    continue
                _ensure_dir_tracked(dst.parent, created_dirs)
                index = len(staged_paths)
                staged = dst.with_name(f".{dst.name}.restore-new-{token}-{index}")
                _stage_path(src, staged)
                staged_paths.append(staged)
                planned.append((staged, dst))
    return planned


def _swap_restore(
    planned: list[tuple[Path, Path]],
    token: str,
    swaps: list[tuple[Path, Path | None]],
) -> None:
    for staged, target in planned:
        backup: Path | None = None
        if target.exists() or target.is_symlink():
            backup = target.with_name(
                f".{target.name}.restore-old-{token}-{len(swaps)}"
            )
            target.rename(backup)
        try:
            staged.rename(target)
        except Exception:
            if backup is not None and (backup.exists() or backup.is_symlink()):
                backup.rename(target)
            raise
        swaps.append((target, backup))


def _undo_swaps(
    swaps: list[tuple[Path, Path | None]], created_dirs: list[Path]
) -> None:
    for target, backup in reversed(swaps):
        if target.exists() or target.is_symlink():
            _unlink_target(target)
        if backup is not None and (backup.exists() or backup.is_symlink()):
            backup.rename(target)
    for directory in reversed(created_dirs):
        try:
            directory.rmdir()
        except OSError:
            pass


def _current_sources_for(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    sources: list[dict[str, Any]] = []
    for desc in manifest.get("restore", []):
        kind = desc.get("kind")
        if kind == "metadata":
            continue
        root = desc["root"]
        path = desc["path"]
        target = target_path(root, path)
        if kind == "file":
            if target.exists() or target.is_symlink():
                sources.append({
                    "kind": "file", "root": root, "path": path, "source": target,
                })
        elif kind == "dir":
            if target.is_dir():
                sources.append({
                    "kind": "dir", "root": root, "path": path, "source": target,
                })
        elif kind == "dir_items":
            rels = [
                i["rel"] for i in desc.get("items", [])
                if (target / i["rel"]).exists()
                or (target / i["rel"]).is_symlink()
            ]
            if rels:
                sources.append({
                    "kind": "dir_items",
                    "root": root,
                    "path": path,
                    "source_dir": target,
                    "rel_items": rels,
                })
    return sources


def _metadata_tables(manifest: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    merged: dict[str, list[dict[str, Any]]] = {}
    for desc in manifest.get("restore", []):
        if desc.get("kind") != "metadata":
            continue
        for table, rows in (desc.get("tables") or {}).items():
            merged.setdefault(table, []).extend(rows)
    return merged


def _apply_metadata(
    tables: dict[str, list[dict[str, Any]]], conn
) -> dict[str, int]:
    restored = 0
    skipped = 0
    allowed = {
        "personas": ("id", "name", "enabled", "sort_order"),
        "sites": ("app_id", "profile_id", "name", "url", "icon_url", "source"),
        "persona_sites": ("persona_id", "app_id"),
    }
    for table, cols in allowed.items():
        for row in tables.get(table, []):
            if table == "persona_sites":
                persona_id = row.get("persona_id")
                app_id = row.get("app_id")
                if (
                    not persona_id
                    or not app_id
                    or not conn.execute(
                        "SELECT 1 FROM personas WHERE id = ?", (persona_id,)
                    ).fetchone()
                    or not conn.execute(
                        "SELECT 1 FROM sites WHERE app_id = ?", (app_id,)
                    ).fetchone()
                ):
                    skipped += 1
                    continue
            values = [row.get(c) for c in cols]
            q_cols = ", ".join(cols)
            q_vals = ", ".join("?" * len(cols))
            cur = conn.execute(
                f"INSERT OR IGNORE INTO {table} ({q_cols}) VALUES ({q_vals})",
                values,
            )
            if cur.rowcount:
                restored += 1
            else:
                skipped += 1
    return {"restored": restored, "skipped": skipped}


def _mark_reconcile_pending(conn) -> None:
    from pwm.effective import APPLY_GEN_KEY, RECONCILE_KEY

    row = conn.execute(
        "SELECT value FROM runtime_state WHERE key = ?", (APPLY_GEN_KEY,)
    ).fetchone()
    gen = int((json.loads(row["value"]) if row else {}).get("gen") or 0) + 1
    conn.execute(
        "INSERT OR REPLACE INTO runtime_state (key, value) VALUES (?, ?)",
        (APPLY_GEN_KEY, json.dumps({"gen": gen})),
    )
    conn.execute(
        "INSERT OR REPLACE INTO runtime_state (key, value) VALUES (?, ?)",
        (RECONCILE_KEY, json.dumps({"pending": True})),
    )


def _assert_restore_writable(manifest: dict[str, Any]) -> None:
    for desc in manifest.get("restore", []):
        if desc.get("kind") == "metadata":
            continue
        external.assert_writable(target_path(desc["root"], desc["path"]))


def restore_capsule(capsule_id: str, vault_key: bytes) -> dict[str, Any]:
    """Restaura uma cápsula: nova quarentena do estado atual + aplica tudo."""
    row = _index_row(capsule_id)
    capsule, key = _capsule_paths(row)
    if not capsule.exists() or not key.exists():
        raise CapsuleMissing(f"Capsule file missing: {row['rel_path']}")
    if capsule.stat().st_size != int(row["size_bytes"]):
        raise CapsuleCorrupt("Capsule size differs from index")
    if _sha256_file(capsule) != row["capsule_sha256"]:
        raise CapsuleCorrupt("Capsule sha256 differs from index")

    manifest, unpacked = extract_capsule(capsule, key, vault_key=vault_key)
    try:
        _assert_restore_writable(manifest)
        with profile_ops(timeout=INTERACTIVE_OPS_TIMEOUT):
            from pwm import profiles_io

            touched_profiles = {
                desc["path"] for desc in manifest.get("restore", [])
                if desc.get("root") == "real_profile"
            }
            for pid in touched_profiles:
                if pid and profiles_io.is_profile_in_use(pid):
                    raise PermissionError(
                        f"Profile {pid} in use: close the app before restoring"
                    )

            from pwm import recovery_state

            pre_id: str | None = None
            current_sources = _current_sources_for(manifest)
            metadata_current: dict[str, list[dict[str, Any]]] = {}
            for desc in manifest.get("restore", []):
                if desc.get("kind") != "metadata":
                    continue
                for table, rows in (desc.get("tables") or {}).items():
                    ids = [r.get("id") or r.get("app_id") for r in rows]
                    ids = [i for i in ids if i]
                    if not ids:
                        continue
                    col = (
                        "id" if table == "personas"
                        else "app_id" if table == "sites" else None
                    )
                    if col is None:
                        continue
                    with get_connection() as conn:
                        placeholders = ",".join("?" * len(ids))
                        cur_rows = [
                            dict(r) for r in conn.execute(
                                f"SELECT * FROM {table}"
                                f" WHERE {col} IN ({placeholders})",
                                ids,
                            ).fetchall()
                        ]
                    if cur_rows:
                        metadata_current.setdefault(table, []).extend(cur_rows)
            if current_sources or metadata_current:
                pre = create_capsule(
                    vault_key,
                    anomaly_type=row["anomaly_type"],
                    action="pre_restore",
                    entity_id=row["entity_id"],
                    entity_name=row.get("entity_name") or "",
                    origin="restore",
                    path_sources=current_sources,
                    metadata=metadata_current or None,
                )
                pre_id = pre["id"]

            token = uuid.uuid4().hex[:8]
            staged_paths: list[Path] = []
            created_dirs: list[Path] = []
            swaps: list[tuple[Path, Path | None]] = []
            try:
                planned = _stage_restore(
                    unpacked, manifest, token, staged_paths, created_dirs
                )
                _swap_restore(planned, token, swaps)
            except Exception:
                _undo_swaps(swaps, created_dirs)
                for path in staged_paths:
                    _unlink_target(path)
                raise

            try:
                with get_connection() as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    try:
                        metadata_result = _apply_metadata(
                            _metadata_tables(manifest), conn
                        )
                        conn.execute(
                            "UPDATE quarantine_index SET restored_at = ?"
                            " WHERE id = ?",
                            (_now(), capsule_id),
                        )
                        if metadata_result["restored"]:
                            _mark_reconcile_pending(conn)
                        conn.execute("COMMIT")
                    except Exception:
                        conn.execute("ROLLBACK")
                        raise
            except Exception:
                _undo_swaps(swaps, created_dirs)
                for path in staged_paths:
                    _unlink_target(path)
                raise

            for _, backup in swaps:
                if backup is not None:
                    try:
                        _unlink_target(backup)
                    except OSError as e:
                        log.warning(
                            "Quarantine restore left temporary backup %s: %s",
                            backup, e,
                        )
            if metadata_result["restored"]:
                try:
                    from pwm import merge

                    merge.publish_config()
                except Exception as e:  # noqa: BLE001 — restore não falha por config
                    log.warning("Quarantine restore could not publish config: %s", e)
            if row.get("origin") == "auto":
                recovery_state.suppress_auto(
                    str(row["anomaly_type"]), str(row["entity_id"])
                )
            return {
                "status": "restored",
                "id": capsule_id,
                "pre_restore_capsule": pre_id,
                **metadata_result,
            }
    finally:
        shutil.rmtree(unpacked.parent, ignore_errors=True)


REWRAP_BACKUP_SUFFIX = ".rewrap.bak"


def _rewrap_backup_path(key_path: Path) -> Path:
    return key_path.with_name(key_path.name + REWRAP_BACKUP_SUFFIX)


def _sidecar_matches_key(key_path: Path, wrap_key: bytes) -> bool:
    try:
        header = json.loads(key_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    capsule_id = str(header.get("capsule_id") or "")
    wraps = header.get("wraps") or {}
    try:
        _unwrap_key(wraps.get("meta") or {}, wrap_key, capsule_id.encode())
    except CapsuleCorrupt:
        return False
    return True


def _write_private(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_bytes(data)
        os.chmod(tmp, 0o600)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def rewrap_all(old_key: bytes, new_key: bytes) -> int:
    """Re-embrulha as DEKs de todas as cápsulas para a chave nova.

    Prepara todos os sidecars e mantém um backup `.rewrap.bak` de cada um até
    `commit_rewrap()`; em falha restaura os bytes antigos já trocados. Sidecars
    que já estão na chave nova são pulados (retomada idempotente).
    """
    if old_key == new_key:
        return 0
    from pwm import meta

    qdir = quarantine_dir()
    if not qdir.is_dir():
        return 0
    old_meta = meta.derive_meta_key(old_key)
    new_meta = meta.derive_meta_key(new_key)
    new_backup = derive_backup_key(new_key)
    staged: list[tuple[Path, Path, bytes, Path | None]] = []
    created_backups: list[Path] = []
    try:
        for key_path in sorted(qdir.glob(f"*{KEY_SUFFIX}")):
            if key_path.name.startswith("."):
                continue
            raw = key_path.read_bytes()
            try:
                header = json.loads(raw.decode("utf-8"))
            except (OSError, ValueError) as e:
                raise CapsuleCorrupt(f"Unreadable key file {key_path.name}") from e
            capsule_id = str(header.get("capsule_id") or "")
            aad = capsule_id.encode()
            wraps = header.get("wraps") or {}
            if _sidecar_matches_key(key_path, new_meta):
                continue
            dek = _unwrap_key(wraps.get("meta") or {}, old_meta, aad)
            header["wraps"] = {
                "meta": _wrap_key(dek, new_meta, aad),
                "master": _wrap_key(dek, new_backup, aad),
            }
            _unwrap_key(header["wraps"]["meta"], new_meta, aad)
            _unwrap_key(header["wraps"]["master"], new_backup, aad)
            backup = _rewrap_backup_path(key_path)
            created_backup: Path | None = None
            if not backup.exists():
                _write_private(backup, raw)
                created_backup = backup
                created_backups.append(backup)
            tmp = key_path.with_name(key_path.name + ".rewrap.tmp")
            tmp.write_text(
                json.dumps(header, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            os.chmod(tmp, 0o600)
            staged.append((key_path, tmp, raw, created_backup))
    except Exception:
        for _, tmp, _, _ in staged:
            tmp.unlink(missing_ok=True)
        for backup in created_backups:
            backup.unlink(missing_ok=True)
        raise

    replaced: list[tuple[Path, bytes]] = []
    try:
        for key_path, tmp, raw, _ in staged:
            tmp.replace(key_path)
            replaced.append((key_path, raw))
    except Exception:
        for key_path, raw in replaced:
            key_path.write_bytes(raw)
            os.chmod(key_path, 0o600)
        for _, tmp, _, _ in staged:
            tmp.unlink(missing_ok=True)
        for backup in created_backups:
            backup.unlink(missing_ok=True)
        raise
    return len(staged)


def commit_rewrap() -> int:
    """Remove os backups de rewrap depois que a troca foi confirmada."""
    qdir = quarantine_dir()
    if not qdir.is_dir():
        return 0
    removed = 0
    for backup in sorted(qdir.glob(f"*{KEY_SUFFIX}{REWRAP_BACKUP_SUFFIX}")):
        if backup.name.startswith("."):
            continue
        backup.unlink(missing_ok=True)
        removed += 1
    for tmp in sorted(qdir.glob("*.rewrap.tmp")):
        tmp.unlink(missing_ok=True)
    return removed


def recover_rewrap(current_key: bytes) -> int:
    """Reconcile sidecars after a crash/failure in `rewrap_all`.

    For each pending `.rewrap.bak`: keep/commit the new wrap when it already
    opens with `current_key`; otherwise restore the backed-up old wrap. Called
    on unlock and at the start of a password switch.
    """
    from pwm import meta

    qdir = quarantine_dir()
    if not qdir.is_dir():
        return 0
    current_meta = meta.derive_meta_key(current_key)
    changed = 0
    for backup in sorted(qdir.glob(f"*{KEY_SUFFIX}{REWRAP_BACKUP_SUFFIX}")):
        if backup.name.startswith("."):
            continue
        key_path = qdir / backup.name[: -len(REWRAP_BACKUP_SUFFIX)]
        if key_path.exists() and _sidecar_matches_key(key_path, current_meta):
            backup.unlink(missing_ok=True)
            changed += 1
            continue
        if not backup.exists():
            continue
        raw = backup.read_bytes()
        _write_private(key_path, raw)
        if not _sidecar_matches_key(key_path, current_meta):
            raise CapsuleCorrupt(
                f"Capsule key {key_path.name} does not match current vault key"
            )
        backup.unlink(missing_ok=True)
        changed += 1
    for tmp in sorted(qdir.glob("*.rewrap.tmp")):
        tmp.unlink(missing_ok=True)
    return changed

