"""Guardas das rotas de recovery, sites e crypto-params."""
import base64

from db_helpers import add_persona, add_site, assign, init_db

from pwm.crypto import derive_key
from pwm.db import get_connection

KEY_B64 = base64.b64encode(b"\x02" * 32).decode()


async def _auth(client):
    await client.post("/api/auth/login", json={"password": "testpw"})
    r = await client.post("/api/auth/unlock", json={"aes_key_b64": KEY_B64})
    assert r.status_code == 204


# ------------------------------------------------------------------ manifest


async def test_manifest_requires_auth_flag(client, api_env):
    init_db()
    (api_env / "profiles" / "stray").mkdir()
    (api_env / "profiles" / "stray" / "user.js").write_text("x")
    await _auth(client)

    resp = await client.get("/api/recovery/manifest")

    body = resp.json()
    assert resp.status_code == 200
    assert body["requires_auth"] is True
    assert any(a["type"] == "unmanaged_decrypted" for a in body["anomalies"])


async def test_manifest_requires_unlock(client):
    await _login_only(client)
    assert (await client.get("/api/recovery/manifest")).status_code == 403


async def _login_only(client):
    await client.post("/api/auth/login", json={"password": "testpw"})


# ------------------------------------------------------------------ resolve


async def test_resolve_unmanaged_archive_encrypts_and_removes(client, api_env):
    init_db()
    pdir = api_env / "profiles" / "stray"
    pdir.mkdir()
    (pdir / "user.js").write_text("data")

    await _auth(client)
    resp = await client.post("/api/recovery/resolve", json={
        "type": "unmanaged_decrypted", "entity_id": "stray", "action": "archive",
    })

    body = resp.json()
    assert resp.status_code == 200
    assert body["status"] == "archived"
    assert (api_env / "profiles" / "stray.aes").exists()
    assert not pdir.exists()

    # archive é decritografável com a MESMA chave da sessão
    from pwm.crypto import decrypt_profile
    blob = decrypt_profile(api_env / "profiles" / "stray.aes", b"\x02" * 32)
    assert b"user.js\x00" in blob


async def test_resolve_unmanaged_import_creates_managed_persona(client, api_env):
    init_db()
    make_stray = api_env / "profiles" / "novo-perfil"
    make_stray.mkdir()

    await _auth(client)
    resp = await client.post("/api/recovery/resolve", json={
        "type": "unmanaged_decrypted",
        "entity_id": "novo-perfil",
        "action": "import",
    })

    assert resp.json()["status"] == "imported"

    personas = (await client.get("/api/personas")).json()
    assert any(p["id"] == "novo-perfil" for p in personas)

    # sync não flaggeia mais como unmanaged
    report = (await client.get("/api/sync")).json()
    types = {a["type"] for a in report["anomalies"]}
    assert "unmanaged_decrypted" not in types


async def test_resolve_orphan_moves_to_backup(client, api_env):
    init_db()
    # `_auth` primeiro: o sentinel nasce com o cofre limpo; o `.aes` órfão
    # aparece DEPOIS (docs/fix-vault-key-mismatch.md §2.1 — um `.aes` que a
    # chave da sessão não abriria recusaria o unlock).
    await _auth(client)
    (api_env / "profiles" / "lost.aes").write_bytes(b"\x00" * 49)

    resp = await client.post("/api/recovery/resolve", json={
        "type": "orphan_archive", "entity_id": "lost", "action": "archive",
    })

    body = resp.json()
    assert body["status"] == "moved_to_backup"
    from pathlib import Path

    from pwm import quarantine

    assert Path(body["path"]).exists()
    assert Path(body["path"]).name.endswith(".tar.aes")
    assert not (api_env / "profiles" / "lost.aes").exists()
    items = quarantine.list_capsules()["items"]
    assert items and items[0]["anomaly_type"] == "orphan_archive"
    assert items[0]["status"] == "available"


