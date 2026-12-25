"""Cópias de Quarentena: cápsula cifrada, índice, restore e rewrap."""
import base64
import json
import threading
from contextlib import contextmanager
from pathlib import Path

import pytest
from db_helpers import add_persona, add_site, init_db

from pwm import config, crypto, profiles_io, quarantine, recovery_state
from pwm.db import get_connection
from pwm.external import HostStoreBlockedError
from pwm.oplock import OpLockTimeout, profile_ops


@contextmanager
def _held_profile_lock():
    entered = threading.Event()
    release = threading.Event()

    def holder():
        with profile_ops():
            entered.set()
            release.wait(5)

    thread = threading.Thread(target=holder, daemon=True)
    thread.start()
    assert entered.wait(1)
    try:
        yield
    finally:
        release.set()
        thread.join(2)


def _vault(tmp_path, salt: bytes = b"\x07" * 16, iterations: int = 1000):
    path = config.VAULT_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "salt_b64": base64.b64encode(salt).decode(),
        "iterations": iterations,
        "hash": "SHA-256",
        "key_size": 32,
    }))
    return salt, iterations


def _key(password: bytes = b"pw") -> bytes:
    salt, iterations = _vault(config.DATA_DIR.parent)
    return crypto.derive_key(password, salt, iterations=iterations)


def test_capsule_file_restore_and_pre_restore_capsule(app_env):
    init_db()
    key = _key()
    src = app_env / "profiles" / "lost.aes"
    src.write_bytes(b"archive-bytes")
    cap = quarantine.create_capsule(
        key,
        anomaly_type="orphan_archive",
        action="archive",
        entity_id="lost",
        entity_name="Site Perdido",
        origin="auto",
        path_sources=[{
            "kind": "file", "root": "profiles", "path": "lost.aes",
            "source": src,
        }],
    )
    assert Path(cap["path"]).exists()
    assert Path(cap["path"]).name.endswith(".tar.aes")
    assert Path(cap["key_path"]).exists()
    src.unlink()

    listing = quarantine.list_capsules()
    assert listing["items"][0]["status"] == "available"
    assert listing["items"][0]["entity_name"] == "Site Perdido"

    # estado atual: destino com conteúdo diferente -> vira cápsula pre_restore
    src.write_bytes(b"new-state")
    res = quarantine.restore_capsule(cap["id"], key)
    assert res["status"] == "restored"
    assert res["pre_restore_capsule"]
    assert src.read_bytes() == b"archive-bytes"
    assert recovery_state.is_auto_suppressed("orphan_archive", "lost")

    rows = quarantine.list_capsules()["items"]
    assert any(r["id"] == res["pre_restore_capsule"] for r in rows)
    restored = next(r for r in rows if r["id"] == cap["id"])
    assert restored["restored_at"]


def test_capsule_missing_and_corrupt_status(app_env):
    init_db()
    key = _key()
    src = app_env / "profiles" / "a.aes"
    src.write_bytes(b"x")
    cap = quarantine.create_capsule(
        key, anomaly_type="orphan_archive", action="archive",
        entity_id="a", path_sources=[{
            "kind": "file", "root": "profiles", "path": "a.aes", "source": src,
        }],
    )
    capsule_path = Path(cap["path"])
    data = capsule_path.read_bytes()
    tampered = bytearray(data)
    tampered[-1] ^= 0xFF
    capsule_path.write_bytes(bytes(tampered))
    assert quarantine.list_capsules()["items"][0]["status"] == "corrupt"
    with pytest.raises(quarantine.CapsuleCorrupt):
        quarantine.restore_capsule(cap["id"], key)

    capsule_path.unlink()
    assert quarantine.list_capsules()["items"][0]["status"] == "missing"
    assert quarantine.backup_issues()[0]["status"] == "missing"
    with pytest.raises(quarantine.CapsuleMissing):
        quarantine.restore_capsule(cap["id"], key)
    # remover referência de cápsula ausente
    assert quarantine.delete_capsule(cap["id"])["deleted"] == cap["id"]
    assert quarantine.list_capsules()["items"] == []


