"""Guardas do segredo JWT dedicado (Fase 6, hardening) + FS-mode (fix do
deadlock login↔unlock — docs/plans/vault-n-backup-fix.md)."""
import pytest
from db_helpers import init_db

from pwm.security import get_jwt_secret


def _cipher_db_and_lock() -> None:
    """Cifra o DB em repouso e tira a db_key da RAM (cena de restart)."""
    from pwm import db

    init_db()
    db.set_database_key(db.derive_db_key(b"\x01" * 32))
    db.migrate_db_to_cipher(b"\x01" * 32)
    db.clear_database_key()


def test_jwt_secret_generated_and_persistent(app_env):
    init_db()

    first = get_jwt_secret()
    second = get_jwt_secret()

    assert first == second
    assert len(first) >= 40  # base64 de 32 bytes


def test_jwt_secret_persisted_in_runtime_state(app_env):
    from pwm.db import get_runtime_state

    init_db()
    secret = get_jwt_secret()

    state = get_runtime_state("jwt_secret")
    assert state == {"value": secret}


def test_jwt_secret_differs_per_database(app_env, tmp_path, monkeypatch):
    """Segredo não é hardcoded: repos diferentes geram segredos diferentes."""
    from pwm import config

    init_db()
    first = get_jwt_secret()

    # Novo sandbox de DB
    new_data = tmp_path / "other"
    new_data.mkdir()
    monkeypatch.setattr(config, "DATA_DIR", new_data)
    monkeypatch.setattr(config, "DB_PATH", new_data / "persona_manager.db")
    from pwm import db as db_mod
    monkeypatch.setattr(db_mod, "DB_PATH", new_data / "persona_manager.db")

    second = get_jwt_secret()

    assert first != second


async def test_login_token_validates_with_dedicated_secret(client, api_env):
    init_db()
    resp = await client.post("/api/auth/login", json={"password": "testpw"})
    cookie = resp.cookies.get("pwm_session")
    assert cookie

    import jwt as pyjwt

    payload = pyjwt.decode(cookie, get_jwt_secret(), algorithms=["HS256"])
    assert payload["sub"]


# ---------------------------------------------- FS-mode (vault-n-backup-fix)


def test_jwt_secret_locked_falls_back_to_admin_hash(api_env):
    """T-unit-lock: cofre fechado devolve o hash admin (pré-Fase-6) — sem
    levantar e sem tocar o DB (qualquer escrita levantaria o próprio erro)."""
    from pwm import db
    from pwm.config import get_settings

    _cipher_db_and_lock()
    assert db.get_database_key() is None

    secret = get_jwt_secret()

    assert secret == get_settings().admin_password_hash
    assert db.get_database_key() is None, "fallback não seta chave nenhuma"


def test_jwt_secret_locked_without_admin_hash_raises(app_env):
    """Sem hash configurado não há segredo alternativo: o erro propaga
    (o próprio /login já recusa antes, com 500 de `pwm init`)."""
    from pwm import db

    _cipher_db_and_lock()

    with pytest.raises(db.DatabaseLockedError):
        get_jwt_secret()


def test_jwt_secret_returns_dedicated_after_unlock(api_env):
    """T-idempotência: cofre fechado → hash admin; com a chave de volta na
    RAM → o segredo dedicado do `runtime_state` reassume (mesmo valor de
    antes do restart)."""
    from pwm import db
    from pwm.config import get_settings

    init_db()
    dedicated = get_jwt_secret()
    assert dedicated == get_jwt_secret() and dedicated != get_settings().admin_password_hash

    db.set_database_key(db.derive_db_key(b"\x01" * 32))
    db.migrate_db_to_cipher(b"\x01" * 32)
    assert db.db_file_encrypted()
    assert get_jwt_secret() == dedicated, "pós-migração: segredo dedicado intacto"

    db.clear_database_key()
    assert get_jwt_secret() == get_settings().admin_password_hash

    db.set_database_key(db.derive_db_key(b"\x01" * 32))
    assert get_jwt_secret() == dedicated, "unlock: dedicated volta a valer"
