"""Guardas da feature de instalação automática (watcher + import + install mode).

Cobre três contratos introduzidos no commit do watcher:
1. merge: com install_mode ativo, generate_config() considera TODAS as personas
   (ignora o flag enabled do DB) para sites recém-instalados não sumirem do config.
2. import: _import_sites_from_config() é idempotente e cria/atualiza a persona "All".
3. watcher: _start_watcher/_stop_watcher gerenciam o ciclo de vida da task e o
   _sync_live_config() persiste o drift config vivo.
"""
import asyncio
import json

from db_helpers import add_persona, add_site, assign, init_db

from pwm.db import get_connection, set_runtime_state
from pwm.merge import INSTALL_MODE_KEY, generate_config

# ------------------------------------------------------------------ merge


def test_merge_excludes_disabled_by_default(app_env):
    """Contrato Fase 2 intacto: sem install mode, persona desabilitada some."""
    init_db()
    add_persona("off", "Off", enabled=False)
    add_persona("on", "On", enabled=True)

    cfg = generate_config()

    assert set(cfg["personas"]) == {"on"}


def test_merge_includes_disabled_in_install_mode(app_env):
    """install_mode ativo: TODAS as personas entram, sites não somem do config."""
    init_db()
    add_persona("off", "Off", enabled=False)
    add_persona("on", "On", enabled=True)
    add_site("s1")
    add_site("s2")
    assign("off", "s1")
    assign("on", "s2")

    set_runtime_state(INSTALL_MODE_KEY, {"enabled": True})
    try:
        cfg = generate_config()
        assert set(cfg["personas"]) == {"off", "on"}
        assert "s1" in cfg["personas"]["off"]["sites"]
    finally:
        set_runtime_state(INSTALL_MODE_KEY, {"enabled": False})


def test_merge_returns_to_runtime_after_install_mode(app_env):
    """Desligar o modo restaura o comportamento normal do merge."""
    init_db()
    add_persona("off", "Off", enabled=False)
    add_persona("on", "On", enabled=True)

    set_runtime_state(INSTALL_MODE_KEY, {"enabled": True})
    set_runtime_state(INSTALL_MODE_KEY, {"enabled": False})

    assert set(generate_config()["personas"]) == {"on"}


# ------------------------------------------------------------------ import


def _write_fw_config(path, sites: dict) -> None:
    path.write_text(json.dumps({"sites": sites}, ensure_ascii=False))


def _sample_site(name="Alpha", url="https://a.example"):
    return {
        "config": {"name": name, "document_url": url, "icon_url": f"{url}/icon.png"},
        "manifest": {"name": name, "start_url": url},
        "profile": f"profile-{name.lower()}",
    }


def test_import_sites_creates_all_persona_and_links(app_env, monkeypatch, tmp_path):
    from adapter.routes import system as sys_mod

    init_db()
    cfg_path = tmp_path / "firefoxpwa.json"
    _write_fw_config(cfg_path, {"site-a": _sample_site()})
    monkeypatch.setattr(sys_mod, "_find_firefoxpwa_config", lambda: cfg_path)

    result = sys_mod._import_sites_from_config()

    assert result["imported"] == 1
    assert result["total_in_config"] == 1
    with get_connection() as conn:
        row = conn.execute(
            "SELECT name, url FROM sites WHERE app_id = 'site-a'"
        ).fetchone()
        assert row["name"] == "Alpha"
        all_persona = conn.execute(
            "SELECT id FROM personas WHERE name = 'All'"
        ).fetchone()
        assert all_persona is not None
        links = conn.execute(
            "SELECT COUNT(*) n FROM persona_sites WHERE persona_id = 'all'"
        ).fetchone()["n"]
        assert links == 1