def test_metadata_restore_is_additive(app_env):
    init_db()
    key = _key()
    add_persona("p1", name="Original", enabled=True)
    add_site("s1", name="Site")
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO persona_sites (persona_id, app_id) VALUES ('p1', 's1')"
        )
        personas = [dict(r) for r in conn.execute("SELECT * FROM personas")]
        sites = [dict(r) for r in conn.execute("SELECT * FROM sites")]
        links = [dict(r) for r in conn.execute("SELECT * FROM persona_sites")]
    cap = quarantine.create_capsule(
        key, anomaly_type="missing_profile", action="forget",
        entity_id="p1", origin="manual",
        metadata={"personas": personas, "sites": sites, "persona_sites": links},
    )
    with get_connection() as conn:
        conn.execute("DELETE FROM persona_sites")
        conn.execute("DELETE FROM sites")
        conn.execute("DELETE FROM personas")
    res = quarantine.restore_capsule(cap["id"], key)
    assert res["restored"] == 3
    with get_connection() as conn:
        assert conn.execute(
            "SELECT name FROM personas WHERE id='p1'"
        ).fetchone()["name"] == "Original"
    # segundo restore: tudo já existe, nada é sobrescrito
    with get_connection() as conn:
        conn.execute("UPDATE personas SET name='Atual' WHERE id='p1'")
    res2 = quarantine.restore_capsule(cap["id"], key)
    assert res2["restored"] == 0 and res2["skipped"] == 3
    with get_connection() as conn:
        assert conn.execute(
            "SELECT name FROM personas WHERE id='p1'"
        ).fetchone()["name"] == "Atual"


def test_restore_metadata_skips_missing_link_and_sets_reconcile(app_env):
    init_db()
    key = _key()
    cap = quarantine.create_capsule(
        key, anomaly_type="missing_profile", action="forget",
        entity_id="newp", origin="manual",
        metadata={
            "personas": [{
                "id": "newp", "name": "Restored", "enabled": 1,
                "sort_order": 0,
            }],
            "persona_sites": [{"persona_id": "newp", "app_id": "gone"}],
        },
    )
    res = quarantine.restore_capsule(cap["id"], key)
    assert res["restored"] == 1
    assert res["skipped"] == 1
    with get_connection() as conn:
        assert conn.execute(
            "SELECT name FROM personas WHERE id='newp'"
        ).fetchone()["name"] == "Restored"
        assert conn.execute(
            "SELECT 1 FROM persona_sites WHERE persona_id='newp'"
        ).fetchone() is None
    from pwm import effective

    assert effective.reconcile_pending() is True


def test_restore_rolls_back_files_and_metadata_on_db_failure(
    app_env, monkeypatch
):
    init_db()
    key = _key()
    src = app_env / "profiles" / "f.aes"
    src.write_bytes(b"original")
    cap = quarantine.create_capsule(
        key, anomaly_type="missing_profile", action="forget",
        entity_id="newp", metadata={
            "personas": [{
                "id": "newp", "name": "Restored", "enabled": 1,
                "sort_order": 0,
            }],
        }, path_sources=[{
            "kind": "file", "root": "profiles", "path": "f.aes", "source": src,
        }],
    )
    src.write_bytes(b"current")

    def fail_metadata(tables, conn):
        raise RuntimeError("injected restore failure")

    monkeypatch.setattr(quarantine, "_apply_metadata", fail_metadata)
    with pytest.raises(RuntimeError, match="injected"):
        quarantine.restore_capsule(cap["id"], key)

    assert src.read_bytes() == b"current"
    assert list((app_env / "profiles").glob(".*restore-*")) == []
    with get_connection() as conn:
        assert conn.execute(
            "SELECT 1 FROM personas WHERE id='newp'"
        ).fetchone() is None
    from pwm import effective

    assert effective.reconcile_pending() is False


