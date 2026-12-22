from pathlib import Path

from db_helpers import InUse, add_persona, init_db, make_profile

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
    assert "Invalid JSON" in drift["details"]["error"]


def test_absent_live_config_means_no_drift(app_env):
    init_db()
    report = run_sync(live_config_path=app_env.parent / "inexistente.json")
    assert AnomalyType.CONFIG_DRIFT.value not in _types(report)


def test_regenerate_config_clears_drift(app_env):
    """F8-D5: 'Regenerar do DB' dessincroniza o config vivo, sem drift no login."""
    from db_helpers import add_persona, add_site, assign

    from pwm.sync import regenerate_config

    init_db()
    add_persona("p", enabled=True)
    add_site("s")
    assign("p", "s")
    live = app_env.parent / "live-config.json"
    live.write_text('{"stale": true}\n')

    regenerate_config()

    report = run_sync(live_config_path=live)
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


def _site_with_profile(app_id: str, profile_id: str) -> None:
    from db_helpers import add_site

    from pwm.db import get_connection

    add_site(app_id)
    with get_connection() as conn:
        conn.execute(
            "UPDATE sites SET profile_id = ? WHERE app_id = ?", (profile_id, app_id)
        )


def test_real_pending_decrypt_detected(app_env):
    """Profile real com dir + .aes coexistindo (crash no unlock)."""
    from pwm import profiles_io

    init_db()
    _site_with_profile("app1", "P1")
    d = profiles_io.profile_path("P1")
    d.mkdir(parents=True)
    (d / "cookies.sqlite").write_bytes(b"planos")
    profiles_io.archive_path("P1").parent.mkdir(parents=True, exist_ok=True)
    profiles_io.archive_path("P1").write_bytes(b"PWM2\x01" + b"\x00" * 48)

    report = run_sync()

    assert AnomalyType.REAL_PENDING_DECRYPT.value in _types(report)


def test_real_missing_profile_detected(app_env):
    init_db()
    _site_with_profile("app1", "P1")

    report = run_sync()

    assert AnomalyType.REAL_MISSING_PROFILE.value in _types(report)


def test_resolve_real_pending_complete_keeps_archive(app_env):
    from pwm import config, profiles_io
    from pwm.sync import resolve_real_pending_complete

    init_db()
    _site_with_profile("app1", "P1")
    d = profiles_io.profile_path("P1")
    d.mkdir(parents=True)
    (d / "user.js").write_text("x")
    (d / "cookies.sqlite").write_bytes(b"plain")
    aes = profiles_io.archive_path("P1")
    aes.parent.mkdir(parents=True, exist_ok=True)
    aes.write_bytes(b"PWM2\x01" + b"\x00" * 48)

    resolve_real_pending_complete("P1")

    assert d.exists()
    assert aes.exists()
    assert not (d / "cookies.sqlite").exists()
    backups = list((config.BACKUP_DIR / "lock-conflicts").iterdir())
    assert backups and (backups[0] / "cookies.sqlite").read_bytes() == b"plain"


def test_resolve_real_pending_discard_keeps_archive(app_env):
    from pwm import profiles_io
    from pwm.sync import resolve_real_pending_discard

    init_db()
    _site_with_profile("app1", "P1")
    d = profiles_io.profile_path("P1")
    d.mkdir(parents=True)
    (d / "cookies.sqlite").write_bytes(b"plain")
    aes = profiles_io.archive_path("P1")
    aes.parent.mkdir(parents=True, exist_ok=True)
    aes.write_bytes(b"PWM2\x01" + b"\x00" * 48)

    resolve_real_pending_discard("P1")

    assert d.exists()
    assert not (d / "cookies.sqlite").exists()
    assert aes.exists()


def test_real_pending_discard_refuses_when_in_use(app_env):
    """F9-D4: nunca descarta o dir de um profile em uso."""
    import pytest

    from pwm import profiles_io
    from pwm.sync import resolve_real_pending_discard

    init_db()
    _site_with_profile("app1", "P1")
    d = profiles_io.profile_path("P1")
    d.mkdir(parents=True)
    (d / "cookies.sqlite").write_bytes(b"plain")
    aes = profiles_io.archive_path("P1")
    aes.parent.mkdir(parents=True, exist_ok=True)
    aes.write_bytes(b"PWM2\x01" + b"\x00" * 48)

    with InUse(d), pytest.raises(PermissionError):
        resolve_real_pending_discard("P1")

    assert d.exists()
    assert (d / "cookies.sqlite").exists()
    assert aes.exists()


def test_empty_orphan_dir_is_ignored(app_env):
    init_db()
    (app_env / "profiles" / "ghost").mkdir()
    report = run_sync()
    assert "unmanaged_decrypted" not in _types(report)
    assert report.requires_resolution is False


def test_empty_managed_dir_still_counts_as_present(app_env):
    init_db()
    add_persona("p")
    (app_env / "profiles" / "p").mkdir()
    report = run_sync()
    assert "missing_profile" not in _types(report)
    assert "unmanaged_decrypted" not in _types(report)
