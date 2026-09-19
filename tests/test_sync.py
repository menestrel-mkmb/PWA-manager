from pathlib import Path

from db_helpers import add_persona, init_db, make_profile

from pwm.sync import AnomalyType, SyncReport, run_sync


def _types(report: SyncReport) -> set[str]:
    return {a["type"] for a in report.anomalies}


def _snapshot(paths: list[Path]) -> dict:
    return {
        str(p): (p.read_bytes(), p.stat().st_mtime_ns)
        for p in paths
        if p.exists()
    }


def test_consistent_state_reports_nothing(app_env):
    init_db()
    add_persona("p1")
    make_profile(app_env / "profiles", "p1")

    report = run_sync()

    assert report.anomalies == []
    assert report.requires_resolution is False
    assert report.fs_consistent and report.config_valid


def test_orphan_archive_detected(app_env):
    init_db()
    (app_env / "profiles" / "stray.aes").write_bytes(b"\x00" * 64)

    report = run_sync()

    assert AnomalyType.ORPHAN_ARCHIVE.value in _types(report)
    assert report.fs_consistent is False


def test_unmanaged_decrypted_detected(app_env):
    init_db()
    make_profile(app_env / "profiles", "stray-dir")

    report = run_sync()

    assert AnomalyType.UNMANAGED_DECRYPTED.value in _types(report)


def test_missing_profile_detected(app_env):
    init_db()
    add_persona("ghost")

    report = run_sync()

    assert AnomalyType.MISSING_PROFILE.value in _types(report)
    anomaly = next(a for a in report.anomalies if a["type"] == "missing_profile")
    assert any("ghost.aes" in p for p in anomaly["details"]["expected_paths"])


def test_config_drift_detected(app_env):
    init_db()
    live = app_env.parent / "live-config.json"
    live.write_text('{"old": true}\n')

    report = run_sync(live_config_path=live)

    assert AnomalyType.CONFIG_DRIFT.value in _types(report)
    assert report.config_valid is False


def test_invalid_live_json_detected_as_drift(app_env):
    init_db()
    live = app_env.parent / "live-config.json"
    live.write_text("{quebrado")

    report = run_sync(live_config_path=live)

    assert AnomalyType.CONFIG_DRIFT.value in _types(report)
    drift = next(a for a in report.anomalies if a["type"] == "config_drift")
    assert "JSON inválido" in drift["details"]["error"]


def test_absent_live_config_means_no_drift(app_env):
    init_db()
    report = run_sync(live_config_path=app_env.parent / "inexistente.json")
    assert AnomalyType.CONFIG_DRIFT.value not in _types(report)


def test_sync_is_strictly_read_only(app_env):
    """Contrato central do módulo: diagnosticar NUNCA é modificar."""
    init_db()
    profiles_dir = app_env / "profiles"
    add_persona("p1")
    make_profile(profiles_dir, "p1")
    make_profile(profiles_dir, "unmanaged")
    (profiles_dir / "orphan.aes").write_bytes(b"\x00" * 32)
    live = app_env.parent / "live-config.json"
    live.write_text('{"drift": 1}\n')

    watched = [
        profiles_dir / "p1" / "user.js",
        profiles_dir / "unmanaged" / "user.js",
        profiles_dir / "orphan.aes",
        live,
    ]
    before = _snapshot(watched)
    report = run_sync(live_config_path=live)
    after = _snapshot(watched)

    assert report.requires_resolution is True
    assert before == after


def test_desktop_visibility_drift_detected(app_env):
    """`.desktop` recriado por `firefoxpwa site update` vira anomalia."""
    from db_helpers import add_site

    from pwm.desktop import APPS_DIR, toggle_visibility

    init_db()
    add_site("app.one")
    (APPS_DIR / "app.one.desktop").write_text("[Desktop Entry]\n")
    toggle_visibility("app.one", hide=True)
    (APPS_DIR / "app.one.desktop").write_text("[Desktop Entry]\n")  # recriado

    report = run_sync()

    assert AnomalyType.DESKTOP_VISIBILITY_DRIFT.value in _types(report)


def test_stale_site_detected_via_firefoxpwa_config(app_env, monkeypatch):
    """Site no DB mas ausente do config.json do firefoxpwa -> stale_site.

    Reconcilição on-demand (fora do modo instalação) via pwm.firefoxpwa.
    """
    import json

    from db_helpers import add_site

    init_db()
    add_site("installed")
    add_site("removido")

    cfg = app_env.parent / "fw.json"
    cfg.write_text(json.dumps({"sites": {"installed": {}}}))
    monkeypatch.setenv("PWM_FIREFOX_CONFIG", str(cfg))

    report = run_sync()

    assert AnomalyType.STALE_SITE.value in _types(report)
    stale = next(a for a in report.anomalies if a["type"] == "stale_site")
    assert stale["entity_id"] == "removido"