def test_delete_old_keeps_latest_per_type_entity(app_env):
    init_db()
    key = _key()
    src = app_env / "profiles" / "f.aes"
    src.write_bytes(b"x")
    ids = []
    for i in range(3):
        cap = quarantine.create_capsule(
            key, anomaly_type="orphan_archive", action="archive",
            entity_id="same", path_sources=[{
                "kind": "file", "root": "profiles", "path": "f.aes", "source": src,
            }],
        )
        ids.append(cap["id"])
    other = quarantine.create_capsule(
        key, anomaly_type="orphan_archive", action="archive",
        entity_id="other", path_sources=[{
            "kind": "file", "root": "profiles", "path": "f.aes", "source": src,
        }],
    )
    with get_connection() as conn:
        conn.execute(
            "UPDATE quarantine_index SET created_at='2026-01-01T00:00:01+00:00' WHERE id=?",
            (ids[0],),
        )
        conn.execute(
            "UPDATE quarantine_index SET created_at='2026-01-01T00:00:02+00:00' WHERE id=?",
            (ids[1],),
        )
        conn.execute(
            "UPDATE quarantine_index SET created_at='2026-01-01T00:00:03+00:00' WHERE id=?",
            (ids[2],),
        )
    dry = quarantine.delete_old_capsules(dry_run=True)
    assert dry["count"] == 2
    res = quarantine.delete_old_capsules()
    assert res["count"] == 2
    left = {r["id"] for r in quarantine.list_capsules()["items"]}
    assert ids[2] in left and other["id"] in left
    assert ids[0] not in left and ids[1] not in left


def test_rewrap_recover_rolls_back_or_commits_by_current_key(app_env):
    init_db()
    old_key = b"\x01" * 32
    new_key = b"\x02" * 32
    src = app_env / "profiles" / "f.aes"
    src.write_bytes(b"data")
    cap = quarantine.create_capsule(
        old_key, anomaly_type="orphan_archive", action="archive",
        entity_id="e", path_sources=[{
            "kind": "file", "root": "profiles", "path": "f.aes", "source": src,
        }],
    )
    capsule_path = Path(cap["path"])
    key_path = Path(cap["key_path"])

    assert quarantine.rewrap_all(old_key, new_key) == 1
    assert list(quarantine.quarantine_dir().glob("*.rewrap.bak"))
    with pytest.raises(quarantine.CapsuleCorrupt):
        quarantine.extract_capsule(capsule_path, None, vault_key=old_key)
    quarantine.extract_capsule(capsule_path, None, vault_key=new_key)

    # Old key is still the DB key: recover restores the old wrap.
    assert quarantine.recover_rewrap(old_key) == 1
    quarantine.extract_capsule(capsule_path, None, vault_key=old_key)
    with pytest.raises(quarantine.CapsuleCorrupt):
        quarantine.extract_capsule(capsule_path, None, vault_key=new_key)
    assert not list(quarantine.quarantine_dir().glob("*.rewrap.bak"))

    # After the switch commits, the new key commits the wrap.
    assert quarantine.rewrap_all(old_key, new_key) == 1
    assert quarantine.recover_rewrap(new_key) == 1
    quarantine.extract_capsule(capsule_path, None, vault_key=new_key)
    assert key_path.exists()
    assert not list(quarantine.quarantine_dir().glob("*.rewrap.bak"))


def test_rewrap_recover_handles_partial_replace(app_env):
    init_db()
    old_key = b"\x03" * 32
    new_key = b"\x04" * 32
    src = app_env / "profiles" / "f.aes"
    src.write_bytes(b"data")
    caps = [
        quarantine.create_capsule(
            old_key, anomaly_type="orphan_archive", action="archive",
            entity_id=f"e{i}", path_sources=[{
                "kind": "file", "root": "profiles", "path": "f.aes",
                "source": src,
            }],
        )
        for i in range(2)
    ]
    assert quarantine.rewrap_all(old_key, new_key) == 2
    first_key = Path(caps[0]["key_path"])
    first_backup = quarantine._rewrap_backup_path(first_key)
    # Simulate a crash after one sidecar was replaced: put the first back
    # to the old wrap while keeping its backup around.
    first_key.write_bytes(first_backup.read_bytes())

    assert quarantine.recover_rewrap(old_key) == 2
    for cap in caps:
        quarantine.extract_capsule(
            Path(cap["path"]), None, vault_key=old_key
        )
        with pytest.raises(quarantine.CapsuleCorrupt):
            quarantine.extract_capsule(
                Path(cap["path"]), None, vault_key=new_key
            )


