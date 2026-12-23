"""Guardas dos comandos offline da Fase 5 (db sub-app + pwm resolve).

Estes caminhos também são exercidos pelos testes de caos em subprocesso
(invisíveis ao coverage do processo principal) — aqui ficam verdes
in-process para o critério >85%.
"""
import json

from db_helpers import add_persona, init_db, make_profile
from typer.testing import CliRunner

from pwm import vault
from pwm.cli import app

runner = CliRunner()


# ------------------------------------------------------------------ db


def test_db_verify_exit_codes(app_env):
    init_db()
    ok = runner.invoke(app, ["db", "verify-integrity"])
    assert ok.exit_code == 0, ok.output

    (app_env / "persona_manager.db").write_bytes(b"lixo" * 32)
    broken = runner.invoke(app, ["db", "verify-integrity"])
    assert broken.exit_code == 1


def test_db_verify_virgin_is_first_run_exit_0(app_env):
    """First-run web: máquina virgem (installer sem senha) não pode ser
    barrada no ExecStartPre — o DB nasce no boot/unlock, não no installer."""
    assert not (app_env / "persona_manager.db").exists()
    result = runner.invoke(app, ["db", "verify-integrity"])
    assert result.exit_code == 0, result.output
    assert "Primeiro uso pendente" in result.output


def test_db_verify_missing_db_with_vault_fails(app_env):
    """DB ausente COM cofre = estado suspeito (backup incompleto / DB
    apagado): integridade não é proveável → exit 1 honesto."""
    vault.load_or_create_vault()
    assert not (app_env / "persona_manager.db").exists()
    result = runner.invoke(app, ["db", "verify-integrity"])
    assert result.exit_code == 1, result.output


def test_db_backup_creates_timestamped_copy(app_env):
    init_db()
    result = runner.invoke(app, ["db", "backup"])
    assert result.exit_code == 0, result.output
    assert list((app_env / "backups").glob("persona_manager.*.db"))


def test_db_rebuild_from_snapshot_counts_personas(app_env, tmp_path):
    init_db()
    snap = tmp_path / "snap.json"
    snap.write_text(json.dumps({
        "personas": {"px": {"name": "PX", "sites": {}}},
        "sites": {},
    }))

    result = runner.invoke(app, ["db", "rebuild-from-snapshot", str(snap)])

    assert result.exit_code == 0, result.output
    assert "1 personas" in result.output



def test_resolve_orphan_archive_moves_to_backups(app_env):
    (app_env / "profiles" / "o1.aes").write_bytes(b"\x00" * 49)

    result = runner.invoke(
        app, ["resolve", "--type", "orphan_archive", "--id", "o1",
              "--action", "archive"])

    assert result.exit_code == 0, result.output
    assert (app_env / "backups" / "o1.aes").exists()


def test_resolve_unmanaged_archive_prompts_and_encrypts(app_env):
    d = app_env / "profiles" / "um"
    d.mkdir()
    (d / "user.js").write_text("data")

    result = runner.invoke(
        app, ["resolve", "--type", "unmanaged_decrypted", "--id", "um",
              "--action", "archive"],
        input="master-offline\n")

    assert result.exit_code == 0, result.output
    assert (app_env / "profiles" / "um.aes").exists()
    assert not d.exists()


def test_resolve_missing_relink_requires_target(app_env):
    result = runner.invoke(
        app, ["resolve", "--type", "missing_profile", "--id", "x",
              "--action", "relink"])
    assert result.exit_code == 1


def test_resolve_missing_relink_renames_dir(app_env):
    init_db()
    add_persona("antigo")
    make_profile(app_env / "profiles", "novo-nome")

    result = runner.invoke(
        app, ["resolve", "--type", "missing_profile", "--id", "antigo",
              "--action", "relink", "--target", "novo-nome"])

    assert result.exit_code == 0, result.output
    assert (app_env / "profiles" / "antigo" / "user.js").exists()


def test_resolve_pending_complete_uses_provided_password(app_env):
    init_db()
    add_persona("pd")
    d = make_profile(app_env / "profiles", "pd")
    from pwm.crypto import decrypt_profile, encrypt_profile
    from pwm.vault import derive_vault_key

    # Fase 6: o .aes é cifrado com a vault key derivada da senha digitada
    encrypt_profile(
        b"velho", derive_vault_key(b"nova-master"), app_env / "profiles" / "pd.aes"
    )

    result = runner.invoke(
        app, ["resolve", "--type", "pending_decrypt", "--id", "pd",
              "--action", "complete"],
        input="nova-master\n")

    assert result.exit_code == 0, result.output
    assert not d.exists()
    # o .aes original é mantido; a pasta vai para quarentena
    blob = decrypt_profile(
        app_env / "profiles" / "pd.aes", derive_vault_key(b"nova-master")
    )
    assert blob == b"velho"
    from pwm import quarantine
    items = quarantine.list_capsules()["items"]
    assert items and items[0]["anomaly_type"] == "pending_decrypt"


def test_resolve_config_drift_restore_without_snapshot_fails_cleanly(app_env):
    init_db()
    result = runner.invoke(
        app, ["resolve", "--type", "config_drift", "--id", "qualquer",
              "--action", "restore_snapshot"])
    assert result.exit_code == 1
