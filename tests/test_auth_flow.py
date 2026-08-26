"""Testes de integração: fluxo auth completo, SSE lock e key wiping."""
import base64

from db_helpers import init_db, make_profile
from httpx import ASGITransport, AsyncClient

from adapter.dependencies import get_session_store

KEY_B64 = base64.b64encode(b"\x01" * 32).decode()


async def _login(client, password: str = "testpw"):
    return await client.post("/api/auth/login", json={"password": password})


# ------------------------------------------------------------------ login


async def test_login_ok_sets_httponly_strict_cookie(client):
    resp = await _login(client)

    assert resp.status_code == 200
    set_cookie = resp.headers["set-cookie"].lower()
    assert "pwm_session=" in set_cookie
    assert "httponly" in set_cookie
    assert "samesite=strict" in set_cookie
    assert "max-age=900" in set_cookie


async def test_login_wrong_password_401_no_cookie(client):
    resp = await _login(client, "senha-errada")

    assert resp.status_code == 401
    assert "pwm_session" not in resp.cookies


async def test_login_unconfigured_hash_returns_500(app_env):
    # app_env NÃO cria hash: exatamente o cenário pós `rm .env`
    from adapter.main import app

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        resp = await c.post("/api/auth/login", json={"password": "qualquer"})

    assert resp.status_code == 500
    assert "pwm init" in resp.json()["detail"]


# ------------------------------------------------------------------ unlock


async def test_unlock_requires_jwt(client):
    resp = await client.post("/api/auth/unlock", json={"aes_key_b64": KEY_B64})
    assert resp.status_code == 401


async def test_unlock_rejects_wrong_key_size(client):
    await _login(client)
    bad = base64.b64encode(b"\x00" * 16).decode()

    resp = await client.post("/api/auth/unlock", json={"aes_key_b64": bad})

    assert resp.status_code == 422


async def test_unlock_accepts_valid_key(client):
    await _login(client)

    resp = await client.post("/api/auth/unlock", json={"aes_key_b64": KEY_B64})

    assert resp.status_code == 204


# ------------------------------------------------------------------ protegidos


async def test_personas_without_cookie_401(client):
    resp = await client.get("/api/personas")
    assert resp.status_code == 401


async def test_personas_without_unlock_403(client):
    """Critério de aceite: login sem unlock => 403 'faça unlock'."""
    await _login(client)

    resp = await client.get("/api/personas")

    assert resp.status_code == 403
    assert "unlock" in resp.json()["detail"].lower()


async def test_personas_after_unlock_200_empty(client):
    init_db()
    await _login(client)
    await client.post("/api/auth/unlock", json={"aes_key_b64": KEY_B64})

    resp = await client.get("/api/personas")

    assert resp.status_code == 200
    assert resp.json() == []


# ------------------------------------------------------------------ CORS


async def test_cors_preflight_allowed_for_vite_origin(client):
    resp = await client.options(
        "/api/personas",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
        },
    )

    assert resp.status_code in (200, 204)
    assert resp.headers["access-control-allow-origin"] == "http://localhost:5173"


async def test_cors_preflight_blocked_for_unknown_origin(client):
    resp = await client.options(
        "/api/personas",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "GET",
        },
    )

    assert resp.status_code == 400
    assert "access-control-allow-origin" not in resp.headers


# ------------------------------------------------------------------ SSE lock


async def test_full_flow_login_unlock_lock_wipes_and_revokes(client, api_env):
    """O fluxo inteiro do diagrama §1.2, ponta a ponta."""
    init_db()
    profiles_dir = api_env / "profiles"
    make_profile(profiles_dir, "pa")
    make_profile(profiles_dir, "pb")

    # 1. Login -> cookie JWT
    assert (await _login(client)).status_code == 200

    # 2. Unlock com chave derivada (no browser real seria PBKDF2)
    r = await client.post("/api/auth/unlock", json={"aes_key_b64": KEY_B64})
    assert r.status_code == 204

    # 3. Acesso protegido funciona
    assert (await client.get("/api/personas")).status_code == 200

    # 4. Lock via SSE
    events: list[tuple[str | None, str]] = []
    async with client.stream("POST", "/api/actions/lock") as resp:
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")

        current_event = None
        async for line in resp.aiter_lines():
            if line.startswith("event:"):
                current_event = line.split(":", 1)[1].strip()
            elif line.startswith("data:") and current_event:
                events.append((current_event, line.split(":", 1)[1].strip()))

    names = [e for e, _ in events]
    assert "complete" in names
    assert names[-1] == "wiped"

    complete_payload = next(d for e, d in events if e == "complete")
    assert '"encrypted"' in complete_payload
    assert '"pa"' in complete_payload and '"pb"' in complete_payload

    # 5. Chave wiped da RAM
    assert get_session_store()._store == {}

    # 6. Cookie invalidado no stream + acesso negado
    assert (await client.get("/api/personas")).status_code == 401

    # 7. Artefatos do core: aes criados, dirs removidos
    assert (profiles_dir / "pa.aes").exists()
    assert not (profiles_dir / "pa").exists()


async def test_sync_endpoint_reports_via_core(client, api_env):
    """Checklist: pwm.sync mapeado para HTTP (read-only)."""
    init_db()
    make_profile(api_env / "profiles", "unmanaged")

    await _login(client)
    await client.post("/api/auth/unlock", json={"aes_key_b64": KEY_B64})

    resp = await client.get("/api/sync")

    assert resp.status_code == 200
    body = resp.json()
    assert {"anomalies", "requires_resolution", "fs_consistent"} <= set(body.keys())
    assert body["requires_resolution"] is True
    assert any(a["type"] == "unmanaged_decrypted" for a in body["anomalies"])
