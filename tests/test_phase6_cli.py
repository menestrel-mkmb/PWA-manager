"""Guardas dos comandos/rotas de restore e do cofre (Fase 6)."""
import base64

from db_helpers import add_persona, init_db, make_profile
from typer.testing import CliRunner

from pwm.cli import app
from pwm.session import secure_lock
from pwm.vault import derive_vault_key

runner = CliRunner()
KEY_B64 = base64.b64encode(b"\x02" * 32).decode()


def _locked_profile(app_env, pid="p1", password=b"master"):
    init_db()
    add_persona(pid)
    make_profile(app_env / "profiles", pid, content='pref("x", 1);\n')
    secure_lock(derive_vault_key(password))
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
    secure_lock(derive_vault_key(b"master"))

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
    secure_lock(derive_vault_key(b"master"))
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
    from pwm.session import _pack_profile

    init_db()
    add_persona("p1")
    pdir = make_profile(api_env / "profiles", "p1", content='pref("api", 1);\n')
    # Sessão usa b"\x02"*32 como chave; cifra o TAR com a mesma
    encrypt_profile(_pack_profile(pdir), b"\x02" * 32, api_env / "profiles" / "p1.aes")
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
