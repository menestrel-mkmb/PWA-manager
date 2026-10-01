"""Guardas do cofre portátil (Fase 6, decisão D1).

O contrato central: a chave é rederivável de senha + vault.json, sem
depender do SQLite — pré-requisito para resgate pós-formatação.
"""
import base64
import io
import json
import tarfile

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
    real = app_env / "real-profiles"
    real.mkdir(parents=True, exist_ok=True)
    (real / "REAL1.aes").write_bytes(b"PWM2\x01" + b"\x00" * 48)

    bundle = vault.export_bundle(tmp_path / "rescue.tar.gz")

    dest = tmp_path / "restored"
    vault.import_bundle(bundle, dest_dir=dest)
    assert (dest / "real-profiles" / "REAL1.aes").exists()


def test_import_rejects_path_traversal(app_env, tmp_path):
    evil = tmp_path / "evil.tar.gz"
    with tarfile.open(evil, "w:gz") as tar:
        info = tarfile.TarInfo("../../fora.txt")
        payload = b"x"
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))

    with pytest.raises(ValueError, match="fora do destino"):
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
