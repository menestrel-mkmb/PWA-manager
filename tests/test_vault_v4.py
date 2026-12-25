"""v4: lock de manutenção, snapshot de backup, latest e restore.

Cobre o contrato de docs/plans/vault-n-backup-v4.md sem depender do browser.
"""
import base64
from pathlib import Path

import bcrypt
import pytest
from db_helpers import add_persona, add_site, assign, init_db

from pwm import config, maintenance, profiles_io, quarantine, scripts, vault

MASTER = b"mestra-v4"


@pytest.fixture
def v4_env(api_env, monkeypatch):
    init_db()
    vault.load_or_create_vault()
    key = vault.derive_vault_key(MASTER)
    vault.create_sentinel(key)
    monkeypatch.setattr(profiles_io, "running_profile_dirs", lambda: frozenset())
    return key


def _b64(key: bytes) -> str:
    return base64.b64encode(key).decode()


async def _auth(client, key: bytes) -> None:
    await client.post("/api/auth/login", json={"password": "testpw"})
    r = await client.post(
        "/api/auth/unlock",
        json={"aes_key_b64": _b64(key), "confirmed": True},
    )
    assert r.status_code == 204


def _seed_content() -> None:
    add_persona("p1", "Pessoal")
    add_site("s1", "Site 1")
    assign("p1", "s1")
    add_site("unlinked", "Sem persona")
    scripts.create_script("Script 1", "", [{"key": "a", "value": 1}])


def test_lock_marker_guard_and_startup_reconcile(app_env):
    assert not maintenance.lock_is_held()
    lock = maintenance.acquire(
        operation_id="op-1", backup_id="pre-switch-x", timeout=0.2
    )
    try:
        assert maintenance.lock_is_held()
        with pytest.raises(maintenance.MaintenanceLocked):
            maintenance.acquire(operation_id="op-2", timeout=0.05)
        with pytest.raises(
            (maintenance.MaintenanceBlocked, maintenance.MaintenanceLocked)
        ):
            maintenance.guard_mutation()
        with maintenance.internal():
            maintenance.guard_mutation()  # holder não é bloqueado
        maintenance.write_marker(
            "active", operation_id="op-1", backup_id="pre-switch-x"
        )
        with pytest.raises(maintenance.MaintenanceBlocked):
            maintenance.guard_mutation()
    finally:
        lock.release()
    assert not maintenance.lock_is_held()
    maintenance.reconcile_startup()
    assert (maintenance.read_marker() or {})["state"] == "interrupted"
    with pytest.raises(maintenance.MaintenanceBlocked):
        maintenance.guard_mutation()
    maintenance.clear_marker()


async def test_auth_renew_opens_new_15min_window(client, v4_env):
    await _auth(client, v4_env)
    before = (await client.get("/api/auth/session")).json()["expires_in"]
    assert before > 0
    r = await client.post("/api/auth/renew", json={"min_remaining_seconds": 600})
    assert r.status_code == 200
    assert r.json()["expires_in"] == config.get_settings().session_ttl_seconds
    after = (await client.get("/api/auth/session")).json()["expires_in"]
    assert after >= 890


def test_backup_snapshot_compare_latest_and_restore(v4_env):
    _seed_content()
    before_scripts = scripts.list_scripts()
    script = next(s for s in before_scripts if s["title"] == "Script 1")
    backup = vault.backup_personas_scripts(operation_id="op-1")
    assert backup["operation_id"] == "op-1"
    assert backup["personas"] == 1
    assert backup["sites"] == 1
    assert backup["scripts"] == len(before_scripts)
    assert [s["app_id"] for s in backup["unlinked_sites"]] == ["unlinked"]
    assert vault.latest_backup()["backup_id"] == backup["backup_id"]

    report = vault.compare_backup_to_current(backup["backup_id"])
    assert report["ok"] is True
    assert report["backup_counts"]["sites"] == 1

    scripts.update_script(
        script["id"], "Script 1", "mudou", [{"key": "a", "value": 2}]
    )
    stale = vault.compare_backup_to_current(backup["backup_id"])
    assert stale["ok"] is False
    assert stale["reason"] == "backup_stale"
    assert script["id"] in stale["differences"]["scripts_changed"]

    # Um novo backup passa a ser o latest; o antigo deixa de ser aceito.
    newer = vault.backup_personas_scripts(operation_id="op-2")
    old = vault.compare_backup_to_current(backup["backup_id"])
    assert old["reason"] == "backup_not_current"
    assert vault.compare_backup_to_current(newer["backup_id"])["ok"] is True

    result = vault.restore_pre_switch_backup(backup["backup_id"])
    assert result["scripts"]["removed"] == 0
    restored = next(s for s in scripts.list_scripts() if s["title"] == "Script 1")
    assert restored["prefs"] == [{"key": "a", "value": 1}]


