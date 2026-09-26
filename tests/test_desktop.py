import sqlite3

import pytest
from db_helpers import add_site, init_db

from pwm import desktop
from pwm.db import get_connection
from pwm.desktop import DesktopEnv, detect_de, toggle_visibility


@pytest.fixture
def desktop_ready(app_env):
    init_db()
    add_site("app.one")
    (desktop.APPS_DIR / "app.one.desktop").write_text("[Desktop Entry]\n")
    return desktop.APPS_DIR


def test_toggle_hide_renames_and_registers(desktop_ready):
    result = toggle_visibility("app.one", hide=True)

    assert result.name == "app.one.deskcrypt"
    assert result.exists()
    assert not (desktop_ready / "app.one.desktop").exists()

    with get_connection() as conn:
        row = conn.execute(
            "SELECT original_name, is_hidden FROM desktop_files WHERE app_id = ?",
            ("app.one",),
        ).fetchone()
    assert row["original_name"] == "app.one.desktop"
    assert row["is_hidden"] == 1


def test_toggle_show_roundtrip(desktop_ready):
    toggle_visibility("app.one", hide=True)
    result = toggle_visibility("app.one", hide=False)

    assert result.suffix == ".desktop"
    assert (desktop_ready / "app.one.desktop").exists()


def test_second_call_is_noop(desktop_ready):
    """Critério de aceite: segunda chamada é no-op, DB não duplica."""
    first = toggle_visibility("app.one", hide=True)
    mtime_ns = first.stat().st_mtime_ns

    second = toggle_visibility("app.one", hide=True)

    assert second == first
    assert second.stat().st_mtime_ns == mtime_ns  # rename não ocorreu

    with get_connection() as conn:
        count = conn.execute(
            "SELECT COUNT(*) AS n FROM desktop_files WHERE app_id = ?", ("app.one",)
        ).fetchone()["n"]
    assert count == 1


def test_unknown_app_raises_file_not_found(desktop_ready):
    with pytest.raises(FileNotFoundError):
        toggle_visibility("nope.app", hide=True)


def test_fk_blocks_toggle_for_unregistered_site(app_env):
    """Contrato FK: só se alterna app conhecido pelo DB."""
    init_db()  # sem add_site!
    (desktop.APPS_DIR / "stray.desktop").write_text("[Desktop Entry]\n")

    with pytest.raises(sqlite3.IntegrityError):
        toggle_visibility("stray", hide=True)


def test_detect_de_mapping(app_env, monkeypatch):
    cases = {
        "KDE": DesktopEnv.KDE,
        "GNOME": DesktopEnv.GNOME,
        "X-Cinnamon": DesktopEnv.CINNAMON,
        "UnknownDE": DesktopEnv.UNKNOWN,
        "": DesktopEnv.UNKNOWN,
    }
    for env_value, expected in cases.items():
        monkeypatch.setenv("XDG_CURRENT_DESKTOP", env_value)
        detect_de.cache_clear()
        assert detect_de() == expected, env_value


def test_kde_reload_invoked_best_effort(desktop_ready, monkeypatch):
    calls = []
    monkeypatch.setattr(desktop, "run", lambda *a, **k: calls.append(a))
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
    desktop.detect_de.cache_clear()

    toggle_visibility("app.one", hide=True)

    assert len(calls) == 1
    assert calls[0][0][0] == "update-desktop-database"


def test_reload_uses_update_desktop_database_on_all_des(desktop_ready, monkeypatch):
    """Bug C2: GNOME/Cinnamon também usam update-desktop-database (menu),
    não gtk-update-icon-cache (que só cuida de ícones)."""
    for de_name in ("GNOME", "X-Cinnamon", "UnknownDE"):
        calls: list = []

        def _record(*a, _calls=calls, **k):
            _calls.append(a)

        monkeypatch.setattr(desktop, "run", _record)
        monkeypatch.setenv("XDG_CURRENT_DESKTOP", de_name)
        desktop.detect_de.cache_clear()
        # volta ao estado visível para forçar rename a cada iteração
        toggle_visibility("app.one", hide=False)

        toggle_visibility("app.one", hide=True)

        assert calls, de_name
        assert calls[0][0][0] == "update-desktop-database", de_name


