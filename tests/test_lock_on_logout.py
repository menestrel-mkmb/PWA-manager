"""Fase 11 (F11-E1): "criptografar tudo ao encerrar sessão" é opcional.

Padrão ligado (comportamento histórico). Desligado: logout e shutdown apenas
encerram a sessão (chave sai da RAM, cookie invalidado) e NÃO tocam nos
profiles — a criptografia dos perfis INATIVOS no apply/toggle continua.
"""
import base64

from db_helpers import add_site, init_db

from pwm import profiles_io
from pwm.db import get_connection, get_runtime_state

KEY_B64 = base64.b64encode(b"\x02" * 32).decode()


async def _auth(client):
    assert (await client.post("/api/auth/login", json={"password": "testpw"})).status_code == 200
    r = await client.post("/api/auth/unlock", json={"aes_key_b64": KEY_B64})
    assert r.status_code == 204


def _make_real_profile(pid: str) -> None:
    d = profiles_io.profile_path(pid)
    d.mkdir(parents=True)
    (d / "user.js").write_text('pref("x", 1);\n')
    add_site(pid)
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id = app_id")


async def _lock_events(client) -> list[tuple[str | None, str]]:
    events: list[tuple[str | None, str]] = []
    async with client.stream("POST", "/api/actions/lock") as resp:
        assert resp.status_code == 200
        current = None
        async for line in resp.aiter_lines():
            if line.startswith("event:"):
                current = line.split(":", 1)[1].strip()
            elif line.startswith("data:") and current:
                events.append((current, line.split(":", 1)[1].strip()))
    return events


async def test_lock_on_logout_defaults_to_enabled(client, api_env):
    init_db()
    await _auth(client)

    assert (await client.get("/api/settings/lock-on-logout")).json() == {
        "enabled": True,
    }

    r = await client.post("/api/settings/lock-on-logout", json={"enabled": False})
    assert r.json()["enabled"] is False
    assert get_runtime_state("lock_on_logout") == {"enabled": False}


async def test_lock_endpoint_skips_encryption_when_disabled(client, api_env):
    """Sessão termina (RAM limpa + cookie morto), mas os profiles ficam."""
    from adapter.dependencies import get_session_store

    init_db()
    _make_real_profile("pa")
    await _auth(client)
    await client.post("/api/settings/lock-on-logout", json={"enabled": False})

    events = await _lock_events(client)
    names = [e for e, _ in events]
    assert "complete" in names
    assert names[-1] == "wiped"

    import json as _json

    complete = _json.loads(next(d for e, d in events if e == "complete"))
    assert complete["disabled"] is True
    assert complete["encrypted"] == []

    # Nenhum profile cifrado, nenhum menu escondido
    assert profiles_io.profile_path("pa").is_dir()
    assert not profiles_io.archive_path("pa").exists()

    # A sessão de fato termina
    assert get_session_store()._store == {}
    assert (await client.get("/api/personas")).status_code == 401


async def test_lock_endpoint_encrypts_when_enabled(client, api_env):
    """Padrão (ligado): mantém o fluxo histórico de criptografia total."""
    import json as _json

    init_db()
    _make_real_profile("pa")
    await _auth(client)

    assert (await client.get("/api/settings/lock-on-logout")).json()["enabled"] is True

    events = await _lock_events(client)
    complete = _json.loads(next(d for e, d in events if e == "complete"))
    assert "disabled" not in complete
    assert "pa" in complete["encrypted"]
    assert profiles_io.archive_path("pa").exists()
    assert not profiles_io.profile_path("pa").exists()


async def test_lifespan_shutdown_respects_disabled_flag(client, api_env):
    """Shutdown com `lock_on_logout` desligado não cifra e limpa a RAM."""
    init_db()
    _make_real_profile("shutdown-me")
    await _auth(client)
    await client.post("/api/settings/lock-on-logout", json={"enabled": False})

    from adapter.dependencies import get_session_store
    from adapter.main import app, lifespan

    async with lifespan(app):
        pass

    assert get_session_store()._store == {}
    assert not profiles_io.archive_path("shutdown-me").exists()
    assert profiles_io.profile_path("shutdown-me").is_dir()
