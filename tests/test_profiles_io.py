"""Guardas da detecção de profile em uso (Fase 8, decisão F8-D1).

Existência de `.parentlock`/`lock`/`.lock` NÃO indica uso — o firefoxpwa
deixa esses marcadores obsoletos em todo profile já aberto. Fontes reais:
processo com `--profile <dir>` e/ou flock exclusivo segurando `.parentlock`.
"""
import fcntl
import os
from pathlib import Path

from pwm import profiles_io


def _make_profile(pid="P1"):
    d = profiles_io.profile_path(pid)
    d.mkdir(parents=True)
    return d


def _hold_flock(path: Path):
    fd = os.open(path, os.O_RDWR)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return fd


def _release_flock(fd):
    fcntl.flock(fd, fcntl.LOCK_UN)
    os.close(fd)


def test_absent_profile_not_in_use(app_env):
    assert profiles_io.is_profile_in_use("nao-existe", use_lsof=False) is False


def test_stale_parentlock_not_in_use(app_env):
    """`.parentlock` vazio (resquício do firefoxpwa) NÃO indica uso."""
    d = _make_profile()
    (d / ".parentlock").write_text("")
    assert profiles_io.is_profile_in_use("P1", use_lsof=False) is False


def test_broken_lock_symlink_not_in_use(app_env):
    """Symlink `lock -> 127.0.1.1:+<porto>` quebrado NÃO indica uso."""
    d = _make_profile()
    (d / "lock").symlink_to(d / "127.0.1.1:+18758")
    assert profiles_io.is_profile_in_use("P1", use_lsof=False) is False


def test_legacy_dotlock_not_in_use(app_env):
    d = _make_profile()
    (d / ".lock").write_text("")
    assert profiles_io.is_profile_in_use("P1", use_lsof=False) is False


def test_clean_profile_not_in_use(app_env):
    _make_profile()
    assert profiles_io.is_profile_in_use("P1", use_lsof=False) is False


def test_flock_held_detected(app_env):
    """flock exclusivo segurado (Firefox aberto) = em uso."""
    d = _make_profile()
    (d / ".parentlock").write_text("")
    fd = _hold_flock(d / ".parentlock")
    try:
        assert profiles_io.is_profile_in_use("P1", use_lsof=False) is True
    finally:
        _release_flock(fd)


def test_flock_after_release_not_in_use(app_env):
    d = _make_profile()
    (d / ".parentlock").write_text("")
    fd = _hold_flock(d / ".parentlock")
    _release_flock(fd)
    assert profiles_io.is_profile_in_use("P1", use_lsof=False) is False


def test_running_process_detected(app_env, monkeypatch):
    """Processo ativo com `--profile <dir>` (fonte primária) = em uso."""
    d = _make_profile()
    (d / ".parentlock").write_text("")
    monkeypatch.setattr(
        profiles_io, "running_profile_dirs",
        lambda: frozenset({d.resolve()}),
    )
    assert profiles_io.is_profile_in_use("P1", use_lsof=False) is True


def test_scanner_parses_profile_args():
    assert profiles_io._read_args(b"--profile\0/some/dir\0--pwa\0sites") == [
        "--profile", "/some/dir", "--pwa", "sites",
    ]


def test_clear_scanner_cache_rescans(app_env, monkeypatch):
    monkeypatch.setattr(
        profiles_io, "_scan_running_profile_dirs",
        lambda: frozenset({Path("/mock-profile")}),
    )
    profiles_io._scan_cache["ts"] = 0.0
    assert profiles_io.running_profile_dirs() == frozenset({Path("/mock-profile")})


def test_archive_and_profile_paths(app_env):
    assert profiles_io.profile_path("P1").name == "P1"
    assert profiles_io.archive_path("P1").name == "P1.lock.aes"


# ------------------------------------------------------------------ Fase 9: F4


def test_profile_processes_uses_scan(app_env, monkeypatch):
    d = _make_profile()
    monkeypatch.setattr(
        profiles_io, "_scan_running_profiles", lambda: {d.resolve(): [11, 22]}
    )
    assert profiles_io.profile_processes("P1") == [11, 22]


def test_profile_processes_absent_profile(app_env):
    assert profiles_io.profile_processes("nao-existe") == []


def test_terminate_no_process_is_closed(app_env):
    assert profiles_io.terminate_profile("nao-existe") == {
        "pids": [], "closed": True, "forced": False,
    }


def test_terminate_sigterm_then_sigkill(app_env, monkeypatch):
    import signal

    calls = []
    monkeypatch.setattr(profiles_io, "profile_processes", lambda pid: [4242])
    monkeypatch.setattr(
        profiles_io.os, "kill", lambda pid, sig: calls.append((pid, sig))
    )

    result = profiles_io.terminate_profile("P1", force=True, timeout=0.05)

    assert (4242, signal.SIGTERM) in calls
    assert (4242, signal.SIGKILL) in calls
    assert result["forced"] is True


def test_terminate_closed_after_sigterm(app_env, monkeypatch):
    state = {"n": 0}

    def fake_procs(pid):
        state["n"] += 1
        return [4242] if state["n"] == 1 else []

    monkeypatch.setattr(profiles_io, "profile_processes", fake_procs)
    monkeypatch.setattr(profiles_io.os, "kill", lambda pid, sig: None)

    result = profiles_io.terminate_profile("P1", force=False, timeout=0.5)

    assert result["closed"] is True
    assert result["forced"] is False