def test_import_sites_is_idempotent(app_env, monkeypatch, tmp_path):
    from adapter.routes import system as sys_mod

    init_db()
    cfg_path = tmp_path / "firefoxpwa.json"
    _write_fw_config(cfg_path, {"site-a": _sample_site()})
    monkeypatch.setattr(sys_mod, "_find_firefoxpwa_config", lambda: cfg_path)

    first = sys_mod._import_sites_from_config()
    second = sys_mod._import_sites_from_config()

    assert first["imported"] == 1
    assert second["imported"] == 0
    assert second["updated"] == 1
    with get_connection() as conn:
        n = conn.execute("SELECT COUNT(*) n FROM sites").fetchone()["n"]
    assert n == 1


def test_import_sites_reports_missing_config(app_env, monkeypatch, tmp_path):
    from adapter.routes import system as sys_mod

    init_db()
    missing = tmp_path / "nao-existe.json"
    monkeypatch.setattr(sys_mod, "_find_firefoxpwa_config", lambda: missing)

    result = sys_mod._import_sites_from_config()

    assert result["imported"] == 0
    assert "error" in result


# ------------------------------------------------------------------ sync live config


def test_sync_live_config_fixes_drift(app_env):
    from adapter.routes.system import _sync_live_config

    init_db()
    add_persona("p1")
    live = app_env.parent / "live-config.json"
    live.write_text('{"drift": true}')

    _sync_live_config()

    assert json.loads(live.read_text()) == generate_config()


def test_sync_live_config_noop_when_in_sync(app_env):
    from adapter.routes.system import _sync_live_config

    init_db()
    add_persona("p1")
    live = app_env.parent / "live-config.json"
    expected = json.dumps(generate_config(), indent=2, ensure_ascii=False) + "\n"
    live.write_text(expected)
    before = live.read_bytes()

    _sync_live_config()

    assert live.read_bytes() == before


# ------------------------------------------------------------------ watcher lifecycle


async def test_watcher_start_stop_manages_task(api_env, monkeypatch):
    from adapter.routes import system as sys_mod

    monkeypatch.setattr(sys_mod, "_last_mtime", 0.0)
    monkeypatch.setattr(sys_mod, "_last_size", -1)
    monkeypatch.setattr(sys_mod, "_find_firefoxpwa_config", lambda: None)

    sys_mod._start_watcher()
    task = sys_mod._watcher_task
    assert task is not None
    assert not task.done()

    await asyncio.sleep(0.05)
    sys_mod._stop_watcher()

    assert sys_mod._watcher_task is None
    await asyncio.sleep(0)  # deixa o CancelledError ser processado pela task
    assert task.cancelled()


async def test_watcher_start_is_idempotent(api_env, monkeypatch):
    from adapter.routes import system as sys_mod

    monkeypatch.setattr(sys_mod, "_last_mtime", 0.0)
    monkeypatch.setattr(sys_mod, "_last_size", -1)
    monkeypatch.setattr(sys_mod, "_find_firefoxpwa_config", lambda: None)

    sys_mod._start_watcher()
    first_task = sys_mod._watcher_task
    sys_mod._start_watcher()

    assert sys_mod._watcher_task is first_task

    sys_mod._stop_watcher()


async def test_watcher_imports_new_sites_on_change(api_env, monkeypatch, tmp_path):
    from adapter.routes import system as sys_mod

    init_db()
    cfg_path = tmp_path / "firefoxpwa.json"
    _write_fw_config(cfg_path, {})

    monkeypatch.setattr(sys_mod, "_last_mtime", 0.0)
    monkeypatch.setattr(sys_mod, "_last_size", -1)
    monkeypatch.setattr(sys_mod, "_WATCH_INTERVAL", 0.02)
    monkeypatch.setattr(sys_mod, "_find_firefoxpwa_config", lambda: cfg_path)

    sys_mod._start_watcher()
    try:
        _write_fw_config(cfg_path, {"w1": _sample_site("W1", "https://w1.example")})

        for _ in range(100):
            await asyncio.sleep(0.02)
            with get_connection() as conn:
                n = conn.execute("SELECT COUNT(*) n FROM sites").fetchone()["n"]
            if n == 1:
                return
        raise AssertionError("watcher não importou o site dentro do tempo limite")
    finally:
        sys_mod._stop_watcher()