def test_detect_visibility_drift_when_desktop_recreated(desktop_ready):
    """firefoxpwa site update recria .desktop de app oculto -> drift."""
    from pwm.desktop import detect_visibility_drift

    toggle_visibility("app.one", hide=True)
    assert detect_visibility_drift() == []

    # simula recriação externa pelo firefoxpwa
    (desktop_ready / "app.one.desktop").write_text("[Desktop Entry]\n")

    assert detect_visibility_drift() == ["app.one"]


def test_reapply_visibility_restores_hidden_state(desktop_ready):
    from pwm.desktop import detect_visibility_drift, reapply_visibility

    toggle_visibility("app.one", hide=True)
    (desktop_ready / "app.one.desktop").write_text("[Desktop Entry]\n")

    reapply_visibility("app.one")

    assert detect_visibility_drift() == []
    assert not (desktop_ready / "app.one.desktop").exists()
    assert (desktop_ready / "app.one.deskcrypt").exists()


def test_reapply_unknown_app_raises(desktop_ready):
    from pwm.desktop import reapply_visibility

    with pytest.raises(FileNotFoundError):
        reapply_visibility("nao.registrado")


# ------------------------------------------------------------------ Fase 7: FFPWA-


def test_find_desktop_prefers_ffpwa_prefix(app_env):
    from db_helpers import add_site

    from pwm.desktop import find_desktop

    init_db()
    add_site("01ABC")
    (desktop.APPS_DIR / "FFPWA-01ABC.desktop").write_text("[Desktop Entry]\n")

    found = find_desktop("01ABC")

    assert found is not None
    assert found.name == "FFPWA-01ABC.desktop"


def test_toggle_uses_ffpwa_prefix(app_env):
    from db_helpers import add_site

    init_db()
    add_site("01ABC")
    (desktop.APPS_DIR / "FFPWA-01ABC.desktop").write_text("[Desktop Entry]\n")

    result = toggle_visibility("01ABC", hide=True)

    assert result.name == "FFPWA-01ABC.deskcrypt"
    assert not (desktop.APPS_DIR / "FFPWA-01ABC.desktop").exists()
    with get_connection() as conn:
        row = conn.execute(
            "SELECT original_name, is_hidden FROM desktop_files WHERE app_id = ?",
            ("01ABC",),
        ).fetchone()
    assert row["original_name"] == "FFPWA-01ABC.desktop"
    assert row["is_hidden"] == 1


def test_toggle_fallback_without_prefix(app_env):
    from db_helpers import add_site

    init_db()
    add_site("plain")
    (desktop.APPS_DIR / "plain.desktop").write_text("[Desktop Entry]\n")

    result = toggle_visibility("plain", hide=True)

    assert result.name == "plain.deskcrypt"


def test_drift_detected_with_ffpwa_prefix(app_env):
    from db_helpers import add_site

    from pwm.desktop import detect_visibility_drift

    init_db()
    add_site("01ABC")
    (desktop.APPS_DIR / "FFPWA-01ABC.desktop").write_text("[Desktop Entry]\n")
    toggle_visibility("01ABC", hide=True)
    assert detect_visibility_drift() == []

    # firefoxpwa recria a entrada visível
    (desktop.APPS_DIR / "FFPWA-01ABC.desktop").write_text("[Desktop Entry]\n")

    assert detect_visibility_drift() == ["01ABC"]


def test_reapply_with_ffpwa_prefix(app_env):
    from db_helpers import add_site

    from pwm.desktop import detect_visibility_drift, reapply_visibility

    init_db()
    add_site("01ABC")
    (desktop.APPS_DIR / "FFPWA-01ABC.desktop").write_text("[Desktop Entry]\n")
    toggle_visibility("01ABC", hide=True)
    (desktop.APPS_DIR / "FFPWA-01ABC.desktop").write_text("[Desktop Entry]\n")

    reapply_visibility("01ABC")

    assert detect_visibility_drift() == []
    assert (desktop.APPS_DIR / "FFPWA-01ABC.deskcrypt").exists()


def test_hidden_launcher_is_owner_only(desktop_ready):
    """Fase 11 (F11-E3): `~/.local/share/applications` é 0755 — o launcher
    oculto continua lá com `Name=<site>`, então só o dono pode lê-lo."""
    result = toggle_visibility("app.one", hide=True)

    assert result.suffix == ".deskcrypt"
    assert result.stat().st_mode & 0o777 == 0o600
