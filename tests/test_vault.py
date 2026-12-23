"""Guardas do cofre portátil (Fase 6, decisão D1).

O contrato central: a chave é rederivável de senha + vault.json, sem
depender do SQLite — pré-requisito para resgate pós-formatação.
"""
import base64
import io
import json
import tarfile
from pathlib import Path

import pytest
from db_helpers import init_db

from pwm import vault
from pwm.db import get_connection, set_runtime_state


def _vault_file(app_env):
    return app_env / "vault.json"


def test_vault_created_on_first_use(app_env):
    salt = vault.get_vault_salt()

    assert _vault_file(app_env).exists()
    assert len(salt) == 16
    data = json.loads(_vault_file(app_env).read_text())
    assert base64.b64decode(data["salt_b64"]) == salt
    assert data["kdf"] == "PBKDF2-SHA256"


def test_salt_is_stable_across_calls(app_env):
    assert vault.get_vault_salt() == vault.get_vault_salt()


def test_derive_vault_key_deterministic(app_env):
    init_db()
    k1 = vault.derive_vault_key(b"master-pass")
    k2 = vault.derive_vault_key(b"master-pass")

    assert k1 == k2
    assert len(k1) == 32
    assert vault.derive_vault_key(b"outra") != k1


def test_vault_file_is_not_secret(app_env):
    """vault.json guarda salt, nunca a senha/chave."""
    init_db()
    vault.derive_vault_key(b"minha-senha-secreta")

    raw = _vault_file(app_env).read_text()
    assert "minha-senha-secreta" not in raw
    assert len(json.loads(raw)["salt_b64"]) > 0


def test_migration_from_db_crypto_salt(app_env):
    """Instalação Fase 5: salt estava no DB; deve migrar sem trocar a chave."""
    init_db()
    legacy_salt = b"\x07" * 16
    set_runtime_state("crypto_salt", {"salt_b64": base64.b64encode(legacy_salt).decode()})

    migrated = vault.load_or_create_vault()

    assert base64.b64decode(migrated["salt_b64"]) == legacy_salt
    assert migrated.get("migrated_from") == "runtime_state.crypto_salt"
    assert vault.get_vault_salt() == legacy_salt


def test_export_import_roundtrip(app_env, tmp_path):
    init_db()
    vault.get_vault_salt()
    profiles = app_env / "profiles"
    (profiles / "p1").mkdir(parents=True)
    (profiles / "p1" / "user.js").write_text('pref("a", 1);\n')
    (profiles / "p1.aes").write_bytes(b"PWM2\x01" + b"\x00" * 48)

    bundle = vault.export_bundle(tmp_path / "rescue.tar.gz")
    assert bundle.exists()

    dest = tmp_path / "restored"
    vault.import_bundle(bundle, dest_dir=dest)

    assert (dest / "vault.json").exists()
    assert (dest / "profiles" / "p1" / "user.js").read_text() == 'pref("a", 1);\n'
    assert (dest / "profiles" / "p1.aes").exists()
    assert (dest / "README.txt").exists()


def test_export_includes_real_profiles(app_env, tmp_path):
    """Fase 7/F2: os .aes dos profiles reais entram no bundle de rescue."""
    init_db()
    vault.get_vault_salt()  # vault nasce ANTES dos `.aes` (guard v1 D2)
    real = app_env / "real-profiles"
    real.mkdir(parents=True, exist_ok=True)
    (real / "REAL1.lock.aes").write_bytes(b"PWM2\x01" + b"\x00" * 48)

    bundle = vault.export_bundle(tmp_path / "rescue.tar.gz")

    dest = tmp_path / "restored"
    vault.import_bundle(bundle, dest_dir=dest)
    assert (dest / "real-profiles" / "REAL1.lock.aes").exists()


def test_import_rejects_path_traversal(app_env, tmp_path):
    evil = tmp_path / "evil.tar.gz"
    with tarfile.open(evil, "w:gz") as tar:
        info = tarfile.TarInfo("../../fora.txt")
        payload = b"x"
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))

    with pytest.raises(ValueError, match="outside destination"):
        vault.import_bundle(evil, dest_dir=tmp_path / "dest")


def test_get_vault_iterations_reads_file(app_env):
    init_db()
    vault.load_or_create_vault()
    assert vault.get_vault_iterations() >= 600_000


def test_db_connection_still_works_after_vault(app_env):
    init_db()
    vault.get_vault_salt()
    with get_connection() as conn:
        assert conn.execute("SELECT 1").fetchone()[0] == 1


# ------------------------------------- sentinel (senha única) --------------
# docs/misc-one-pass-tp-rule-them-all.md §2.1: canário de verificação da
# chave derivada — nasce só em confirmação explícita; import_bundle invalida.


def test_sentinel_create_verify_and_invalidate(app_env):
    key = b"\x07" * 32
    assert not vault.sentinel_exists()

    vault.create_sentinel(key)
    assert vault.sentinel_exists()
    assert vault.verify_sentinel(key)
    assert not vault.verify_sentinel(b"\x08" * 32)  # chave divergente

    vault.invalidate_sentinel()
    assert not vault.sentinel_exists()
    vault.invalidate_sentinel()  # idempotente (missing_ok)


def test_import_bundle_invalidates_sentinel(app_env, tmp_path):
    init_db()
    vault.get_vault_salt()
    vault.create_sentinel(b"\x07" * 32)
    bundle = vault.export_bundle(tmp_path / "rescue.tar.gz")
    assert vault.sentinel_exists()

    vault.import_bundle(bundle, dest_dir=tmp_path / "restored")

    assert not vault.sentinel_exists(), (
        "sentinel antigo deve morrer junto com a troca do vault.json"
    )