def test_rewrap_commit_removes_backups(app_env):
    init_db()
    old_key = b"\x05" * 32
    new_key = b"\x06" * 32
    src = app_env / "profiles" / "f.aes"
    src.write_bytes(b"data")
    quarantine.create_capsule(
        old_key, anomaly_type="orphan_archive", action="archive",
        entity_id="e", path_sources=[{
            "kind": "file", "root": "profiles", "path": "f.aes", "source": src,
        }],
    )
    quarantine.rewrap_all(old_key, new_key)
    assert quarantine.commit_rewrap() == 1
    assert not list(quarantine.quarantine_dir().glob("*.rewrap.bak"))


def test_delete_old_same_second_keeps_last_created(app_env, monkeypatch):
    init_db()
    key = _key()
    monkeypatch.setattr(quarantine, "_now", lambda: "2026-01-01T00:00:00+00:00")
    src = app_env / "profiles" / "f.aes"
    src.write_bytes(b"x")
    ids = []
    for _ in range(3):
        cap = quarantine.create_capsule(
            key, anomaly_type="orphan_archive", action="archive",
            entity_id="same", path_sources=[{
                "kind": "file", "root": "profiles", "path": "f.aes",
                "source": src,
            }],
        )
        ids.append(cap["id"])

    dry = quarantine.delete_old_capsules(dry_run=True)
    assert dry["count"] == 2
    assert set(dry["ids"]) == {ids[0], ids[1]}
    assert quarantine.delete_old_capsules()["count"] == 2
    left = {r["id"] for r in quarantine.list_capsules()["items"]}
    assert left == {ids[2]}


def test_standalone_password_and_rewrap(app_env):
    init_db()
    salt, iterations = _vault(config.DATA_DIR.parent)
    old_key = crypto.derive_key(b"old-pw", salt, iterations=iterations)
    new_key = crypto.derive_key(b"new-pw", salt, iterations=iterations)
    src = app_env / "profiles" / "f.aes"
    src.write_bytes(b"data")
    cap = quarantine.create_capsule(
        old_key, anomaly_type="orphan_archive", action="archive",
        entity_id="e", path_sources=[{
            "kind": "file", "root": "profiles", "path": "f.aes", "source": src,
        }],
    )
    out = app_env.parent / "staging"
    manifest = quarantine.extract_capsule_to_dir(
        Path(cap["path"]), None, password=b"old-pw", out_dir=out
    )
    assert manifest["id"] == cap["id"]
    assert (out / "payload").is_dir()

    assert quarantine.rewrap_all(old_key, new_key) == 1
    with pytest.raises(quarantine.CapsuleCorrupt):
        quarantine.extract_capsule(
            Path(cap["path"]), None, vault_key=old_key
        )
    out2 = app_env.parent / "staging2"
    quarantine.extract_capsule_to_dir(
        Path(cap["path"]), None, password=b"new-pw", out_dir=out2
    )
    with pytest.raises(quarantine.CapsuleCorrupt):
        quarantine.extract_capsule_to_dir(
            Path(cap["path"]), None, password=b"old-pw",
            out_dir=app_env.parent / "staging3",
        )


