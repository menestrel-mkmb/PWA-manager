"""Guardas da Fase 5: resoluções novas, strict, deadline e shutdown-lock."""
import base64
import sqlite3

import pytest
from db_helpers import add_persona, init_db, make_profile

from pwm.recovery import run_full_scan

KEY_B64 = base64.b64encode(b"\x03" * 32).decode()


async def _auth(client):
    await client.post("/api/auth/login", json={"password": "testpw"})
    r = await client.post("/api/auth/unlock", json={"aes_key_b64": KEY_B64})
    assert r.status_code == 204


# ------------------------------------------------------------------ pending_decrypt


async def test_pending_decrypt_complete_uses_session_key(client, api_env):
    """Ciclo interrompido: mantém o .aes completo e quarentena a pasta."""
    init_db()
    await _auth(client)
    add_persona("alvo")
    d = make_profile(api_env / "profiles", "alvo")
    from pwm.crypto import encrypt_profile

    encrypt_profile(b"antigo", b"\x03" * 32, api_env / "profiles" / "alvo.aes")

    manifest = (await client.get("/api/recovery/manifest")).json()
    pend = [a for a in manifest["anomalies"] if a["type"] == "pending_decrypt"]
    assert len(pend) == 1 and pend[0]["entity_id"] == "alvo"

    resp = await client.post("/api/recovery/resolve",
                             json={"type": "pending_decrypt",
                                   "entity_id": "alvo", "action": "complete"})
    body = resp.json()
    assert resp.status_code == 200 and body["status"] == "completed"

    # o .aes original (cópia completa) NÃO é sobrescrito; o dir vai à quarentena
    from pwm import quarantine
    from pwm.crypto import decrypt_profile

    blob = decrypt_profile(api_env / "profiles" / "alvo.aes", b"\x03" * 32)
    assert blob == b"antigo"
    assert not d.exists()
    items = quarantine.list_capsules()["items"]
    assert items and items[0]["anomaly_type"] == "pending_decrypt"


async def test_pending_decrypt_discard_keeps_archive(client, api_env):
    init_db()
    await _auth(client)  # sentinel com o cofre limpo; o `.aes` chega depois
    make_profile(api_env / "profiles", "lixo")
    from pwm.crypto import encrypt_profile

    encrypt_profile(b"bom", b"x", api_env / "profiles" / "lixo.aes")

    resp = await client.post("/api/recovery/resolve", json={
        "type": "pending_decrypt", "entity_id": "lixo", "action": "discard"})
    assert resp.json()["status"] == "discarded"
    assert (api_env / "profiles" / "lixo.aes").exists()   # .aes original mantido
    assert not (api_env / "profiles" / "lixo").exists()   # dir parcial fora


# ------------------------------------------------------------------ missing_profile


async def test_missing_relink_and_restore_archive(client, api_env):
    init_db()
    add_persona("mudou")
    make_profile(api_env / "profiles", "nome-novo")
    from pwm.crypto import encrypt_profile

    encrypt_profile(b"hist", b"x", api_env / "backups" / "sumiu.aes")
    add_persona("sumiu")

    await _auth(client)

    r1 = await client.post("/api/recovery/resolve", json={
        "type": "missing_profile", "entity_id": "mudou",
        "action": "relink", "target": "nome-novo"})
    assert r1.json()["status"] == "relinked"
    assert (api_env / "profiles" / "mudou" / "user.js").exists()

    r2 = await client.post("/api/recovery/resolve", json={
        "type": "missing_profile", "entity_id": "sumiu",
        "action": "restore_archive"})
    assert r2.json()["status"] == "archive_restored"
    assert (api_env / "profiles" / "sumiu.aes").exists()

    # sync limpo para ambas
    report = (await client.get("/api/sync")).json()
    ids = {a["entity_id"] for a in report["anomalies"]}
    assert "mudou" not in ids and "sumiu" not in ids


# ------------------------------------------------------------------ config_drift snapshot


async def test_config_drift_restore_snapshot_global_reset(client, api_env):
    init_db()
    live = api_env.parent / "live-config.json"

    await _auth(client)
    # Depois do unlock: o warm-up agora regenera live inválido (PA-10) e cria
    # snapshot. Remove os snapshots para exercitar o 404 explícito.
    live.write_text("{quebrado")
    (api_env / "config.complete.json").unlink(missing_ok=True)
    (api_env / "config.last_valid.json").unlink(missing_ok=True)

    resp = await client.post("/api/recovery/resolve", json={
        "type": "config_drift", "entity_id": "__global_reset__",
        "action": "restore_snapshot"})

    # Sem snapshots gerados ainda => 404 explícito (nunca silencioso)
    assert resp.status_code == 404

    # Gera snapshot e repete: agora restaura byte-a-byte
    from pwm.merge import write_config

    write_config(api_env / "config.complete.json")
    good = (api_env / "config.complete.json").read_bytes()

    resp = await client.post("/api/recovery/resolve", json={
        "type": "config_drift", "entity_id": "__global_reset__",
        "action": "restore_snapshot"})
    assert resp.json()["status"] == "snapshot_restored"
    assert live.read_bytes() == good


