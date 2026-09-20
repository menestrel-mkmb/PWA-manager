"""Guardas de pendências (decisão D4): app em uso adia cripto E ocultação,
avisa de forma persistente e é retomável via retry."""
from db_helpers import add_persona, add_site, assign, init_db

from pwm import profiles_io
from pwm.db import get_connection
from pwm.effective import (
    apply_state,
    clear_pending,
    get_pending,
    retry_pending,
)
from pwm.vault import derive_vault_key


def _setup(app_env, pid="P1", enabled=False, app_id="app.one"):
    init_db()
    add_persona("p", enabled=enabled)
    add_site(app_id)
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id = ? WHERE app_id = ?", (pid, app_id))
    assign("p", app_id)
    d = profiles_io.profile_path(pid)
    d.mkdir(parents=True)
    (d / "user.js").write_text('pref("x", 1);\n')
    return d


def test_apply_state_locks_inactive_profile(app_env):
    _setup(app_env, enabled=False)
    key = derive_vault_key(b"pw")

    report = apply_state(vault_key=key)

    assert "P1" in report.locked
    assert profiles_io.archive_path("P1").exists()
    assert not profiles_io.profile_path("P1").exists()
    assert get_pending() == []


def test_apply_state_unlocks_reactivated_profile(app_env):
    d = _setup(app_env, enabled=True)
    key = derive_vault_key(b"pw")
    # Simula profile previamente criptografado
    from pwm.session import lock_profile
    lock_profile("P1", key, force=True)
    assert not d.exists()

    report = apply_state(vault_key=key)

    assert "P1" in report.unlocked
    assert profiles_io.profile_path("P1").is_dir()


def test_in_use_profile_becomes_pending_and_keeps_desktop(app_env):
    d = _setup(app_env, enabled=False)
    (d / ".parentlock").write_text("")  # app aberto
    from pwm.desktop import APPS_DIR
    (APPS_DIR / "app.one.desktop").write_text("[Desktop Entry]\n")
    key = derive_vault_key(b"pw")

    report = apply_state(vault_key=key)

    assert report.locked == []
    assert [p["id"] for p in report.pending] == ["P1"]
    assert d.exists()  # não criptografou
    # Decisão D4: ocultação também adiada
    assert report.hidden == []
    assert (APPS_DIR / "app.one.desktop").exists()
    pending = get_pending()
    assert pending[0]["id"] == "P1"
    assert pending[0]["reason"] == "in_use"


def test_retry_after_app_closed_locks_and_hides(app_env):
    d = _setup(app_env, enabled=False)
    (d / ".parentlock").write_text("")
    from pwm.desktop import APPS_DIR
    (APPS_DIR / "app.one.desktop").write_text("[Desktop Entry]\n")
    key = derive_vault_key(b"pw")

    apply_state(vault_key=key)  # vira pending
    assert get_pending()

    (d / ".parentlock").unlink()  # usuário fechou o app

    report = retry_pending(key)

    assert "P1" in report.locked
    assert "app.one" in report.hidden
    assert get_pending() == []
    assert (APPS_DIR / "app.one.deskcrypt").exists()
    assert not (APPS_DIR / "app.one.desktop").exists()


def test_pending_persists_across_calls(app_env):
    d = _setup(app_env, enabled=False)
    (d / ".parentlock").write_text("")
    key = derive_vault_key(b"pw")

    apply_state(vault_key=key)
    first = get_pending()
    second = get_pending()

    assert first == second
    assert len(first) == 1


def test_force_locks_even_in_use(app_env):
    d = _setup(app_env, enabled=False)
    (d / ".parentlock").write_text("")
    key = derive_vault_key(b"pw")

    report = apply_state(vault_key=key, force=True)

    assert "P1" in report.locked
    assert not d.exists()
    assert get_pending() == []


def test_clear_pending(app_env):
    d = _setup(app_env, enabled=False)
    (d / ".parentlock").write_text("")
    apply_state(vault_key=derive_vault_key(b"pw"))
    assert get_pending()

    clear_pending()

    assert get_pending() == []


def test_install_mode_does_not_lock(app_env):
    _setup(app_env, enabled=False)
    from pwm.db import set_runtime_state
    set_runtime_state("install_mode", {"enabled": True})
    try:
        report = apply_state(vault_key=derive_vault_key(b"pw"))
        assert report.locked == []
        assert profiles_io.profile_path("P1").is_dir()
    finally:
        set_runtime_state("install_mode", {"enabled": False})


# ------------------------------------------------------------------ Fase 7: lock_all


def test_lock_all_encrypts_real_profiles_and_hides_menu(app_env):
    """Encerrar sessão: todos os profiles reais viram .aes e o menu é oculto."""
    from pwm.desktop import APPS_DIR
    from pwm.effective import lock_all

    _setup(app_env, enabled=True, app_id="01ABC")
    (APPS_DIR / "FFPWA-01ABC.desktop").write_text("[Desktop Entry]\n")

    results = lock_all(derive_vault_key(b"pw"))

    assert "P1" in results["encrypted"]
    assert profiles_io.archive_path("P1").exists()
    assert not profiles_io.profile_path("P1").exists()
    assert (APPS_DIR / "FFPWA-01ABC.deskcrypt").exists()
    assert not (APPS_DIR / "FFPWA-01ABC.desktop").exists()


def test_lock_all_marks_in_use_as_skipped_and_pending(app_env):
    from pwm.effective import get_pending, lock_all

    d = _setup(app_env, enabled=True, app_id="01ABC")
    (d / ".parentlock").write_text("")

    results = lock_all(derive_vault_key(b"pw"))

    assert results["encrypted"] == []
    assert results["skipped"][0]["reason"] == "in_use"
    assert get_pending()[0]["id"] == "P1"


def test_lock_all_force_locks_in_use(app_env):
    from pwm.effective import lock_all

    d = _setup(app_env, enabled=True, app_id="01ABC")
    (d / ".parentlock").write_text("")

    results = lock_all(derive_vault_key(b"pw"), force=True)

    assert "P1" in results["encrypted"]
    assert not d.exists()
