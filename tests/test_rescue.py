"""Caos Fase 6: simula formatação do PC e resgate com senha + arquivos
estacionários (profiles/*.aes + vault.json). Sem o DB e sem o manager.

Este é o critério de aceite central da recuperação (objetivo macro #3).
"""
import shutil

import pytest
from db_helpers import add_persona, init_db
from session_helpers import lock_manager_profiles

from pwm import vault
from pwm.session import restore_profile


def test_rescue_after_format(app_env):
    init_db()
    add_persona("work")
    pdir = app_env / "profiles" / "work"
    pdir.mkdir(parents=True)
    (pdir / "user.js").write_text('pref("empresa", true);\n')
    (pdir / "binary.bin").write_bytes(b"\x89PNG\x00\x00data")

    # 1. Usuário deriva a chave da senha e faz o lock
    master = b"minha-master-password"
    key = vault.derive_vault_key(master)
    lock_manager_profiles(app_env / "profiles", key)
    assert (app_env / "profiles" / "work.aes").exists()

    # 2. Simula formatação: só profiles/ + vault.json sobrevivem
    saved_profiles = app_env / "rescue-profiles"
    shutil.copytree(app_env / "profiles", saved_profiles)
    saved_vault = (app_env / "vault.json").read_bytes()

    shutil.rmtree(app_env / "profiles")
    (app_env / "profiles").mkdir()  # instalação limpa
    (app_env / "persona_manager.db").unlink(missing_ok=True)
    (app_env / "vault.json").unlink(missing_ok=True)

    # 3. Rescue: restaura os arquivos estacionários
    shutil.copytree(saved_profiles, app_env / "profiles", dirs_exist_ok=True)
    (app_env / "vault.json").write_bytes(saved_vault)

    # 4. Mesma senha -> mesma chave -> restore
    key2 = vault.derive_vault_key(master)
    assert key2 == key

    restored = restore_profile("work", key2)

    assert (restored / "user.js").read_text() == 'pref("empresa", true);\n'
    assert (restored / "binary.bin").read_bytes() == b"\x89PNG\x00\x00data"


def test_rescue_wrong_password_fails_cleanly(app_env):
    init_db()
    add_persona("p1")
    d = app_env / "profiles" / "p1"
    d.mkdir(parents=True)
    (d / "user.js").write_text("x")

    key = vault.derive_vault_key(b"certa")
    lock_manager_profiles(app_env / "profiles", key)

    wrong = vault.derive_vault_key(b"errada")
    assert wrong != key

    with pytest.raises(PermissionError):
        restore_profile("p1", wrong)
    # Nenhum diretório parcial deixado para trás
    assert not (app_env / "profiles" / "p1").exists()
    assert not (app_env / "profiles" / ".restore-p1").exists()


def test_rescue_real_profile_after_format(app_env, tmp_path):
    """Fase 7/F2: resgate do profile REAL (não a cópia do manager).

    lock_profile -> data/real-profiles/<id>.aes -> export -> "formata" ->
    import -> unlock_profile com a mesma senha.
    """
    from pwm import profiles_io
    from pwm.session import lock_profile, unlock_profile

    init_db()
    d = profiles_io.profile_path("REAL1")
    d.mkdir(parents=True)
    (d / "user.js").write_text('pref("empresa", true);\n')
    (d / "binary.bin").write_bytes(b"\x89PNG\x00\x00data")
    (d / "cookies.sqlite").write_bytes(b"cookies-data")

    master = b"minha-master-password"
    key = vault.derive_vault_key(master)
    lock_profile("REAL1", key)

    assert profiles_io.archive_path("REAL1").exists()  # data/real-profiles/
    assert d.is_dir() and not (d / "cookies.sqlite").exists()

    bundle = vault.export_bundle(tmp_path / "rescue.tar.gz")

    # "Formata": apaga real-profiles, vault e DB; mantém só o bundle
    shutil.rmtree(app_env / "real-profiles")
    (app_env / "vault.json").unlink(missing_ok=True)
    (app_env / "persona_manager.db").unlink(missing_ok=True)

    vault.import_bundle(bundle)  # restaura real-profiles/ + vault.json

    key2 = vault.derive_vault_key(master)
    assert key2 == key
    unlock_profile("REAL1", key2)

    assert (d / "user.js").read_text() == 'pref("empresa", true);\n'
    assert (d / "binary.bin").read_bytes() == b"\x89PNG\x00\x00data"
    assert (d / "cookies.sqlite").read_bytes() == b"cookies-data"
