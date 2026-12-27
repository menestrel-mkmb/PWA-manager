"""Sync automático do runtime (sem install mode) e watcher sempre ativo."""
import asyncio
import json

from db_helpers import add_persona, add_site, assign, init_db

from pwm.db import get_connection
from pwm.merge import generate_config


def test_merge_excludes_disabled_personas(app_env):
    init_db()
    add_persona("off", "Off", enabled=False)
    add_persona("on", "On", enabled=True)

    cfg = generate_config()

    assert set(cfg["personas"]) == {"on"}


def test_merge_ignores_synthetic_reserved_rows(app_env):
    init_db()
    add_persona("on", "On", enabled=True)
    add_persona("all", "All", enabled=True)
    add_persona("temp-new", "Novos sites", enabled=True)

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


def test_import_sites_unassigned_and_active(app_env, monkeypatch, tmp_path):
    from adapter.routes import system as sys_mod
    from pwm.effective import compute_effective_state

    init_db()
    cfg_path = tmp_path / "firefoxpwa.json"
    _write_fw_config(cfg_path, {"site-a": _sample_site()})
    monkeypatch.setattr(sys_mod, "_find_firefoxpwa_config", lambda: cfg_path)

    result = sys_mod._import_sites_from_config()

    assert result["imported"] == 1
    assert result["total_in_config"] == 1
    with get_connection() as conn:
        row = conn.execute(
            "SELECT name, url, profile_id FROM sites WHERE app_id = 'site-a'"
        ).fetchone()
        assert row["name"] == "Alpha"
        assert row["profile_id"] == "profile-alpha"
        links = conn.execute(
            "SELECT COUNT(*) n FROM persona_sites WHERE app_id = 'site-a'"
        ).fetchone()["n"]
        assert links == 0
        ids = {r["id"] for r in conn.execute("SELECT id FROM personas").fetchall()}
        assert "all" not in ids and "temp-new" not in ids

    state = compute_effective_state()
    assert "site-a" in state.active_sites
    assert "site-a" not in state.inactive_profiles


def test_import_sites_is_idempotent_and_counts_changes(app_env, monkeypatch, tmp_path):
    from adapter.routes import system as sys_mod

    init_db()
    cfg_path = tmp_path / "firefoxpwa.json"
    _write_fw_config(cfg_path, {"site-a": _sample_site()})
    monkeypatch.setattr(sys_mod, "_find_firefoxpwa_config", lambda: cfg_path)

    first = sys_mod._import_sites_from_config()
    second = sys_mod._import_sites_from_config()
    _write_fw_config(cfg_path, {"site-a": _sample_site(name="Alpha Novo")})
    third = sys_mod._import_sites_from_config()

    assert first["imported"] == 1
    assert second["imported"] == 0
    assert second["updated"] == 0
    assert third["updated"] == 1
    with get_connection() as conn:
        n = conn.execute("SELECT COUNT(*) n FROM sites").fetchone()["n"]
        name = conn.execute(
            "SELECT name FROM sites WHERE app_id = 'site-a'"
        ).fetchone()["name"]
    assert n == 1 and name == "Alpha Novo"


def test_import_sites_reports_missing_config(app_env, monkeypatch, tmp_path):
    from adapter.routes import system as sys_mod

    init_db()
    missing = tmp_path / "nao-existe.json"
    monkeypatch.setattr(sys_mod, "_find_firefoxpwa_config", lambda: missing)

    result = sys_mod._import_sites_from_config()

    assert result["imported"] == 0
    assert "error" in result


def test_runtime_removal_prunes_db_and_records_event(app_env, monkeypatch, tmp_path):
    from adapter.routes import system as sys_mod
    from pwm.runtime_sync import load_events

    init_db()
    add_site("removido", name="Removido", url="https://removido.example")
    add_persona("p", "Pessoal")
    assign("p", "removido")
    cfg_path = tmp_path / "firefoxpwa.json"
    _write_fw_config(cfg_path, {})
    monkeypatch.setattr(sys_mod, "_find_firefoxpwa_config", lambda: cfg_path)

    result = sys_mod._import_sites_from_config()

    assert result["removed"] == 1
    with get_connection() as conn:
        assert conn.execute(
            "SELECT 1 FROM sites WHERE app_id = 'removido'"
        ).fetchone() is None
        assert conn.execute(
            "SELECT 1 FROM persona_sites WHERE app_id = 'removido'"
        ).fetchone() is None
    events = [e for e in load_events() if e.get("kind") == "removed"]
    assert len(events) == 1
    assert events[0]["app_id"] == "removido"
    assert events[0]["persona_ids"] == ["p"]
    assert events[0]["url"] == "https://removido.example"
    assert events[0]["resolved"] is False