async def test_resolve_missing_forget_removes_persona(client):
    init_db()
    add_persona("ghost")
    add_site("site-ghost")
    assign("ghost", "site-ghost")

    await _auth(client)
    resp = await client.post("/api/recovery/resolve", json={
        "type": "missing_profile", "entity_id": "ghost", "action": "forget",
    })

    assert resp.json()["status"] == "forgotten"
    personas = (await client.get("/api/personas")).json()
    assert all(p["id"] != "ghost" for p in personas)
    # Sem limpeza, persona_sites órfã infla a tag de contagem sem nome
    with get_connection() as conn:
        left = conn.execute(
            "SELECT 1 FROM persona_sites WHERE persona_id = 'ghost'"
        ).fetchone()
    assert left is None


async def test_resolve_missing_forget_publishes_and_flags_reconcile(client):
    init_db()
    add_persona("ghost", name="Ghost", enabled=True)
    add_site("site-ghost")
    assign("ghost", "site-ghost")
    await _auth(client)
    from pwm.effective import reconcile_pending
    from pwm.merge import publish_config
    from pwm.sync import run_sync

    publish_config()
    resp = await client.post("/api/recovery/resolve", json={
        "type": "missing_profile", "entity_id": "ghost", "action": "forget",
    })
    assert resp.status_code == 200, resp.text
    assert reconcile_pending() is True
    assert not any(
        a["type"] == "config_drift" for a in run_sync().anomalies
    )


async def test_delete_persona_cleans_assignments(client):
    init_db()
    add_persona("p-ghost")
    add_site("site-p")
    assign("p-ghost", "site-p")

    await _auth(client)
    resp = await client.post("/api/personas/p-ghost/delete")

    assert resp.status_code == 200
    with get_connection() as conn:
        assert conn.execute(
            "SELECT 1 FROM persona_sites WHERE persona_id = 'p-ghost'"
        ).fetchone() is None
        # o site em si continua vivo (só perdeu a persona)
        assert conn.execute(
            "SELECT 1 FROM sites WHERE app_id = 'site-p'"
        ).fetchone() is not None


async def test_resolve_config_drift_regenerates(client, api_env):
    init_db()
    add_persona("p1")
    live = api_env.parent / "live-config.json"
    live.write_text('{"drift": true}')

    await _auth(client)
    resp = await client.post("/api/recovery/resolve", json={
        "type": "config_drift", "entity_id": "live-config.json",
        "action": "regenerate",
    })

    import json
    assert resp.json()["status"] == "regenerated"
    # config completo regenerado no DATA_DIR sandbox
    cfg = json.loads((api_env / "config.complete.json").read_text())
    assert "p1" in cfg["personas"]


async def test_resolve_rejects_unsupported_combination(client):
    await _auth(client)
    resp = await client.post("/api/recovery/resolve", json={
        "type": "external_install", "entity_id": "x", "action": "assign",
    })
    assert resp.status_code == 400


async def test_resolve_desktop_visibility_drift_reapply(client, api_env):
    from db_helpers import add_site

    from pwm.desktop import APPS_DIR, toggle_visibility

    init_db()
    add_site("app.one")
    (APPS_DIR / "app.one.desktop").write_text("[Desktop Entry]\n")
    toggle_visibility("app.one", hide=True)
    (APPS_DIR / "app.one.desktop").write_text("[Desktop Entry]\n")  # recriado

    await _auth(client)
    resp = await client.post("/api/recovery/resolve", json={
        "type": "desktop_visibility_drift", "entity_id": "app.one",
        "action": "reapply",
    })

    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "reapplied"
    assert not (APPS_DIR / "app.one.desktop").exists()


async def test_resolve_real_pending_decrypt_complete(client, api_env):
    from pwm import profiles_io

    init_db()
    await _auth(client)  # sentinel com o cofre limpo; o `.aes` chega depois
    add_site("app1")
    from pwm.db import get_connection
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id = 'P1'")
    d = profiles_io.profile_path("P1")
    d.mkdir(parents=True)
    aes = profiles_io.archive_path("P1")
    aes.parent.mkdir(parents=True, exist_ok=True)
    aes.write_bytes(b"PWM2\x01" + b"\x00" * 48)

    resp = await client.post("/api/recovery/resolve", json={
        "type": "real_pending_decrypt", "entity_id": "P1", "action": "complete",
    })

    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "completed"
    assert d.exists()
    assert aes.exists()


