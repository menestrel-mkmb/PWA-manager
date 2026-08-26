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
