"""Guardas do caminho de restore (Bug #1 da revisão: packing parseável)."""
import pytest
from db_helpers import add_persona, init_db, make_profile

from pwm.session import (
    _pack_profile,
    _unpack_profile,
    restore_profile,
    restore_profiles,
    secure_lock,
)


def test_pack_unpack_roundtrip_with_binary(app_env, tmp_path):
    """Conteúdo com bytes NUL (caches/SQLite) sobrevive ao roundtrip."""
    src = tmp_path / "src"
    src.mkdir()
    (src / "user.js").write_text('pref("x", 1);\n')
    binary = src / "cache2" / "data.bin"
    binary.parent.mkdir()
    binary.write_bytes(b"\x00\x01\x02\x00\xffA\x00B")

    blob = _pack_profile(src)
    dest = tmp_path / "dest"
    _unpack_profile(blob, dest)

    assert (dest / "user.js").read_text() == 'pref("x", 1);\n'
    assert (dest / "cache2" / "data.bin").read_bytes() == b"\x00\x01\x02\x00\xffA\x00B"


def test_restore_profile_roundtrip(app_env):
    init_db()
    add_persona("p1")
    pdir = make_profile(app_env / "profiles", "p1", content='pref("k", 1);\n')
    (pdir / "cache2").mkdir()
    (pdir / "cache2" / "junk").write_bytes(b"\x00bin\x00")

    secret = b"master-key"
    secure_lock(secret)
    assert (app_env / "profiles" / "p1.aes").exists()
    assert not pdir.exists()

    restored = restore_profile("p1", secret)

    assert restored.is_dir()
    assert (restored / "user.js").read_text() == 'pref("k", 1);\n'
    assert (restored / "cache2" / "junk").read_bytes() == b"\x00bin\x00"
    assert not (app_env / "profiles" / ".restore-p1").exists()


def test_restore_refuses_existing_destination(app_env):
    init_db()
    add_persona("p1")
    make_profile(app_env / "profiles", "p1")
    secure_lock(b"key")
    (app_env / "profiles" / "p1").mkdir()

    with pytest.raises(FileExistsError):
        restore_profile("p1", b"key")


def test_restore_missing_archive(app_env):
    init_db()
    with pytest.raises(FileNotFoundError):
        restore_profile("nao-existe", b"key")


def test_restore_profiles_batch_reports_failures(app_env):
    init_db()
    add_persona("ok")
    make_profile(app_env / "profiles", "ok")
    secure_lock(b"key")

    results = restore_profiles(["ok", "fantasma"], b"key")

    assert results["restored"] == ["ok"]
    assert results["failed"][0]["id"] == "fantasma"


def test_legacy_format_rejected_with_clear_error(app_env):
    with pytest.raises(ValueError, match="legado"):
        _unpack_profile(b"user.js\x00pref('x', 1);", app_env / "x")


def test_tar_detection_prefers_new_format(app_env, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.txt").write_text("ok")
    blob = _pack_profile(src)

    dest = tmp_path / "dest"
    _unpack_profile(blob, dest)

    assert (dest / "a.txt").read_text() == "ok"
