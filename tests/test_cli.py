import os
import stat

from db_helpers import add_persona, add_site, init_db, make_profile
from typer.testing import CliRunner

from pwm import config
from pwm import desktop as desktop_mod
from pwm.cli import app

runner = CliRunner()


def test_init_fresh_bootstraps_everything(app_env):
    result = runner.invoke(app, ["init"], input="admin-pass\nadmin-pass\n")
    assert result.exit_code == 0, result.output
    env_file = app_env.parent / ".env"
    assert "ADMIN_PASSWORD_HASH=$2b$" in env_file.read_text()
    assert (app_env / "persona_manager.db").exists()


def test_init_env_owner_only(app_env):
    """Hash bcrypt é alvo de brute-force offline: .env deve ficar 0600."""
    runner.invoke(app, ["init"], input="admin-pass\nadmin-pass\n")
    env_file = app_env.parent / ".env"
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600


def test_init_hardens_preexisting_loose_env(app_env):
    """Self-healing: init deve endurecer .env pré-existente permissivo."""
    env_file = app_env.parent / ".env"
    env_file.write_text("ADMIN_PASSWORD_HASH=$2b$12$fixedhash\n")
    os.chmod(env_file, 0o664)
    config.get_settings.cache_clear()

    result = runner.invoke(app, ["init"])  # NÃO deve perguntar senha de novo
    assert result.exit_code == 0, result.output
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600
    assert env_file.read_text() == "ADMIN_PASSWORD_HASH=$2b$12$fixedhash\n"


def test_init_second_run_preserves_hash(app_env):
    env_file = app_env.parent / ".env"
    env_file.write_text("ADMIN_PASSWORD_HASH=$2b$12$fixedhash\n")
    config.get_settings.cache_clear()

    result = runner.invoke(app, ["init"])  # NÃO deve perguntar senha de novo
    assert result.exit_code == 0, result.output
    assert "Defina a senha" not in result.output
    assert env_file.read_text() == "ADMIN_PASSWORD_HASH=$2b$12$fixedhash\n"


def test_crypto_command_smoke():
    result = runner.invoke(app, ["crypto-test"])
    assert result.exit_code == 0, result.output
    assert "OK" in result.output


# ------------------------------------------------------------------ Fase 2


def test_merge_command_smoke(app_env):
    init_db()
    add_persona("p1")

    result = runner.invoke(app, ["merge"])

    assert result.exit_code == 0, result.output
    out = app_env / "config.complete.json"
    assert out.exists()
    assert '"personas"' in out.read_text()


def test_sync_command_consistent(app_env):
    init_db()

    result = runner.invoke(app, ["sync"])

    assert result.exit_code == 0, result.output
    assert "consistente" in result.output.lower()


def test_sync_command_reports_anomaly(app_env):
    init_db()
    make_profile(app_env / "profiles", "unmanaged")

    result = runner.invoke(app, ["sync"])

    assert "unmanaged_decrypted" in result.output


def test_desktop_toggle_cli(app_env):
    init_db()
    add_site("app.x")
    (desktop_mod.APPS_DIR / "app.x.desktop").write_text("[Desktop Entry]\n")

    result = runner.invoke(app, ["desktop", "toggle", "app.x"])

    assert result.exit_code == 0, result.output
    assert (desktop_mod.APPS_DIR / "app.x.deskcrypt").exists()


def test_profile_edit_cli_set_pref(app_env):
    init_db()
    make_profile(app_env / "profiles", "p1")

    result = runner.invoke(
        app,
        ["profile", "edit", "p1", "--set", "browser.foo=true", "--set", "title=Olá"],
    )

    assert result.exit_code == 0, result.output
    content = (app_env / "profiles" / "p1" / "user.js").read_text()
    assert 'user_pref("browser.foo", true);' in content
    assert 'user_pref("title", "Olá");' in content


def test_lock_cli_encrypts_profiles(app_env):
    from db_helpers import add_site

    from pwm import profiles_io
    from pwm.db import get_connection

    init_db()
    # Fase 7: lock global opera nos profiles reais
    for pid in ("p1", "p2"):
        d = profiles_io.profile_path(pid)
        d.mkdir(parents=True)
        (d / "user.js").write_text(f'pref("{pid}", 1);\n')
        add_site(pid)
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id = app_id")

    result = runner.invoke(app, ["lock"], input="pw123\n")

    assert result.exit_code == 0, result.output
    assert (app_env / "real-profiles" / "p1.aes").exists()
    assert (app_env / "real-profiles" / "p2.aes").exists()
    assert not profiles_io.profile_path("p1").exists()
    assert "criptografados" in result.output
