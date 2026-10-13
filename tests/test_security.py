"""Guardas do segredo JWT dedicado (Fase 6, hardening)."""
from db_helpers import init_db

from pwm.security import get_jwt_secret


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
