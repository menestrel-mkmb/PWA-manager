"""Fase 2 do plano mestre vault-n-backup-v2 — DB cifrado com SQLCipher.

Cobertura: chave HKDF `pwm-db`, conexão dupla (plain transicional/cipher
final), migração idempotente no primeiro unlock, arquivo em repouso cifrado,
backup cipher, verify-integrity FS-mode e DatabaseLockedError.
"""

import pytest
from db_helpers import add_persona, init_db

from pwm import db, vault


@pytest.fixture(autouse=True)
def clean_db_key():
    """Higiene: chave de páginas nunca vaza entre testes."""
    yield
    db.clear_database_key()


def _vault_with_key(master: bytes = b"mestra"):
    vault.load_or_create_vault()
    key = vault.derive_vault_key(master)
    vault.create_sentinel(key)
    return key


# ------------------------------------------------------------------ chave

def test_derive_db_key_is_deterministic_and_distinct_from_vault_key():
    vault_key = b"\x07" * 32
    k1 = db.derive_db_key(vault_key)
    k2 = db.derive_db_key(vault_key)
    assert k1 == k2 and len(k1) == 32
    assert k1 != vault_key, "HKDF separa domínio: db_key ≠ vault_key"


def test_db_key_set_get_clear_roundtrip():
    db.set_database_key(b"\x02" * 32)
    assert db.get_database_key() == b"\x02" * 32
    db.clear_database_key()
    assert db.get_database_key() is None


# ------------------------------------------------------------------ migração


def test_plaintext_db_exists_and_migrate_marks_cipher(app_env):
    init_db()
    add_persona("p1")
    assert not db.db_file_encrypted()

    migrated = db.migrate_db_to_cipher(b"\x01" * 32)

    assert migrated is True
    assert db.db_file_encrypted()
    # dados sobrevivem à receita sqlcipher_export (leitura COM a chave)
    db.set_database_key(db.derive_db_key(b"\x01" * 32))
    assert db.managed_persona_ids() == {"p1"}


def test_migration_is_idempotent(app_env):
    init_db()
    key = db.derive_db_key(b"\x01" * 32)
    assert db.migrate_db_to_cipher(key) is True
    assert db.migrate_db_to_cipher(key) is False  # já em repouso cifrado


def test_migration_aborts_without_corrupting_on_bad_state(app_env):
    """Junk no DB: `db_file_encrypted()` mascara como 'cifrado' → migração
    recusa-se (early-return) e o arquivo permanece intocado, sem tmp."""
    init_db()
    vault.load_or_create_vault()
    (app_env / "persona_manager.db").write_bytes(b"nao-e-sqlite" * 16)
    orig = (app_env / "persona_manager.db").read_bytes()

    migrated = db.migrate_db_to_cipher(b"\x01" * 32)

    assert migrated is False, "junk ≠ cofre legítimo: sem migração"
    assert (app_env / "persona_manager.db").read_bytes() == orig, "plaintext intacto"
    assert not list(app_env.glob("*.cipher-tmp*")), "não sobra tmp da migração"


def test_vault_state_records_migration_phase(app_env):
    init_db()
    assert vault.read_vault_state() is None
    key = db.derive_db_key(b"\x01" * 32)
    db.set_database_key(key)
    db.migrate_db_to_cipher(key)
    assert vault.read_vault_state() is None, "fases completas limpas"


# ------------------------------------------------------------------ locks


def test_cipher_db_without_key_raises_database_locked(app_env):
    init_db()
    key = _vault_with_key()
    db.set_database_key(db.derive_db_key(key))
    db.migrate_db_to_cipher(key)
    db.clear_database_key()

    with pytest.raises(db.DatabaseLockedError), db.get_connection():
        pass


def test_database_locked_error_maps_to_permission_error():
    assert issubclass(db.DatabaseLockedError, PermissionError)


def test_initialize_db_locked_raises(app_env):
    init_db()
    key = _vault_with_key()
    db.set_database_key(db.derive_db_key(key))
    db.migrate_db_to_cipher(key)
    db.clear_database_key()

    with pytest.raises(db.DatabaseLockedError):
        db.initialize_db()


def test_cipher_db_key_open_roundtrip(app_env):
    init_db()
    vault_key = _vault_with_key()
    db.set_database_key(db.derive_db_key(vault_key))
    db.migrate_db_to_cipher(vault_key)
    add_persona("ciphered")
    db.clear_database_key()

    db.set_database_key(db.derive_db_key(vault_key))
    assert db.managed_persona_ids() == {"ciphered"}


# ------------------------------------------------------------------ backup


def test_backup_db_output_is_cipher_and_openable(app_env):
    init_db()
    vault_key = _vault_with_key()
    db.set_database_key(db.derive_db_key(vault_key))
    db.migrate_db_to_cipher(vault_key)
    add_persona("backup-me")

    dest = db.backup_db()

    assert db.db_file_encrypted(dest), "backup nasce cifrado (F2.3)"
    from sqlcipher3 import dbapi2 as cipher3

    chk = cipher3.connect(str(dest))
    chk.execute(f"PRAGMA key = \"x'{db.derive_db_key(vault_key).hex()}'\"")
    chk.row_factory = cipher3.Row
    names = [r["name"] for r in chk.execute("SELECT name FROM personas").fetchall()]
    chk.close()
    assert names[0].lower() == "backup-me"


# ------------------------------------------------------------------ integridade


def test_verify_integrity_locked_reports_none(app_env):
    init_db()
    vault_key = _vault_with_key()
    db.set_database_key(db.derive_db_key(vault_key))
    db.migrate_db_to_cipher(vault_key)
    db.clear_database_key()

    report = db.verify_integrity()
    assert report["quick_check"] == "locked"
    assert report["db_ok"] is None and report["ok"] is False


def test_verify_integrity_with_key_is_ok(app_env):
    init_db()
    vault_key = _vault_with_key()
    db.set_database_key(db.derive_db_key(vault_key))
    db.migrate_db_to_cipher(vault_key)

    report = db.verify_integrity()
    assert report["ok"] is True
    assert report["quick_check"] == "ok"


# ------------------------------------------------------------------ FS-mode recovery


def test_recovery_fs_mode_with_vault(app_env):
    init_db()
    """DB cipher + sem chave + cofre = fs_mode honesto (db_ok None)."""
    from pwm.recovery import run_full_scan

    vault_key = _vault_with_key()
    db.set_database_key(db.derive_db_key(vault_key))
    db.migrate_db_to_cipher(vault_key)
    db.clear_database_key()

    manifest = run_full_scan(strict=True)
    assert manifest["fs_mode"] is True
    assert manifest["integrity"]["db_ok"] is None
    assert manifest["requires_auth"] is True


def test_recovery_corrupt_without_vault_is_failure(app_env):
    init_db()
    """Arquivo cifrado-sem-cofre = corrupção percebida: strict aborta."""
    import pytest as _pytest

    from pwm.recovery import run_full_scan

    vault_key = _vault_with_key()
    db.set_database_key(db.derive_db_key(vault_key))
    db.migrate_db_to_cipher(vault_key)
    db.clear_database_key()
    (app_env / "vault.json").unlink()

    with _pytest.raises(SystemExit):
        run_full_scan(strict=True)
