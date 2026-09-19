"""Caos Fase 6: simula formatação do PC e resgate com senha + arquivos
estacionários (profiles/*.aes + vault.json). Sem o DB e sem o manager.

Este é o critério de aceite central da recuperação (objetivo macro #3).
"""
import shutil

import pytest
from db_helpers import add_persona, init_db

from pwm import vault
from pwm.session import restore_profile, secure_lock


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
    secure_lock(key)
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
    secure_lock(key)

    wrong = vault.derive_vault_key(b"errada")
    assert wrong != key

    with pytest.raises(PermissionError):
        restore_profile("p1", wrong)
    # Nenhum diretório parcial deixado para trás
    assert not (app_env / "profiles" / "p1").exists()
    assert not (app_env / "profiles" / ".restore-p1").exists()