async def test_resolve_404_when_entity_missing(client, api_env):
    init_db()
    await _auth(client)
    resp = await client.post("/api/recovery/resolve", json={
        "type": "unmanaged_decrypted", "entity_id": "fantasma", "action": "archive",
    })
    assert resp.status_code == 404


async def test_resolve_real_missing_forget(client, api_env):
    """F8: profile real ausente (sem dir e sem .aes) sai do DB e não prende a RecoveryView."""
    from db_helpers import assign as helper_assign

    init_db()
    add_persona("P1")
    add_site("site-a")
    helper_assign("P1", "site-a")
    from pwm.db import get_connection
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id = 'P1'")
    # Simula profile ausente: nem dir, nem .aes

    await _auth(client)
    resp = await client.post("/api/recovery/resolve", json={
        "type": "real_missing_profile", "entity_id": "P1", "action": "forget",
    })

    assert resp.status_code == 200, resp.text
    assert resp.json()["sites_removed"] == 1
    personas = (await client.get("/api/personas")).json()
    assert all(p["id"] != "P1" for p in personas)
    # Sem mais referências → sync não volta a sinalizar
    import json
    assert "P1" not in json.dumps((await client.get("/api/recovery/manifest")).json())


# ------------------------------------------------------------------ finalize


async def test_finalize_returns_clean_state(client, api_env):
    init_db()
    add_persona("ok-persona")
    (api_env / "profiles" / "ok-persona").mkdir()

    await _auth(client)
    resp = await client.post("/api/recovery/finalize")

    body = resp.json()
    assert body["requires_auth"] is False
    assert body["anomalies"] == []


# ------------------------------------------------------------------ sites


async def test_sites_list_all_and_filtered(client):
    init_db()
    add_persona("pa")
    add_persona("pb")
    add_site("site-a", name="Alpha")
    add_site("site-b", name="Beta")
    assign("pa", "site-a")
    assign("pb", "site-b")

    await _auth(client)

    all_sites = (await client.get("/api/sites")).json()
    assert len(all_sites) == 2

    filtered = (await client.get("/api/sites?persona_id=pa")).json()
    assert [s["app_id"] for s in filtered] == ["site-a"]
    assert filtered[0]["name"] == "Alpha"


async def test_sites_list_sorted_az_case_insensitive(client):
    """A→Z case-insensitive por padrão (docs/refactor-async-life-cycles.md, §1.2)."""
    init_db()
    add_site("s1", name="apple")
    add_site("s2", name="Zebra")
    add_site("s3", name="Banana")

    await _auth(client)

    names = [s["name"] for s in (await client.get("/api/sites")).json()]
    assert names == ["apple", "Banana", "Zebra"]


# ------------------------------------------------------------------ system


async def test_crypto_params_shape_and_stable_salt(client):
    init_db()
    await _auth(client)

    first = (await client.get("/api/config/crypto-params")).json()
    second = (await client.get("/api/config/crypto-params")).json()

    assert first["iterations"] >= 600_000
    assert first["hash"] == "SHA-256"
    assert len(base64.b64decode(first["salt_b64"])) == 16
    assert first == second  # salt estável entre chamadas

    # derivação browser-side bate com o core usando esses parâmetros
    expected = derive_key(b"pw", base64.b64decode(first["salt_b64"]))
    assert len(expected) == 32


async def test_crypto_params_accessible_with_login_only(client):
    """Regression do deadlock: params são PRÉ-requisito do unlock,
    logo não podem exigir a chave que só o unlock armazena."""
    init_db()
    await _login_only(client)

    resp = await client.get("/api/config/crypto-params")

    assert resp.status_code == 200
    assert "salt_b64" in resp.json()