def test_dir_items_and_directory_capsule(app_env):
    init_db()
    key = _key()
    profile = profiles_io.profile_path("P1")
    profile.mkdir(parents=True)
    (profile / "cookies.sqlite").write_bytes(b"cookies")
    (profile / "storage").mkdir()
    (profile / "storage" / "x").write_bytes(b"storage")
    (profile / "user.js").write_text("keep")

    cap = quarantine.create_capsule(
        key, anomaly_type="real_pending_decrypt", action="quarantine",
        entity_id="P1", path_sources=[{
            "kind": "dir_items", "root": "real_profile", "path": "P1",
            "source_dir": profile,
            "rel_items": ["cookies.sqlite", "storage"],
        }],
    )
    profiles_io.remove_sensitive_data(profile)
    assert not (profile / "cookies.sqlite").exists()
    assert (profile / "user.js").exists()
    # simula restore colocando os sensíveis de volta
    res = quarantine.restore_capsule(cap["id"], key)
    assert res["status"] == "restored"
    assert (profile / "cookies.sqlite").read_bytes() == b"cookies"
    assert (profile / "storage" / "x").read_bytes() == b"storage"
    assert (profile / "user.js").exists()


def test_dir_items_restore_with_nested_current_state(app_env):
    init_db()
    key = _key()
    target = config.PROFILES_DIR / "persona"
    (target / "storage" / "default").mkdir(parents=True)
    (target / "storage" / "default" / "file.txt").write_bytes(b"original")
    cap = quarantine.create_capsule(
        key, anomaly_type="pending_decrypt", action="quarantine",
        entity_id="persona", path_sources=[{
            "kind": "dir_items", "root": "profiles", "path": "persona",
            "source_dir": target, "rel_items": ["storage"],
        }],
    )
    # Firefox recriou dados aninhados no destino antes do restore.
    (target / "storage" / "default" / "file.txt").write_bytes(b"current")
    (target / "storage" / "default" / "nested").mkdir()
    (target / "storage" / "default" / "nested" / "x").write_bytes(b"x")

    res = quarantine.restore_capsule(cap["id"], key)

    assert res["status"] == "restored"
    assert (target / "storage" / "default" / "file.txt").read_bytes() == b"original"


def test_empty_capsule_rejected(app_env):
    init_db()
    with pytest.raises(quarantine.QuarantineError):
        quarantine.create_capsule(
            _key(), anomaly_type="x", action="y", entity_id="z"
        )
    assert quarantine.list_capsules()["items"] == []


def test_restore_capsule_serializes_on_profile_ops(app_env, monkeypatch):
    init_db()
    key = _key()
    src = app_env / "profiles" / "f.aes"
    src.write_bytes(b"original")
    cap = quarantine.create_capsule(
        key, anomaly_type="orphan_archive", action="archive",
        entity_id="f", path_sources=[{
            "kind": "file", "root": "profiles", "path": "f.aes", "source": src,
        }],
    )
    src.write_bytes(b"current")
    monkeypatch.setattr(quarantine, "INTERACTIVE_OPS_TIMEOUT", 0.05)

    with _held_profile_lock(), pytest.raises(OpLockTimeout):
        quarantine.restore_capsule(cap["id"], key)

    assert src.read_bytes() == b"current"
    quarantine.restore_capsule(cap["id"], key)
    assert src.read_bytes() == b"original"


def test_restore_capsule_blocks_host_store_without_guard(
    app_env, monkeypatch
):
    init_db()
    key = _key()
    live = config.LIVE_CONFIG_PATH
    live.write_text("original")
    cap = quarantine.create_capsule(
        key, anomaly_type="config_drift", action="regenerate",
        entity_id=live.name, path_sources=[{
            "kind": "file", "root": "live_config", "path": "", "source": live,
        }],
    )
    live.write_text("current")
    monkeypatch.delenv("PWM_EXTERNAL_HOME", raising=False)
    monkeypatch.delenv("PWM_HOST_STORES", raising=False)

    with pytest.raises(HostStoreBlockedError):
        quarantine.restore_capsule(cap["id"], key)
    assert live.read_text() == "current"

    monkeypatch.setenv("PWM_EXTERNAL_HOME", str(app_env.parent))
    quarantine.restore_capsule(cap["id"], key)
    assert live.read_text() == "original"
