import stat

import pytest
from pydantic import ValidationError

from pwm.config import Settings, ensure_directories, get_settings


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
