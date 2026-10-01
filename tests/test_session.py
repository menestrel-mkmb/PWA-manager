from typing import Any

import pytest

from pwm.crypto import decrypt_profile
from pwm.db import get_runtime_state, initialize_db
from pwm.session import secure_lock


@pytest.fixture
def lock_env(app_env, monkeypatch):
    initialize_db()
    base = app_env / "profiles"
    for pid in ("pa", "pb", "pc"):
        pdir = base / pid
        pdir.mkdir(parents=True)
        (pdir / "user.js").write_text(f'pref("{pid}", 1);\n')
        cache = pdir / "cache2"
        cache.mkdir()
        (cache / "junk").write_text("c")
    (base / "pb" / ".lock").write_text("")
    return base


def _state() -> dict[str, Any]:
    return get_runtime_state("session_status")  # type: ignore[return-value]


def test_lock_encrypts_skips_and_cleans(lock_env):
    results = secure_lock(b"master-pw")

    assert set(results["encrypted"]) == {"pa", "pc"}
    assert [s["id"] for s in results["skipped"]] == ["pb"]
    assert results["failed"] == []

    for pid in ("pa", "pc"):
        assert (lock_env / f"{pid}.aes").exists()
        assert not (lock_env / pid).exists()
    assert (lock_env / "pb").is_dir()  # skipped permanece intacto


def test_encrypted_blob_roundtrips_with_content(lock_env):
    secure_lock(b"master-pw")

    blob = decrypt_profile(lock_env / "pa.aes", b"master-pw")
    assert b"user.js\x00" in blob
    assert b'pref("pa", 1);' in blob
    assert b"cache2/junk\x00" not in blob  # caches excluídos do pack (fix OOM)
    assert b"wrong-password" not in blob


def test_force_overrides_lock_file(lock_env):
    results = secure_lock(b"pw", force=True)

    assert set(results["encrypted"]) == {"pa", "pb", "pc"}
    assert results["skipped"] == []
    assert not (lock_env / "pb").exists()


def test_progress_callback_sequence(lock_env):
    calls: list[tuple[int, int, str]] = []
    secure_lock(b"pw", progress_cb=lambda i, t, m: calls.append((i, t, m)))

    assert len(calls) == 3  # chamado para todo perfil, incluso skipped
    assert [i for i, _, _ in calls] == [0, 1, 2]
    assert all(t == 3 for _, t, _ in calls)
    assert all(m for _, _, m in calls)


def test_failure_isolated_and_reported(lock_env, monkeypatch):
    from pathlib import Path

    from pwm import session

    real_encrypt = session.encrypt_profile_from_file

    def flaky(src: Path, pwd: bytes, dest: Path) -> None:
        if "pa" in str(dest):
            raise OSError("boom simulado")
        real_encrypt(src, pwd, dest)

    monkeypatch.setattr(session, "encrypt_profile_from_file", flaky)

    results = secure_lock(b"pw")

    assert [f["id"] for f in results["failed"]] == ["pa"]
    assert set(results["encrypted"]) == {"pc"}          # demais prosseguem
    assert (lock_env / "pa").is_dir()                    # origem preservada
    assert not (lock_env / "pa.aes").exists()


def test_runtime_state_after_partial_lock(lock_env):
    """Perfil skipped permanece descriptografado: lock NÃO está completo."""
    secure_lock(b"pw")
    state = _state()
    assert state["locked"] is False
    assert state["encrypted_count"] == 2
    assert state["failed_count"] == 0
    assert state["skipped_count"] == 1


def test_runtime_state_full_lock_with_force(lock_env):
    secure_lock(b"pw", force=True)
    state = _state()
    assert state["locked"] is True
    assert state["encrypted_count"] == 3
    assert state["failed_count"] == 0
    assert state["skipped_count"] == 0


def test_vacuous_lock_with_no_profiles(app_env):
    initialize_db()
    results = secure_lock(b"pw")
    assert results == {"encrypted": [], "failed": [], "skipped": []}
    assert _state()["locked"] is True