async def test_discard_does_not_leak_maintenance_bypass_into_event_loop(
    client, api_env, monkeypatch
):
    import asyncio
    import threading

    from pwm import vault as vault_mod

    maintenance.write_marker("failed", operation_id="op-leak")
    entered = threading.Event()
    release = threading.Event()

    def slow_clear() -> None:
        entered.set()
        release.wait(5)

    monkeypatch.setattr(vault_mod, "clear_vault_state", slow_clear)
    await client.post("/api/auth/login", json={"password": "testpw"})
    task = asyncio.create_task(client.post(
        "/api/vault/password-switch/discard",
        json={"operation_id": "op-leak", "confirm": "DESCARTAR"},
    ))
    try:
        for _ in range(100):
            if entered.is_set():
                break
            await asyncio.sleep(0.01)
        assert entered.is_set()
        with pytest.raises((
            maintenance.MaintenanceBlocked, maintenance.MaintenanceLocked
        )):
            maintenance.guard_mutation()
    finally:
        release.set()
        resp = await task
        maintenance.clear_marker()
    assert resp.status_code == 200, resp.text


def test_restore_pre_switch_publishes_config_and_flags_reconcile(v4_env):
    import json

    from pwm.db import get_connection
    from pwm.effective import reconcile_pending, set_reconcile_pending
    from pwm.merge import generate_config, publish_config

    _seed_content()
    backup = vault.backup_personas_scripts(operation_id="op-restore-publish")
    publish_config()
    with get_connection() as conn:
        conn.execute("UPDATE personas SET name='Changed' WHERE id='p1'")
        conn.execute("UPDATE scripts SET title='Changed'")
    publish_config()
    set_reconcile_pending(False)
    assert "Changed" in config.LIVE_CONFIG_PATH.read_text()

    vault.restore_pre_switch_backup(backup["backup_id"], key=v4_env)

    assert json.loads(config.LIVE_CONFIG_PATH.read_text()) == generate_config()
    assert reconcile_pending() is True


def test_backup_env_bak_restores_previous_admin(v4_env):
    _seed_content()
    old_hash = config.get_settings().admin_password_hash
    assert old_hash
    backup = vault.backup_personas_scripts(operation_id="op-admin")
    assert (config.BACKUP_DIR / backup["backup_id"] / "env.bak").is_file()

    config.overwrite_admin_hash("outra-admin-2026")
    assert config.get_settings().admin_password_hash != old_hash
    vault.restore_pre_switch_backup(backup["backup_id"])
    restored = config.get_settings().admin_password_hash
    assert restored == old_hash
    assert bcrypt.checkpw(b"testpw", restored.encode())


async def test_backup_api_content_latest_and_unlinked(client, v4_env):
    await _auth(client, v4_env)
    _seed_content()

    # Sem acknowledge, o site só em all bloqueia a criação do backup.
    r = await client.post("/api/vault/password-switch/backup", json={})
    assert r.status_code == 409
    assert r.json()["detail"]["reason"] == "unlinked_sites_required"

    r = await client.post(
        "/api/vault/password-switch/backup",
        json={"acknowledge_unlinked": True},
    )
    assert r.status_code == 200
    backup = r.json()
    assert backup["operation_id"]
    r = await client.post(
        "/api/vault/password-switch/verify-backup",
        json={"backup_id": backup["backup_id"]},
    )
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True

    script = scripts.list_scripts()[0]
    scripts.update_script(
        script["id"], "Script 1", "", [{"key": "a", "value": 3}]
    )
    r = await client.post(
        "/api/vault/password-switch/verify-backup",
        json={"backup_id": backup["backup_id"]},
    )
    assert r.status_code == 409
    assert r.json()["detail"]["reason"] == "backup_stale"

    r = await client.post(
        "/api/vault/password-switch/backup",
        json={"acknowledge_unlinked": True},
    )
    newer = r.json()
    r = await client.post(
        "/api/vault/password-switch/verify-backup",
        json={"backup_id": backup["backup_id"]},
    )
    assert r.status_code == 409
    assert r.json()["detail"]["reason"] == "backup_not_current"
    r = await client.post(
        "/api/vault/password-switch/verify-backup",
        json={"backup_id": newer["backup_id"]},
    )
    assert r.status_code == 200


async def test_maintenance_guard_blocks_http_mutations(client, v4_env):
    await _auth(client, v4_env)
    maintenance.write_marker("failed", operation_id="op-guard")
    try:
        r = await client.post("/api/personas", json={"name": "x"})
        assert r.status_code == 409
        assert r.json()["detail"]["reason"] == "maintenance_blocked"
        # Leitura continua liberada.
        assert (await client.get("/api/personas")).status_code == 200
        # O próprio backup é bloqueado pelo marker failed.
        r = await client.post("/api/vault/password-switch/backup", json={})
        assert r.status_code == 409
    finally:
        maintenance.clear_marker()