def test_runtime_removal_keeps_site_with_launcher(app_env, monkeypatch, tmp_path):
    """Entrada ausente do config.json mas com launcher (suspensão/recuperável)."""
    from adapter.routes import system as sys_mod
    from pwm.desktop import APPS_DIR

    init_db()
    add_site("preso", name="Preso")
    (APPS_DIR / "FFPWA-preso.desktop").write_text("[Desktop Entry]\n")
    cfg_path = tmp_path / "firefoxpwa.json"
    _write_fw_config(cfg_path, {})
    monkeypatch.setattr(sys_mod, "_find_firefoxpwa_config", lambda: cfg_path)

    result = sys_mod._import_sites_from_config()

    assert result["removed"] == 0
    with get_connection() as conn:
        assert conn.execute(
            "SELECT 1 FROM sites WHERE app_id = 'preso'"
        ).fetchone() is not None


# ------------------------------------------------------------------ watcher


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


async def test_watcher_pauses_during_maintenance_and_resumes(
    api_env, monkeypatch, tmp_path
):
    from adapter.routes import system as sys_mod
    from pwm import maintenance

    init_db()
    cfg_path = tmp_path / "firefoxpwa.json"
    _write_fw_config(cfg_path, {})
    monkeypatch.setattr(sys_mod, "_last_mtime", 0.0)
    monkeypatch.setattr(sys_mod, "_last_size", -1)
    monkeypatch.setattr(sys_mod, "_WATCH_INTERVAL", 0.02)
    monkeypatch.setattr(sys_mod, "_find_firefoxpwa_config", lambda: cfg_path)
    maintenance.write_marker("failed", operation_id="op-watch")
    sys_mod._start_watcher()
    try:
        _write_fw_config(cfg_path, {"w1": _sample_site("W1", "https://w1.example")})
        await asyncio.sleep(0.15)
        with get_connection() as conn:
            n = conn.execute("SELECT COUNT(*) n FROM sites").fetchone()["n"]
        assert n == 0
        maintenance.clear_marker()
        for _ in range(150):
            await asyncio.sleep(0.02)
            with get_connection() as conn:
                n = conn.execute("SELECT COUNT(*) n FROM sites").fetchone()["n"]
            if n == 1:
                return
        raise AssertionError("watcher não retomou após limpar o marker")
    finally:
        sys_mod._stop_watcher()
        maintenance.clear_marker()


async def test_watcher_retries_after_import_failure(
    api_env, monkeypatch, tmp_path
):
    from adapter.routes import system as sys_mod

    init_db()
    cfg_path = tmp_path / "firefoxpwa.json"
    _write_fw_config(cfg_path, {})
    calls: list[int] = []

    def flaky_import():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("transient failure")
        return {"changed": False, "imported": 0, "removed": 0}

    monkeypatch.setattr(sys_mod, "_last_mtime", 0.0)
    monkeypatch.setattr(sys_mod, "_last_size", -1)
    monkeypatch.setattr(sys_mod, "_WATCH_INTERVAL", 0.02)
    monkeypatch.setattr(sys_mod, "_find_firefoxpwa_config", lambda: cfg_path)
    monkeypatch.setattr(sys_mod, "_import_sites_from_config", flaky_import)

    sys_mod._start_watcher()
    try:
        for _ in range(100):
            await asyncio.sleep(0.02)
            if len(calls) >= 2:
                return
        raise AssertionError(f"watcher não tentou de novo: {calls}")
    finally:
        sys_mod._stop_watcher()


async def test_watcher_retries_live_config_sync_after_failure(
    api_env, monkeypatch, tmp_path
):
    from adapter.routes import system as sys_mod

    init_db()
    cfg_path = tmp_path / "firefoxpwa.json"
    _write_fw_config(cfg_path, {})
    imports: list[int] = []
    syncs: list[int] = []

    def fake_import():
        imports.append(1)
        return {
            "changed": len(imports) == 1,
            "imported": 0,
            "removed": 0,
        }

    def fake_sync():
        syncs.append(1)
        if len(syncs) == 1:
            raise RuntimeError("sync failed")

    monkeypatch.setattr(sys_mod, "_last_mtime", 0.0)
    monkeypatch.setattr(sys_mod, "_last_size", -1)
    monkeypatch.setattr(sys_mod, "_WATCH_INTERVAL", 0.02)
    monkeypatch.setattr(sys_mod, "_find_firefoxpwa_config", lambda: cfg_path)
    monkeypatch.setattr(sys_mod, "_import_sites_from_config", fake_import)
    monkeypatch.setattr(sys_mod, "_sync_live_config", fake_sync)

    sys_mod._start_watcher()
    try:
        for _ in range(100):
            await asyncio.sleep(0.02)
            if len(syncs) >= 2:
                break
        assert len(syncs) >= 2, syncs
        assert len(imports) >= 2, imports
    finally:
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

        for _ in range(150):
            await asyncio.sleep(0.02)
            with get_connection() as conn:
                n = conn.execute("SELECT COUNT(*) n FROM sites").fetchone()["n"]
            if n == 1:
                return
        raise AssertionError("watcher não importou o site dentro do tempo limite")
    finally:
        sys_mod._stop_watcher()
