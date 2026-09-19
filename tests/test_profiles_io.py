"""Guardas da detecção de profile em uso (Bug #3: `.parentlock`)."""
from pwm import profiles_io


def _make_profile(pid="P1"):
    d = profiles_io.profile_path(pid)
    d.mkdir(parents=True)
    return d


def test_absent_profile_not_in_use(app_env):
    assert profiles_io.is_profile_in_use("nao-existe") is False


def test_parentlock_detected(app_env):
    d = _make_profile()
    (d / ".parentlock").write_text("")
    assert profiles_io.is_profile_in_use("P1", use_lsof=False) is True


def test_broken_lock_symlink_detected(app_env):
    d = _make_profile()
    (d / "lock").symlink_to(d / "nonexistent-target")
    assert profiles_io.is_profile_in_use("P1", use_lsof=False) is True


def test_legacy_dotlock_detected(app_env):
    d = _make_profile()
    (d / ".lock").write_text("")
    assert profiles_io.is_profile_in_use("P1", use_lsof=False) is True


def test_clean_profile_not_in_use(app_env):
    _make_profile()
    assert profiles_io.is_profile_in_use("P1", use_lsof=False) is False


def test_archive_and_profile_paths(app_env):
    assert profiles_io.profile_path("P1").name == "P1"
    assert profiles_io.archive_path("P1").name == "P1.aes"