def test_restore_snapshot_locks_and_replaces_atomically(app_env, monkeypatch):
    import os
    import stat
    from contextlib import contextmanager

    from pwm import config, sync

    init_db()
    snapshot = app_env / "config.complete.json"
    snapshot.write_text('{"restored": true}\n')
    os.chmod(snapshot, 0o644)
    config.LIVE_CONFIG_PATH.write_text('{"old": true}\n')
    entered: list[bool] = []

    @contextmanager
    def fake_ops():
        entered.append(True)
        yield

    monkeypatch.setattr(sync, "profile_ops", fake_ops)
    sync.restore_snapshot()

    assert entered == [True]
    assert config.LIVE_CONFIG_PATH.read_text() == '{"restored": true}\n'
    assert stat.S_IMODE(config.LIVE_CONFIG_PATH.stat().st_mode) == 0o600


# ------------------------------------------------------------------ session deadline


def test_store_any_key_returns_first_alive():
    from adapter.session_store import SecureSessionStore

    s = SecureSessionStore(ttl_seconds=60)
    assert s.any_key() is None
    s.set_key("a", b"\x01" * 32)
    s.set_key("b", b"\x02" * 32)
    assert s.any_key() in (b"\x01" * 32, b"\x02" * 32)


# ------------------------------------------------------------------ lifespan shutdown-lock


async def test_lifespan_shutdown_applies_emergency_lock(client, api_env):
    """SIGTERM com sessão aberta => profiles REAIS criptografados (Fase 7)."""
    from db_helpers import add_site
    from httpx import ASGITransport, AsyncClient

    from pwm import profiles_io
    from pwm.db import get_connection

    init_db()
    d = profiles_io.profile_path("shutdown-me")
    d.mkdir(parents=True)
    (d / "user.js").write_text("x")
    add_site("shutdown-me")
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id = app_id")

    from adapter.dependencies import get_session_store
    from adapter.main import app, lifespan

    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport,
        base_url="http://test",
        headers={"Accept-Language": "pt-BR"},
    ) as c:
        await c.post("/api/auth/login", json={"password": "testpw"})
        await c.post("/api/auth/unlock", json={"aes_key_b64": KEY_B64})

        # Executa o lifespan manualmente: startup + SHUTDOWN (wipe/lock)
        async with lifespan(app):
            pass

    assert get_session_store()._store == {}
    assert profiles_io.archive_path("shutdown-me").exists()
    assert profiles_io.profile_path("shutdown-me").is_dir()

    # Sessão pós-shutdown é revogada
    resp = await client.get("/api/personas")
    assert resp.status_code in (401, 403)


# ------------------------------------------------------------------ db helpers diretos


def test_verify_integrity_paths(app_env):
    from pwm.db import initialize_db, verify_integrity

    # DB inexistente
    assert verify_integrity()["ok"] is False

    initialize_db()
    assert verify_integrity()["ok"] is True

    # Corrompido (exceção virá como ok=False, não como crash)
    (app_env / "persona_manager.db").write_bytes(b"lixo" * 32)
    assert verify_integrity()["ok"] is False


def test_backup_db_creates_restricted_copy(app_env):
    import stat

    from pwm.db import backup_db, initialize_db

    initialize_db()
    dest = backup_db()
    assert dest.exists() and dest.parent.name == "backups"
    assert stat.S_IMODE(dest.stat().st_mode) == 0o600

    # Cópia abre como SQLite válido
    conn = sqlite3.connect(str(dest))
    tables = conn.execute(
        "SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
    conn.close()
    assert tables >= 5


def test_recovery_strict_raises_systemexit_on_corrupt_db(app_env):
    from pwm.db import initialize_db
    from pwm.recovery import run_full_scan

    initialize_db()
    m = run_full_scan(strict=True)          # íntegro: passa
    assert m["integrity"]["db_ok"] is True

    (app_env / "persona_manager.db").write_bytes(b"corrompido" * 10)
    with pytest.raises(SystemExit):
        run_full_scan(strict=True)


def test_recovery_manifest_lists_missing_profiles(app_env):
    init_db()
    from db_helpers import add_persona
    # Fase 6: o store gerenciado (data/profiles/) é keyed por persona
    add_persona("ghostpersona")
    m = run_full_scan()
    assert "ghostpersona" in m["anomalies"]["missing_profiles"]
    assert m["requires_auth"] is True

