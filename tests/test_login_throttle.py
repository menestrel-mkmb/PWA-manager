"""Throttle do login (PA-09): 5 falhas consecutivas bloqueiam; sucesso reseta."""
import pytest

from adapter.routes import auth


@pytest.fixture(autouse=True)
def _clean_throttle():
    auth._reset_login_throttle()
    yield
    auth._reset_login_throttle()


async def _attempt(client, password: str = "errada"):
    return await client.post("/api/auth/login", json={"password": password})


async def test_five_failures_block_next_attempt(client):
    for _ in range(auth.LOGIN_MAX_FAILURES):
        assert (await _attempt(client)).status_code == 401

    blocked = await _attempt(client)

    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) >= 1


async def test_block_expires_and_success_resets(client, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(auth, "_now", lambda: now[0])

    for _ in range(auth.LOGIN_MAX_FAILURES):
        assert (await _attempt(client)).status_code == 401
    assert (await _attempt(client)).status_code == 429

    now[0] += auth.LOGIN_BLOCK_BASE_SECONDS + 1
    assert (await _attempt(client, "testpw")).status_code == 200

    # reset: uma falha nova não herda o bloqueio anterior
    assert (await _attempt(client)).status_code == 401


async def test_failure_after_block_doubles(client, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(auth, "_now", lambda: now[0])

    for _ in range(auth.LOGIN_MAX_FAILURES):
        assert (await _attempt(client)).status_code == 401
    first = await _attempt(client)
    assert first.status_code == 429
    first_retry = int(first.headers["retry-after"])

    now[0] += first_retry + 1
    assert (await _attempt(client)).status_code == 401  # consome a janela
    second = await _attempt(client)

    assert second.status_code == 429
    assert int(second.headers["retry-after"]) > first_retry