# --------------------------- prova de abertura (fix-vault-key-mismatch) -----
# docs/fix-vault-key-mismatch.md §2.1: o sentinel prova "é a mesma chave que
# você confirmou da última vez", nunca "é a chave que abre os seus arquivos".
# O que falta é a prova direta: o `.aes` existe, abre?


def _write_aes(name: str, key: bytes, payload: bytes, *, real: bool = True) -> Path:
    from pwm import config, profiles_io
    from pwm.crypto import encrypt_profile

    if real:
        dest = profiles_io.archive_path(name)
        dest.parent.mkdir(parents=True, exist_ok=True)
    else:
        directory = config.PROFILES_DIR
        directory.mkdir(parents=True, exist_ok=True)
        dest = directory / f"{name}.aes"
    encrypt_profile(payload, key, dest)
    return dest


def test_archived_profiles_empty_without_archives(app_env):
    assert vault.archived_profiles() == []


def test_archived_profiles_orders_by_size(app_env):
    """Menor primeiro: o probe de abertura custa menos e dá a resposta já."""
    key = b"\x11" * 32
    _write_aes("grande", key, b"x" * 4096)
    small = _write_aes("pequeno", key, b"y" * 16)

    paths = vault.archived_profiles()

    assert paths[0] == small
    assert len(paths) == 2


def test_archived_profiles_covers_both_namespaces(app_env):
    """`.aes` do manager e dos profiles reais entram na mesma busca."""
    key = b"\x11" * 32
    real = _write_aes("reais", key, b"real", real=True)
    manager = _write_aes("manager", key, b"manager", real=False)

    assert set(vault.archived_profiles()) == {real, manager}


def test_key_opens_any_archive_probes_key(app_env):
    key = b"\x11" * 32
    wrong = b"\x12" * 32

    assert vault.key_opens_any_archive(key, vault.archived_profiles()) is False

    target = _write_aes("perfil", key, b"conteudo cifrado")
    paths = vault.archived_profiles()

    assert vault.key_opens_any_archive(key, paths) is True
    assert vault.key_opens_any_archive(wrong, paths) is False
    assert target.exists(), "a prova apenas le, nunca reescreve o arquivo"


def test_assert_key_matches_archives_three_states(app_env):
    key = b"\x11" * 32
    wrong = b"\x12" * 32

    # 1. instalação nova: sem `.aes` e sem sentinel -> qualquer chave serve
    vault.assert_key_matches_archives(key)

    _write_aes("perfil", key, b"perfil")
    vault.assert_key_matches_archives(key)  # 2. cofre aberto pela chave certa

    with pytest.raises(vault.VaultKeyMismatch):  # 3. chave que não abre nada
        vault.assert_key_matches_archives(wrong)


def test_assert_key_falls_back_to_sentinel_when_no_archives(app_env):
    """Sem `.aes` o sentinel é a única referência da chave confirmada."""
    key = b"\x11" * 32
    wrong = b"\x12" * 32
    vault.create_sentinel(key)

    vault.assert_key_matches_archives(key)
    with pytest.raises(vault.VaultKeyMismatch):
        vault.assert_key_matches_archives(wrong)


def test_vault_key_mismatch_is_permission_error(app_env):
    """adapter/routes/recovery.py já converte PermissionError em 409."""
    assert issubclass(vault.VaultKeyMismatch, PermissionError)


def test_mismatch_messages_are_the_approved_literals(app_env):
    assert vault.ARCHIVE_KEY_MISMATCH.startswith(
        "This password does not open the already encrypted profiles."
    )
    assert "key-sentinel.aes" in vault.SENTINEL_MISMATCH


# ------------------------------------------- scripts no bundle (v1.1, E2)


def test_export_bundle_includes_scripts_json(app_env, tmp_path):
    """O bundle de rescue leva a lista de scripts (E2) como JSON na raiz."""
    init_db()

    bundle = vault.export_bundle(tmp_path / "rescue.tar.gz")
    with tarfile.open(bundle) as tar:
        payload = json.loads(tar.extractfile("scripts.json").read())

    assert payload["format"] == "pwm-scripts"
    assert payload["version"] == 1
    assert {s["id"] for s in payload["scripts"]} == {
        "seed-permissoes", "seed-cache-50mb",
    }


def test_import_bundle_applies_scripts_merge(app_env, tmp_path):
    """`pwm vault import` faz upsert dos scripts e NÃO despeja o JSON no disco."""
    from pwm.scripts import delete_script, list_scripts

    init_db()
    bundle = vault.export_bundle(tmp_path / "rescue.tar.gz")
    delete_script("seed-cache-50mb")
    assert len(list_scripts()) == 1

    dest = tmp_path / "restored"
    vault.import_bundle(bundle, dest_dir=dest)

    assert len(list_scripts()) == 2  # merge por id restaurou o seed
    assert not (dest / "scripts.json").exists()


def test_import_bundle_without_scripts_member_is_ok(app_env, tmp_path):
    """Bundle antigo (sem scripts.json): import segue normal, lista intacta."""
    from pwm.scripts import list_scripts

    init_db()
    old = tmp_path / "old.tar.gz"
    with tarfile.open(old, "w:gz") as tar:
        info = tarfile.TarInfo("README.txt")
        payload = b"bundle antigo"
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))

    dest = tmp_path / "restored"
    vault.import_bundle(old, dest_dir=dest)

    assert (dest / "README.txt").exists()
    assert len(list_scripts()) == 2
