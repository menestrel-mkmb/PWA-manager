"""Guardas dos comandos/rotas de restore e do cofre (Fase 6)."""
import base64

from db_helpers import add_persona, init_db, make_profile
from session_helpers import lock_manager_profiles, pack_profile
from typer.testing import CliRunner

from pwm.cli import app
from pwm.vault import derive_vault_key

runner = CliRunner()
KEY_B64 = base64.b64encode(b"\x02" * 32).decode()


def _locked_profile(app_env, pid="p1", password=b"master"):
    init_db()
    add_persona(pid)
    make_profile(app_env / "profiles", pid, content='pref("x", 1);\n')
    lock_manager_profiles(app_env / "profiles", derive_vault_key(password))
    assert (app_env / "profiles" / f"{pid}.aes").exists()


# ------------------------------------------------------------------ CLI


def test_cli_restore_single_profile(app_env):
    _locked_profile(app_env)

    result = runner.invoke(app, ["restore", "p1"], input="master\n")

    assert result.exit_code == 0, result.output
    assert (app_env / "profiles" / "p1" / "user.js").read_text() == 'pref("x", 1);\n'


def test_cli_restore_all(app_env):
    _locked_profile(app_env, "p1")
    add_persona("p2")
    make_profile(app_env / "profiles", "p2")
    lock_manager_profiles(app_env / "profiles", derive_vault_key(b"master"))

    result = runner.invoke(app, ["restore", "--all"], input="master\n")

    assert result.exit_code == 0, result.output
    assert (app_env / "profiles" / "p1").is_dir()
    assert (app_env / "profiles" / "p2").is_dir()


def test_cli_restore_wrong_password_exits_1(app_env):
    _locked_profile(app_env)

    result = runner.invoke(app, ["restore", "p1"], input="errada\n")

    assert result.exit_code == 1


def test_cli_restore_requires_target(app_env):
    init_db()
    result = runner.invoke(app, ["restore"])
    assert result.exit_code == 1


def test_cli_vault_export_and_import(app_env, tmp_path):
    init_db()
    make_profile(app_env / "profiles", "p1")
    lock_manager_profiles(app_env / "profiles", derive_vault_key(b"master"))
    bundle = tmp_path / "rescue.tar.gz"

    exported = runner.invoke(app, ["vault", "export", str(bundle)])
    assert exported.exit_code == 0, exported.output
    assert bundle.exists()

    dest = tmp_path / "restored"
    from pwm import vault

    vault.import_bundle(bundle, dest_dir=dest)
    assert (dest / "vault.json").exists()
    assert (dest / "profiles" / "p1.aes").exists()


# ------------------------------------------------------------------ API


async def _auth(client):
    await client.post("/api/auth/login", json={"password": "testpw"})
    r = await client.post("/api/auth/unlock", json={"aes_key_b64": KEY_B64})
    assert r.status_code == 204


async def test_api_restore_profiles(client, api_env):
    from pwm.crypto import encrypt_profile

    init_db()
    add_persona("p1")
    pdir = make_profile(api_env / "profiles", "p1", content='pref("api", 1);\n')
    # Sessão usa b"\x02"*32 como chave; cifra o TAR com a mesma
    encrypt_profile(pack_profile(pdir), b"\x02" * 32, api_env / "profiles" / "p1.aes")
    import shutil
    shutil.rmtree(pdir)

    await _auth(client)
    resp = await client.post("/api/actions/restore", json={"profile_ids": ["p1"]})

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["restored"] == ["p1"]
    assert (api_env / "profiles" / "p1").is_dir()


async def test_api_restore_requires_unlock(client):
    await client.post("/api/auth/login", json={"password": "testpw"})
    resp = await client.post("/api/actions/restore", json={"profile_ids": ["p1"]})
    assert resp.status_code == 403


async def test_api_restore_empty_request_400(client):
    init_db()
    await _auth(client)
    resp = await client.post("/api/actions/restore", json={})
    assert resp.status_code == 400


# ------------------------------------------------------------------ pending/retry


def _pending_setup(app_env):
    from db_helpers import add_site, assign

    from pwm import profiles_io

    init_db()
    add_persona("p", enabled=False)
    add_site("app.one", name="App Um")
    from pwm.db import get_connection
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id = 'P1'")
    assign("p", "app.one")
    d = profiles_io.profile_path("P1")
    d.mkdir(parents=True)
    (d / "user.js").write_text("x")
    from pwm.desktop import APPS_DIR
    (APPS_DIR / "app.one.desktop").write_text("[Desktop Entry]\n")
    return d


def test_cli_pending_lists_human_label(app_env):
    from db_helpers import InUse

    from pwm.effective import apply_state
    from pwm.vault import derive_vault_key

    d = _pending_setup(app_env)
    with InUse(d):
        apply_state(vault_key=derive_vault_key(b"master"))

    result = runner.invoke(app, ["pending"])

    assert result.exit_code == 0, result.output
    assert "App Um" in result.output  # nome humano, não o ULID da pasta
    assert "in_use" in result.output


def test_cli_pending_empty(app_env):
    init_db()
    result = runner.invoke(app, ["pending"])
    assert result.exit_code == 0
    assert "Nenhuma pend" in result.output


def test_cli_retry_resolves_after_close(app_env):
    from db_helpers import InUse

    from pwm.effective import apply_state, get_pending
    from pwm.vault import derive_vault_key

    d = _pending_setup(app_env)
    with InUse(d):
        apply_state(vault_key=derive_vault_key(b"master"))
    assert get_pending()

    result = runner.invoke(app, ["retry"], input="master\n")

    assert result.exit_code == 0, result.output
    assert get_pending() == []
    assert (app_env / "profiles").exists()


async def test_api_pending_and_retry(client, api_env):
    from db_helpers import InUse

    from pwm.effective import apply_state

    d = _pending_setup(api_env)
    # Sessão API usa b"\x02"*32; cria pending com essa chave
    with InUse(d):
        apply_state(vault_key=b"\x02" * 32)
    await _auth(client)

    listing = await client.get("/api/actions/pending")
    assert listing.status_code == 200
    assert listing.json()["items"][0]["id"] == "P1"
    assert listing.json()["items"][0]["label"] == "App Um"

    resp = await client.post("/api/actions/retry")

    assert resp.status_code == 200, resp.text
    assert "P1" in resp.json()["locked"]
    assert (await client.get("/api/actions/pending")).json()["items"] == []
