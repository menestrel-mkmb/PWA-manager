"""Achado 7: rotas async não podem bloquear o event loop com DB/FS síncrono."""
import asyncio
import time
from contextlib import contextmanager

from db_helpers import add_persona, init_db
from test_phase4_api import _auth


async def _ticks_during(coro) -> int:
    ticks = 0
    stop = asyncio.Event()

    async def ticker() -> None:
        nonlocal ticks
        while not stop.is_set():
            ticks += 1
            await asyncio.sleep(0.01)

    task = asyncio.create_task(ticker())
    await asyncio.sleep(0)
    try:
        await coro
    finally:
        stop.set()
        await task
    return ticks


async def test_status_does_not_block_event_loop(client, api_env, monkeypatch):
    init_db()
    await _auth(client)
    from pwm import effective

    def slow_pending():
        time.sleep(0.2)
        return []

    monkeypatch.setattr(effective, "get_pending", slow_pending)
    ticks = await _ticks_during(client.get("/api/status"))
    assert ticks >= 5, f"audit #7: /status blocked the loop ({ticks} ticks)"


async def test_effective_state_does_not_block_event_loop(
    client, api_env, monkeypatch
):
    init_db()
    await _auth(client)
    import adapter.routes.effective as effective_route

    def slow_view():
        time.sleep(0.2)
        return {"ok": True}

    monkeypatch.setattr(effective_route, "effective_view", slow_view)
    ticks = await _ticks_during(client.get("/api/effective/state"))
    assert ticks >= 5, f"audit #7: /effective/state blocked the loop ({ticks} ticks)"


async def test_sites_does_not_block_event_loop(client, api_env, monkeypatch):
    init_db()
    await _auth(client)
    import adapter.routes.sites as sites_route

    real = sites_route.get_connection

    @contextmanager
    def slow_connection():
        time.sleep(0.2)
        with real() as conn:
            yield conn

    monkeypatch.setattr(sites_route, "get_connection", slow_connection)
    ticks = await _ticks_during(client.get("/api/sites"))
    assert ticks >= 5, f"audit #7: /sites blocked the loop ({ticks} ticks)"


async def test_personas_does_not_block_event_loop(client, api_env, monkeypatch):
    init_db()
    await _auth(client)
    import adapter.routes.personas as personas_route

    real = personas_route.get_connection

    @contextmanager
    def slow_connection():
        time.sleep(0.2)
        with real() as conn:
            yield conn

    monkeypatch.setattr(personas_route, "get_connection", slow_connection)
    ticks = await _ticks_during(client.get("/api/personas"))
    assert ticks >= 5, f"audit #7: /personas blocked the loop ({ticks} ticks)"


async def test_persona_toggle_does_not_block_event_loop(
    client, api_env, monkeypatch
):
    init_db()
    add_persona("slow", name="Slow")
    await _auth(client)
    import adapter.routes.personas as personas_route

    real = personas_route.publish_config

    def slow_publish(*args, **kwargs):
        time.sleep(0.2)
        return real(*args, **kwargs)

    monkeypatch.setattr(personas_route, "publish_config", slow_publish)
    ticks = await _ticks_during(client.post("/api/personas/slow/toggle"))
    assert ticks >= 5, f"persona toggle blocked the loop ({ticks} ticks)"


async def test_scripts_list_does_not_block_event_loop(
    client, api_env, monkeypatch
):
    init_db()
    await _auth(client)
    import pwm.scripts as scripts_mod

    real = scripts_mod.get_connection

    @contextmanager
    def slow_connection():
        time.sleep(0.2)
        with real() as conn:
            yield conn

    monkeypatch.setattr(scripts_mod, "get_connection", slow_connection)
    ticks = await _ticks_during(client.get("/api/scripts"))
    assert ticks >= 5, f"/scripts blocked the loop ({ticks} ticks)"


async def test_pending_list_does_not_block_event_loop(
    client, api_env, monkeypatch
):
    init_db()
    await _auth(client)
    from pwm import effective

    def slow_pending():
        time.sleep(0.2)
        return []

    monkeypatch.setattr(effective, "get_pending", slow_pending)
    ticks = await _ticks_during(client.get("/api/actions/pending"))
    assert ticks >= 5, f"/actions/pending blocked the loop ({ticks} ticks)"