async def test_crypto_params_requires_login(client):
    resp = await client.get("/api/config/crypto-params")
    assert resp.status_code == 401


async def test_crypto_params_iterations_match_vault(client):
    """Fase 7/F4: iterações do browser devem bater com o vault (rescue)."""
    from pwm.vault import get_vault_iterations

    init_db()
    await _login_only(client)

    params = (await client.get("/api/config/crypto-params")).json()

    assert params["iterations"] == get_vault_iterations()


async def test_sites_sync_applies_state(client, api_env):
    """F10-D3: /sites/sync importa E reconcilia (descriptografa ativo)."""
    from pwm import profiles_io
    from pwm.db import get_connection
    from pwm.session import lock_profile

    init_db()
    add_persona("p", enabled=True)
    add_site("app.one", name="App Um")
    assign("p", "app.one")
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id = 'P1' WHERE app_id = 'app.one'")
    d = profiles_io.profile_path("P1")
    d.mkdir(parents=True)
    (d / "user.js").write_text("x")
    lock_profile("P1", b"\x02" * 32, force=True)  # perfil ATIVO criptografado
    assert profiles_io.archive_path("P1").exists()

    await _auth(client)
    resp = await client.post("/api/sites/sync")

    body = resp.json()
    assert resp.status_code == 200, resp.text
    assert "P1" in body["unlocked"]
    assert profiles_io.profile_path("P1").is_dir()


async def test_apply_sse_streams_progress_and_complete(client, api_env):
    """F10-D7: /actions/apply emite progress e complete e criptografa inativo."""
    from pwm import profiles_io
    from pwm.db import get_connection

    init_db()
    add_persona("p", enabled=False)
    add_site("app.one", name="App Um")
    assign("p", "app.one")
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id = 'P1' WHERE app_id = 'app.one'")
    d = profiles_io.profile_path("P1")
    d.mkdir(parents=True)
    (d / "user.js").write_text("x")

    await _auth(client)
    resp = await client.post("/api/actions/apply")

    assert resp.status_code == 200, resp.text
    assert "event: progress" in resp.text
    assert "event: complete" in resp.text
    assert profiles_io.archive_path("P1").exists()
    d.is_dir()
    assert not (d / "cookies.sqlite").exists()


async def test_status_reports_reconcile_pending(client, api_env):
    from pwm.effective import set_reconcile_pending

    init_db()
    await _auth(client)
    set_reconcile_pending(True)
    try:
        resp = await client.get("/api/status")
        assert resp.json()["reconcile_pending"] is True
    finally:
        set_reconcile_pending(False)


async def test_status_reports_firefoxpwa_dependency(client, api_env, monkeypatch):
    """Parte A: a UI só pode avisar 'runtime ausente' se a /status expuser."""
    from pwm import firefoxpwa

    init_db()
    await _auth(client)

    monkeypatch.setattr(firefoxpwa, "cli_path", lambda: None)
    resp = await client.get("/api/status")
    assert resp.status_code == 200, resp.text
    assert resp.json()["firefoxpwa_ok"] is False

    monkeypatch.setattr(firefoxpwa, "cli_path", lambda: "/usr/bin/firefoxpwa")
    resp = await client.get("/api/status")
    assert resp.json()["firefoxpwa_ok"] is True


def test_has_encrypted_active_profiles(app_env):
    """F10-D4: boot detecta perfil ativo criptografado sem a chave."""
    from pwm import profiles_io
    from pwm.db import get_connection
    from pwm.effective import has_encrypted_active_profiles
    from pwm.session import lock_profile

    init_db()
    add_persona("p", enabled=True)
    add_site("app.one", name="App Um")
    assign("p", "app.one")
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id = 'P1' WHERE app_id = 'app.one'")
    d = profiles_io.profile_path("P1")
    d.mkdir(parents=True)
    (d / "user.js").write_text("x")
    lock_profile("P1", b"\x02" * 32, force=True)

    assert has_encrypted_active_profiles() is True
