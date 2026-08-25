import os
import stat

from typer.testing import CliRunner

from pwm import config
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
