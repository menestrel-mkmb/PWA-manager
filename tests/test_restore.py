"""Guardas do caminho de restore (Bug #1 da revisão: packing parseável)."""
import io
import shutil
import tarfile

import pytest
from db_helpers import add_persona, init_db, make_profile

from pwm.crypto import encrypt_profile
from pwm.session import (
    _pack_profile,
    _unpack_profile,
    restore_profile,
    restore_profiles,
    secure_lock,
)


def test_pack_unpack_roundtrip_with_binary(app_env, tmp_path):
    """Conteúdo com bytes NUL (SQLite/arquivos binários) sobrevive ao roundtrip."""
    src = tmp_path / "src"
    src.mkdir()
    (src / "user.js").write_text('pref("x", 1);\n')
    binary = src / "storage" / "data.bin"
    binary.parent.mkdir()
    binary.write_bytes(b"\x00\x01\x02\x00\xffA\x00B")

    blob = _pack_profile(src)
    dest = tmp_path / "dest"
    _unpack_profile(blob, dest)

    assert (dest / "user.js").read_text() == 'pref("x", 1);\n'
    assert (dest / "storage" / "data.bin").read_bytes() == b"\x00\x01\x02\x00\xffA\x00B"


def test_pack_excludes_rebuildable_caches(app_env, tmp_path):
    """`CACHE_DIRS` fica de fora do pack: era 93% do perfil do OOM de 2026-10-01.

    `storage/` (3,6 GB num perfil) segue DENTRO — só caches regeneráveis saem.
    """
    from pwm.profiles import CACHE_DIRS
    from pwm.session import _pack_manifest, _tar_manifest

    src = tmp_path / "src"
    src.mkdir()
    (src / "user.js").write_text('pref("x", 1);\n')
    (src / "storage").mkdir()
    (src / "storage" / "keep.bin").write_bytes(b"store\x00")
    for name in CACHE_DIRS:
        (src / name).mkdir()
        (src / name / "junk.bin").write_bytes(b"\x00cache\x00")

    blob = _pack_profile(src)
    assert _pack_manifest(src) == _tar_manifest(blob)  # manifesto espelha o tar

    dest = tmp_path / "dest"
    _unpack_profile(blob, dest)

    assert (dest / "user.js").exists()
    assert (dest / "storage" / "keep.bin").read_bytes() == b"store\x00"
    for name in CACHE_DIRS:
        assert not (dest / name).exists()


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
    # §10.3 (plano change-master-password-cycle-v2): a extração conferida
    # CONSUME o `.aes` — paridade F11-D2 com unlock_profile; o guard da
    # troca de senha desbloqueia com o restore.
    assert not (app_env / "profiles" / "p1.aes").exists()
    # caches não são empacotados (reconstruídos pelo Firefox) e nenhum
    # temporário de pack/unpack fica para trás
    assert not (restored / "cache2").exists()
    assert not (app_env / "profiles" / ".restore-p1").exists()
    assert not list((app_env / "profiles").glob(".unpack-*.tar"))


def test_restore_failure_preserves_only_copy(app_env, monkeypatch):
    """I3 intacto: extração que falha NUNCA apaga o `.aes` (única cópia) —
    o unlink só acontece DEPOIS da extração conferida."""
    from pwm import session
    from pwm.crypto import encrypt_profile

    init_db()
    add_persona("p1")
    secret = b"master-key"
    encrypt_profile(
        b"conteudo-tar-falso", secret, app_env / "profiles" / "p1.aes"
    )

    original = session.decrypt_profile_to_file

    def broken(aes, key, dest):
        original(aes, key, dest)
        raise RuntimeError("falha pós-descriptografia")

    monkeypatch.setattr(session, "decrypt_profile_to_file", broken)

    with pytest.raises(RuntimeError):
        restore_profile("p1", secret)

    assert (app_env / "profiles" / "p1.aes").exists(), "única cópia preservada"
    assert not (app_env / "profiles" / "p1").exists()
    assert not list((app_env / "profiles").glob(".unpack-*.tar"))


def test_restore_legacy_archive_with_caches_still_validates(app_env):
    """Regressão da tabela 4.3: `.aes` legado CONTÉM caches e o `_dir_manifest`
    full é quem valida a extração — sem migração de dado existente."""
    init_db()
    add_persona("old")
    pdir = make_profile(app_env / "profiles", "old", content='pref("v", 1);\n')
    (pdir / "cache2").mkdir()
    (pdir / "cache2" / "junk").write_bytes(b"\x00bin\x00")

    # Empacota SEM as exclusões (formato gerado antes do fix OOM de 2026-10-01)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for f in sorted(pdir.rglob("*")):
            if f.is_file() or f.is_symlink():
                tar.add(f, arcname=str(f.relative_to(pdir)), recursive=False)
    secret = b"master-key"
    encrypt_profile(buf.getvalue(), secret, app_env / "profiles" / "old.aes")
    shutil.rmtree(pdir)

    restored = restore_profile("old", secret)

    assert (restored / "user.js").read_text() == 'pref("v", 1);\n'
    # cache legado veio no tar e validou contra o manifesto full do disco
    assert (restored / "cache2" / "junk").read_bytes() == b"\x00bin\x00"


def test_sync_after_restore_has_no_pending_decrypt(app_env):
    """§10.5: com o restore consumindo o `.aes`, dir+`.aes` nunca persiste —
    run_sync não sinaliza `pending_decrypt` para a store restaurada."""
    from pwm import sync

    init_db()
    add_persona("p1")
    make_profile(app_env / "profiles", "p1")
    secret = b"master-key"
    secure_lock(secret)
    restore_profile("p1", secret)

    report = sync.run_sync()

    pend = [a for a in report.anomalies if a["type"] == "pending_decrypt"]
    assert not pend, f"pending_decrypt persistiu: {pend}"
    assert report.fs_consistent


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
    with pytest.raises(ValueError, match="Legacy"):
        _unpack_profile(b"user.js\x00pref('x', 1);", app_env / "x")


def test_tar_detection_prefers_new_format(app_env, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.txt").write_text("ok")
    blob = _pack_profile(src)

    dest = tmp_path / "dest"
    _unpack_profile(blob, dest)

    assert (dest / "a.txt").read_text() == "ok"
