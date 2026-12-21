import stat

import bcrypt
import pytest
from pydantic import ValidationError

from pwm.config import (
    MAX_BCRYPT_BYTES,
    Settings,
    ensure_directories,
    get_settings,
    overwrite_admin_hash,
    validate_admin_password,
)


def test_directories_created_owner_only(app_env):
    ensure_directories()
    for d in (app_env, app_env / "profiles", app_env / "backups"):
        assert d.is_dir()
        assert stat.S_IMODE(d.stat().st_mode) == 0o700


def test_security_parameters_locked(app_env):
    """Guarda contra downgrade silencioso de parâmetros de segurança."""
    s = get_settings()
    assert s.pbkdf2_iterations >= 600_000
    assert s.aes_key_size == 32
    assert 0 < s.session_ttl_seconds <= 3600


def test_reads_hash_from_sandboxed_env(app_env):
    (app_env.parent / ".env").write_text("ADMIN_PASSWORD_HASH=$2b$12$abc\n")
    get_settings.cache_clear()
    assert get_settings().admin_password_hash == "$2b$12$abc"


def test_unknown_setting_rejected(app_env):
    with pytest.raises(ValidationError):
        Settings(admin_password_hash="x", unknown_field="y")


def test_settings_are_cached(app_env):
    assert get_settings() is get_settings()


def test_validate_admin_password_counts_bytes(app_env):
    validate_admin_password("a" * MAX_BCRYPT_BYTES)
    with pytest.raises(ValueError, match="72 bytes"):
        validate_admin_password("😀" * 40)


def test_overwrite_admin_hash_wins_over_loaded_env(app_env, monkeypatch):
    """load_dotenv exporta o hash antigo para o processo; a troca precisa
    atualizar o ambiente, senão Settings continua devolvendo o hash velho."""
    (app_env.parent / ".env").write_text("ADMIN_PASSWORD_HASH=old\n")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", "old")
    get_settings.cache_clear()

    overwrite_admin_hash("new-password")

    assert bcrypt.checkpw(
        b"new-password", get_settings().admin_password_hash.encode()
    )
    assert not bcrypt.checkpw(b"old", get_settings().admin_password_hash.encode())


def test_overwrite_admin_hash_preserves_other_env_keys(app_env, monkeypatch):
    """Achado 6: trocar a senha de admin não pode apagar o resto do .env."""
    env = app_env.parent / ".env"
    env.write_text(
        "PBKDF2_ITERATIONS=100000\n"
        "SESSION_TTL_SECONDS=300\n"
        "ADMIN_PASSWORD_HASH=old\n"
    )
    monkeypatch.delenv("PBKDF2_ITERATIONS", raising=False)
    monkeypatch.delenv("SESSION_TTL_SECONDS", raising=False)
    get_settings.cache_clear()

    overwrite_admin_hash("new-password")

    text = env.read_text()
    assert "PBKDF2_ITERATIONS=100000" in text
    assert "SESSION_TTL_SECONDS=300" in text
    assert "ADMIN_PASSWORD_HASH=" in text
    assert stat.S_IMODE(env.stat().st_mode) == 0o600