def test_warmup_and_lifespan_skip_mutations_during_maintenance(
    app_env, monkeypatch
):
    from db_helpers import init_db

    from adapter import main as main_mod
    from adapter import warmup
    from adapter.routes import system as sys_mod
    from pwm import db, effective, recovery_auto

    init_db()
    maintenance.write_marker("failed", operation_id="op-warm")
    called: list[str] = []
    monkeypatch.setattr(
        sys_mod, "_import_sites_from_config",
        lambda: called.append("import") or {"imported": 0, "changed": False},
    )
    monkeypatch.setattr(
        recovery_auto, "auto_resolve",
        lambda *a, **k: called.append("auto") or [],
    )
    monkeypatch.setattr(
        sys_mod, "_sync_live_config", lambda: called.append("sync")
    )
    monkeypatch.setattr(sys_mod, "_start_watcher", lambda: called.append("watch"))
    monkeypatch.setattr(
        effective, "set_reconcile_pending",
        lambda *a, **k: called.append("pending"),
    )
    monkeypatch.setattr(
        db, "set_runtime_state",
        lambda *a, **k: called.append("state"),
    )
    try:
        warmup.post_unlock_warmup(b"\x01" * 32)
        assert called == ["watch"], called
        called.clear()
        main_mod._lifespan_db_work()
        assert called == ["watch"], called
    finally:
        maintenance.clear_marker()
        db.clear_database_key()


def test_switch_removes_sentinel_before_reconfirm(app_env, monkeypatch):
    init_db()
    old_key = vault.derive_vault_key(b"velha")
    new_key = vault.derive_vault_key(b"nova")
    vault.load_or_create_vault()
    vault.create_sentinel(old_key)

    def _boom(_key):
        raise RuntimeError("crash entre rekey e reconfirm")

    monkeypatch.setattr(vault, "_switch_reconfirm", _boom)
    with pytest.raises(RuntimeError):
        vault.run_password_switch(old_key, new_key)

    assert not vault.sentinel_exists(), (
        "sentinel antigo não pode sobreviver ao rekey"
    )
    # O DB antigo ainda é a fonte de verdade; a chave antiga recria o sentinel.
    vault.create_sentinel(old_key)
    assert vault.verify_sentinel(old_key)


def _make_capsule(key: bytes) -> dict:
    return quarantine.create_capsule(
        key, anomaly_type="missing_profile", action="forget",
        entity_id="p1", origin="manual",
        metadata={"personas": [{
            "id": "p1", "name": "P", "enabled": 1, "sort_order": 0,
        }]},
    )


def _capsule_opens(cap: dict, key: bytes) -> bool:
    try:
        quarantine.extract_capsule(
            Path(cap["path"]), None, vault_key=key
        )
    except quarantine.CapsuleCorrupt:
        return False
    return True


def test_switch_rekey_failure_restores_quarantine_old_key(
    app_env, monkeypatch
):
    init_db()
    vault.load_or_create_vault()
    old_key = vault.derive_vault_key(b"velha")
    new_key = vault.derive_vault_key(b"nova")
    vault.create_sentinel(old_key)
    cap = _make_capsule(old_key)

    from pwm import db

    monkeypatch.setattr(
        db, "rekey_database",
        lambda _key: (_ for _ in ()).throw(RuntimeError("rekey failed")),
    )
    result = vault.run_password_switch(old_key, new_key)
    assert result["complete"] is False
    assert result["stage"] == "rekey"
    assert _capsule_opens(cap, old_key)
    assert not _capsule_opens(cap, new_key)
    assert not list(quarantine.quarantine_dir().glob("*.rewrap.bak"))


def test_switch_cancel_after_rewrap_restores_sentinel_and_capsules(app_env):
    init_db()
    vault.load_or_create_vault()
    old_key = vault.derive_vault_key(b"velha")
    new_key = vault.derive_vault_key(b"nova")
    vault.create_sentinel(old_key)
    cap = _make_capsule(old_key)

    class CancelAfterRewrap:
        def __init__(self) -> None:
            self.checks = 0
            self.metadata: dict = {}

        def update(self, **fields) -> dict:
            self.metadata.update(fields)
            return self.metadata

        def check(self, phase=None) -> None:
            self.checks += 1
            if self.checks >= 2:
                raise maintenance.MaintenanceCancelled("cancel requested")

    with pytest.raises(maintenance.MaintenanceCancelled):
        vault.run_password_switch(
            old_key, new_key, lock=CancelAfterRewrap()
        )

    assert vault.sentinel_exists()
    assert vault.verify_sentinel(old_key)
    assert vault.read_vault_state() is None
    assert _capsule_opens(cap, old_key)
    assert not _capsule_opens(cap, new_key)
    assert not list(quarantine.quarantine_dir().glob("*.rewrap.bak"))


def test_request_cancel_does_not_rewrite_lock_metadata(app_env):
    """Achado 15: cancelar não pode reescrever o arquivo do lock."""
    lock = maintenance.acquire(operation_id="op-cancel", timeout=0.2)
    try:
        lock_path = maintenance.lock_path()
        before = lock_path.read_bytes()
        assert maintenance.request_cancel("op-cancel") is True
        assert lock_path.read_bytes() == before, (
            "audit #15: request_cancel rewrote the lock metadata file"
        )
        with pytest.raises(maintenance.MaintenanceCancelled):
            lock.check("decrypt")
    finally:
        lock.release()
