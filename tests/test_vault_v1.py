"""Fase 1 do plano vault-n-backup (docs/plans/vault-n-backup-v1.md).

Cobertura: guarda no `pwm init` (D1), guard de vault ausente (D2),
export/import com manifest e --plaintext (D4), troca de senha por fases
retomáveis (D5), on-board via /api/setup (D7).
"""
import base64
import io
import json
import tarfile

import pytest
from db_helpers import init_db
from typer.testing import CliRunner

from pwm import cli, db, profiles_io, vault

runner = CliRunner()


def _write_manager_aes(app_env, name="p1", key=b"\x01" * 32, payload=b"dados"):
    from pwm.config import PROFILES_DIR
    from pwm.crypto import encrypt_profile

    dest = PROFILES_DIR / f"{name}.aes"
    encrypt_profile(payload, key, dest)
    return dest


def _vault_and_sentinel(key=b"\x11" * 32):
    vault.load_or_create_vault()
    vault.create_sentinel(key)


# ------------------------------------------------------------------ D1: init


def test_init_blocks_with_archives_no_vault(app_env):
    init_db()
    _write_manager_aes(app_env)
    result = runner.invoke(cli.app, ["init"], input="admin-pass\nadmin-pass\n")
    assert result.exit_code == 1, result.output
    assert "Bloqueado" in result.output
    assert "vault.json        : ausente" in result.output
    assert "key-sentinel.aes  : ausente" in result.output
    assert "Solução:" in result.output
    assert "zero knowledge" in result.output
    assert not (app_env / "vault.json").exists(), "init não pode criar cofre sob `.aes`"


def test_init_blocks_with_archives_vault_but_no_sentinel(app_env):
    init_db()
    vault.load_or_create_vault()  # cofre primeiro; `.aes` depois (ordem D2)
    _write_manager_aes(app_env)
    assert vault.sentinel_exists() is False

    result = runner.invoke(cli.app, ["init"], input="admin-pass\nadmin-pass\n")
    assert result.exit_code == 1, result.output
    assert "Bloqueado" in result.output
    assert "key-sentinel.aes  : ausente" in result.output
    assert "Solução:" in result.output


def test_init_warns_but_proceeds_with_full_restore_state(app_env):
    """Estado completo de restore = vault + sentinela + .env (hash admin)."""
    from pwm.config import get_settings

    init_db()
    _vault_and_sentinel()
    _write_manager_aes(app_env)
    (app_env.parent / ".env").write_text("ADMIN_PASSWORD_HASH=$2b$12$fixedhash\n")
    get_settings.cache_clear()

    result = runner.invoke(cli.app, ["init"])
    assert result.exit_code == 0, result.output
    assert "Arquivos criptografados encontrados" in result.output
    assert (app_env / "vault.json").exists()


def test_init_aborts_with_archives_but_missing_env(app_env):
    """.aes > 0 + env ausente (não interativo) -> aborta listando TODAS as
    peças do restore + solução (o hash admin só volta do backup)."""
    init_db()
    _vault_and_sentinel()
    _write_manager_aes(app_env)

    result = runner.invoke(cli.app, ["init"])
    assert result.exit_code == 1, result.output
    assert "Bloqueado" in result.output
    assert "vault.json        : presente" in result.output
    assert "key-sentinel.aes  : presente" in result.output
    assert ".env              : ausente (ADMIN_PASSWORD_HASH)" in result.output
    assert "Solução:" in result.output
    assert "rode `pwm init` em um terminal" in result.output
    assert not (app_env.parent / ".env").exists()


# ------------------------------------------------- web-first-run A2: structure


def test_init_structure_only_creates_dirs_without_any_secret(
    app_env, monkeypatch
):
    """PWM_INIT_STRUCTURE_ONLY=1: só dirs — sem prompt, vault, DB nem .env."""
    monkeypatch.setenv("PWM_INIT_STRUCTURE_ONLY", "1")

    result = runner.invoke(cli.app, ["init"])
    assert result.exit_code == 0, result.output
    assert "somente estrutura" in result.output
    assert app_env.exists() and (app_env / "profiles").is_dir()
    assert not (app_env / "vault.json").exists()
    assert not (app_env / "persona_manager.db").exists()
    assert not (app_env.parent / ".env").exists()


def test_init_structure_only_still_blocks_broken_restore_state(
    app_env, monkeypatch
):
    """Guards v1 continuam obrigatórios no modo estrutura (.aes incompleto)."""
    monkeypatch.setenv("PWM_INIT_STRUCTURE_ONLY", "1")
    init_db()
    _write_manager_aes(app_env)

    result = runner.invoke(cli.app, ["init"])
    assert result.exit_code == 1, result.output
    assert "Bloqueado" in result.output
    assert not (app_env / "vault.json").exists()


def test_init_structure_only_with_full_state_touches_nothing(
    app_env, monkeypatch
):
    """Estado completo de restore: modo estrutura não cria DB nem toca hash."""
    from pwm.config import get_settings

    monkeypatch.setenv("PWM_INIT_STRUCTURE_ONLY", "1")
    _vault_and_sentinel()
    _write_manager_aes(app_env)
    (app_env.parent / ".env").write_text("ADMIN_PASSWORD_HASH=$2b$12$fixedhash\n")
    get_settings.cache_clear()

    result = runner.invoke(cli.app, ["init"])
    assert result.exit_code == 0, result.output
    assert "somente estrutura" in result.output
    assert not (app_env / "persona_manager.db").exists()


# ------------------------------------------------------------------ D2: guard


def test_load_or_create_vault_raises_with_archives_no_vault(app_env):
    _write_manager_aes(app_env)
    with pytest.raises(vault.VaultMissingError):
        vault.load_or_create_vault()
    assert not (app_env / "vault.json").exists(), "nesta condição NADA é escrito"


def test_vault_missing_error_maps_to_409(app_env):
    assert issubclass(vault.VaultMissingError, PermissionError)


def test_vault_missing_message_is_generic(app_env):
    assert vault.VAULT_MISSING == "incorrect or missing salt or master password"


def test_get_vault_salt_propagates_guard(app_env):
    _write_manager_aes(app_env)
    with pytest.raises(vault.VaultMissingError):
        vault.get_vault_salt()


def test_load_or_create_vault_creates_normally_without_archives(app_env):
    vault.load_or_create_vault()
    assert (app_env / "vault.json").exists()


def test_load_or_create_vault_refuses_corrupt_vault(app_env):
    path = app_env / "vault.json"
    path.write_text('{"salt_b64": "broken"')
    before = path.read_bytes()

    with pytest.raises(vault.VaultMissingError):
        vault.load_or_create_vault()

    assert path.read_bytes() == before, "vault ilegível não pode ser sobrescrito"


def test_load_or_create_vault_refuses_new_salt_over_cipher_db(app_env):
    # header não-SQLite = DB cifrado para efeito do guard
    (app_env / "persona_manager.db").write_bytes(b"X" * 100)

    with pytest.raises(vault.VaultMissingError):
        vault.load_or_create_vault()

    assert not (app_env / "vault.json").exists()


# ------------------------------------------------------------------ D4: export


def test_bundle_manifest_embedded(app_env, tmp_path):
    init_db()
    vault.get_vault_salt()
    salt = vault.get_vault_salt()

    bundle = vault.export_bundle(tmp_path / "b.tar.gz")
    with tarfile.open(bundle) as tar:
        manifest = json.loads(tar.extractfile("manifest.json").read())

    assert manifest["format"] == "pwm-vault-export"
    assert manifest["version"] == 1
    assert manifest["salt_fp"] == salt[:8].hex()
    assert manifest["sentinel"] is False
    assert manifest["aes_manager"] == 0 and manifest["aes_real"] == 0


def test_export_plaintext_refuses_with_archives(app_env, tmp_path):
    init_db()
    _vault_and_sentinel()
    _write_manager_aes(app_env)

    result = runner.invoke(
        cli.app, ["vault", "export", "--plaintext", str(tmp_path / "b.tar.gz")]
    )
    assert result.exit_code == 1, result.output
    assert "recusado" in result.output
    assert not (tmp_path / "b.tar.gz").exists()


def test_export_plaintext_allows_clean_state(app_env, tmp_path):
    init_db()
    vault.get_vault_salt()
    result = runner.invoke(
        cli.app, ["vault", "export", "--plaintext", str(tmp_path / "b.tar.gz")]
    )
    assert result.exit_code == 0, result.output
    assert (tmp_path / "b.tar.gz").exists()


def test_export_mixed_state_warns_with_counts(app_env, tmp_path):
    init_db()
    _vault_and_sentinel()
    _write_manager_aes(app_env, key=bytes(32))
    result = runner.invoke(cli.app, ["vault", "export", str(tmp_path / "b.tar.gz")])
    assert result.exit_code == 0, result.output
    assert "senha mestra de origem" in result.output
    assert "de manager e 0 reais" in result.output


def test_import_requires_confirm_on_salt_mismatch(app_env, tmp_path):
    import base64 as b64
    import os as _os

    init_db()
    vault.get_vault_salt()
    bundle = vault.export_bundle(tmp_path / "b.tar.gz")

    # Outro vault (salt diferente) no destino
    vault._write_vault({
        "version": 1, "kdf": "PBKDF2-SHA256", "iterations": 600_000,
        "salt_b64": b64.b64encode(_os.urandom(16)).decode(),
        "created_at": "2026-01-01T00:00:00+00:00",
    })
    dest = tmp_path / "restored"
    with pytest.raises(vault.BundleSaltMismatch):
        vault.import_bundle(bundle, dest_dir=dest, confirm=False)
    assert not dest.exists()
    vault.import_bundle(bundle, dest_dir=dest, confirm=True)
    assert (dest / "vault.json").exists()


def test_read_bundle_manifest_fallback_legacy(app_env, tmp_path):
    """Bundle pré-manifest: contagens por membro, salt_fp ausente, import ok."""
    init_db()
    legacy = tmp_path / "old.tar.gz"
    with tarfile.open(legacy, "w:gz") as tar:
        info = tarfile.TarInfo("profiles/p1.aes")
        payload = b"x" * 8
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))

    manifest = vault.read_bundle_manifest(legacy)
    assert manifest["aes_manager"] == 1
    assert manifest["salt_fp"] is None
    dest = tmp_path / "restored"
    vault.import_bundle(legacy, dest_dir=dest)
    assert (dest / "profiles" / "p1.aes").exists()


# ------------------------------------------------------------------ D5: troca


def _make_decrypted_profile_dirs():
    from pwm import config
    from pwm.config import PROFILES_DIR

    manager = PROFILES_DIR / "mgr1"
    manager.mkdir(parents=True, exist_ok=True)
    (manager / "user.js").write_text('user_pref("k", true);\n')
    real = profiles_io.REAL_PROFILES_DIR / "real1"
    real.mkdir(parents=True, exist_ok=True)
    (real / "user.js").write_text('user_pref("r", false);\n')
    return config.PROFILES_DIR


def test_password_switch_full_flow(app_env):
    init_db()
    from pwm.config import PROFILES_DIR, REAL_ARCHIVE_DIR

    old_pwd, new_pwd = b"velha-mestra", b"nova-mestra"
    old_key = vault.derive_vault_key(old_pwd)
    _vault_and_sentinel(old_key)
    _make_decrypted_profile_dirs()

    assert vault.read_vault_state() is None
    result = vault.run_password_switch(old_key, vault.derive_vault_key(new_pwd))

    assert result["complete"] is True
    assert vault.read_vault_state() is None, "transição encerrada = sem estado"
    # ciclo v2 (plano change-master-password-cycle §10): SEM re-encrypt —
    # os perfis seguem DESBLOQUEADOS (fresh-start pós-first-run).
    assert (PROFILES_DIR / "mgr1").is_dir()
    assert (profiles_io.REAL_PROFILES_DIR / "real1").is_dir()
    assert not (PROFILES_DIR / "mgr1.aes").exists()
    assert not (REAL_ARCHIVE_DIR / "real1.aes").exists()

    # Sentinela = nova; antiga não confere mais
    assert vault.verify_sentinel(vault.derive_vault_key(new_pwd))
    assert not vault.verify_sentinel(old_key)


def test_password_switch_resumes_decrypt_stage(app_env):
    """Crash na fase 1: partial (manager decifrado, real ainda `.aes`) + estado."""
    init_db()
    from pwm.config import PROFILES_DIR, REAL_ARCHIVE_DIR
    from pwm.crypto import encrypt_profile

    old_pwd = b"velha"
    new_pwd = b"nova"
    old_key = vault.derive_vault_key(old_pwd)
    _vault_and_sentinel(old_key)

    # Parcial: manager já decifrado (dir, sem .aes); real ainda `.aes` puro
    mgr = PROFILES_DIR / "mgr1"
    mgr.mkdir(parents=True, exist_ok=True)
    (mgr / "user.js").write_text('user_pref("k", true);\n')

    # `.aes` real válido: TAR PAX do conteúdo do perfil (formato da Fase 6)
    from session_helpers import pack_profile

    staging = app_env.parent / "staging-real1"
    staging.mkdir(parents=True, exist_ok=True)
    (staging / "user.js").write_text('user_pref("r", false);\n')
    REAL_ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    encrypt_profile(pack_profile(staging), old_key, REAL_ARCHIVE_DIR / "real1.aes")
    vault.record_vault_state("password_switch", stage="decrypt")

    result = vault.run_password_switch(old_key, vault.derive_vault_key(new_pwd))
    assert result["complete"] is True
    assert vault.verify_sentinel(vault.derive_vault_key(new_pwd))
    assert not vault.verify_sentinel(old_key)

    # Estado final da troca (ciclo v2): a fase 1 foi retomada e concluída
    # (real1 decifrado); nada é RE-cifrado — perfis seguem desbloqueados.
    assert (profiles_io.REAL_PROFILES_DIR / "real1").is_dir()
    assert not (REAL_ARCHIVE_DIR / "real1.aes").exists()
    assert (PROFILES_DIR / "mgr1").is_dir()
    assert not (PROFILES_DIR / "mgr1.aes").exists()


def test_password_switch_resume_post_reconfirm_uses_new_sentinel(app_env):
    """Crash pós-reconfirm: sentinela NOVA confere; a retomada completa
    (rekey idempotente) e NADA é re-cifrado — perfis seguem desbloqueados."""
    init_db()
    from pwm.config import PROFILES_DIR, REAL_ARCHIVE_DIR

    new_key = vault.derive_vault_key(b"nova")
    _vault_and_sentinel(new_key)  # crash após reconfirm
    _make_decrypted_profile_dirs()
    vault.record_vault_state("password_switch", stage="reconfirm")

    result = vault.run_password_switch(new_key, new_key)
    assert result["complete"] is True
    assert (PROFILES_DIR / "mgr1").is_dir()
    assert (profiles_io.REAL_PROFILES_DIR / "real1").is_dir()
    assert not (PROFILES_DIR / "mgr1.aes").exists()
    assert not (REAL_ARCHIVE_DIR / "real1.aes").exists()


def test_password_switch_reconfirm_requires_zero_archives(app_env):
    """Fase 2 rígida: com qualquer `.aes` restante, reconfirm recusa."""
    init_db()
    from pwm.vault import _switch_reconfirm

    old_key = vault.derive_vault_key(b"velha")
    new_key = vault.derive_vault_key(b"nova")
    vault.load_or_create_vault()
    vault.create_sentinel(old_key)
    _write_manager_aes(app_env, key=old_key)

    with pytest.raises(vault.VaultKeyMismatch):
        _switch_reconfirm(new_key)


def test_password_switch_aborts_when_decrypt_fails(app_env):
    """`.aes` ilegível na fase 1: sem completo, sem tocar sentinela."""
    init_db()
    old_key = vault.derive_vault_key(b"velha")
    new_key = vault.derive_vault_key(b"nova")
    _vault_and_sentinel(old_key)
    _make_decrypted_profile_dirs()
    corrupt = _write_manager_aes(app_env, name="quebrado", key=old_key)
    corrupt.write_bytes(b"PWM2\x01" + b"\x00" * 48)

    result = vault.run_password_switch(old_key, new_key)
    assert result["complete"] is False
    assert result["stage"] == "decrypt"
    assert result["failed"], "o `.aes` corrompido vai para failed"
    assert vault.verify_sentinel(old_key), "sentinela antiga intacta"


# ------------------------------------------------------------------ D7: setup


def _bundle_bytes(src: bytes) -> dict:
    return {
        "bundle": ("bundle.tar.gz", io.BytesIO(src), "application/x-gzip"),
    }


FOREIGN_MASTER = b"foreign-master"


def _foreign_bundle(tmp_path):
    """Bundle de OUTRA instalação (vault/salt B) e a chave B."""
    vault.load_or_create_vault()
    key_b = vault.derive_vault_key(FOREIGN_MASTER)
    return vault.export_bundle(tmp_path / "foreign.tar.gz"), key_b


def _local_vault(app_env, master: bytes = b"local-master"):
    """Troca o vault B por um local (A); devolve a chave A."""
    (app_env / "vault.json").unlink(missing_ok=True)
    vault.invalidate_sentinel()
    vault.load_or_create_vault()
    return vault.derive_vault_key(master)


async def _login(client):
    resp = await client.post("/api/auth/login", json={"password": "testpw"})
    assert resp.status_code == 200


async def test_setup_state_requires_jwt(client):
    assert (await client.get("/api/setup/state")).status_code == 401


async def test_crypto_params_409_when_vault_unreadable(client, app_env):
    await _login(client)
    (app_env / "vault.json").write_text("{")

    resp = await client.get("/api/config/crypto-params")

    assert resp.status_code == 409


async def test_setup_state_shape(client, api_env):
    await _login(client)
    init_db()
    vault.get_vault_salt()
    resp = await client.get("/api/setup/state")
    assert resp.status_code == 200
    body = resp.json()
    assert body["vault_present"] is True
    assert body["sentinel_present"] is False
    assert body["archives"] == {"manager": 0, "real": 0}
    assert body["vault_state"] is None


async def test_setup_inspect_accepts_large_bundle(client, api_env, tmp_path):
    """O upload é gravado por chunks; um bundle grande não pode estourar a RAM."""
    await _login(client)
    init_db()
    vault.get_vault_salt()
    bundle = vault.export_bundle(tmp_path / "b.tar.gz")
    big = tmp_path / "big.bin"
    big.write_bytes(b"x" * (5 * 1024 * 1024))
    repacked = tmp_path / "big.tar.gz"
    with tarfile.open(bundle) as src, tarfile.open(repacked, "w:gz") as dst:
        for member in src.getmembers():
            dst.addfile(member, src.extractfile(member))
        dst.add(big, arcname="big.bin")

    resp = await client.post(
        "/api/setup/inspect", files=_bundle_bytes(repacked.read_bytes())
    )

    assert resp.status_code == 200


async def test_setup_inspect_returns_bundle_params(client, api_env, tmp_path):
    await _login(client)
    init_db()
    vault.get_vault_salt()
    bundle = vault.export_bundle(tmp_path / "b.tar.gz")

    resp = await client.post("/api/setup/inspect", files=_bundle_bytes(bundle.read_bytes()))
    assert resp.status_code == 200
    body = resp.json()
    assert base64.b64decode(body["salt_b64"]) == vault.get_vault_salt()
    assert body["iterations"] >= 600_000
    assert body["format"] == "pwm-vault-export"


async def test_setup_restore_backup_probes_and_restores(client, api_env, tmp_path):
    """Happy path: prova todos os `.aes` com a chave derivada do salt do bundle."""
    from pwm.config import PROFILES_DIR, REAL_ARCHIVE_DIR

    await _login(client)
    init_db()
    vault.get_vault_salt()
    key = vault.derive_vault_key(b"senha-do-bundle")
    vault.create_sentinel(key)
    profiles_dir = PROFILES_DIR
    (profiles_dir / "p1").mkdir(parents=True, exist_ok=True)
    from pwm.crypto import encrypt_profile
    encrypt_profile(b"payload-1", key, profiles_dir / "p1.aes")
    REAL_ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    encrypt_profile(b"payload-2", key, REAL_ARCHIVE_DIR / "r1.aes")

    bundle = vault.export_bundle(tmp_path / "b.tar.gz")

    # "Máquina nova": limpa dados, mas mantém o bundle
    import shutil

    shutil.rmtree(profiles_dir)
    shutil.rmtree(REAL_ARCHIVE_DIR)
    vault.invalidate_sentinel()

    resp = await client.post(
        "/api/setup/restore-backup",
        files=_bundle_bytes(bundle.read_bytes()),
        data={"aes_key_b64": base64.b64encode(key).decode()},
    )
    assert resp.status_code == 204, resp.text
    assert (PROFILES_DIR / "p1.aes").exists()
    assert (REAL_ARCHIVE_DIR / "r1.aes").exists()
    assert vault.sentinel_exists() is False, "sentinela invalida pós-import"
    state = (await client.get("/api/setup/state")).json()
    assert state["archives"] == {"manager": 1, "real": 1}


async def test_setup_restore_backup_wrong_key_409_generic(client, api_env, tmp_path):
    await _login(client)
    init_db()
    from pwm.config import PROFILES_DIR
    from pwm.crypto import encrypt_profile

    key = vault.derive_vault_key(b"senha-do-bundle")
    vault.get_vault_salt()
    profiles = PROFILES_DIR
    (profiles / "p1").mkdir(parents=True, exist_ok=True)
    encrypt_profile(b"payload", key, profiles / "p1.aes")

    bundle = vault.export_bundle(tmp_path / "b.tar.gz")
    resp = await client.post(
        "/api/setup/restore-backup",
        files=_bundle_bytes(bundle.read_bytes()),
        data={"aes_key_b64": base64.b64encode(b"\x09" * 32).decode()},
    )
    assert resp.status_code == 409
    assert resp.json()["detail"]["message"] == "salt ou senha mestra incorreta ou ausente"


async def test_restore_refuses_bundle_that_does_not_open_local_db(
    client, api_env, tmp_path
):
    bundle, key_b = _foreign_bundle(tmp_path)
    key_a = _local_vault(api_env)
    salt_a = vault.get_vault_salt()
    init_db()
    db.set_database_key(db.derive_db_key(key_a))
    assert db.migrate_db_to_cipher(key_a)
    db.clear_database_key()

    await _login(client)
    resp = await client.post(
        "/api/setup/restore-backup",
        files=_bundle_bytes(bundle.read_bytes()),
        data={"aes_key_b64": base64.b64encode(key_b).decode()},
    )

    assert resp.status_code == 409
    assert vault.get_vault_salt() == salt_a, "salt local preservado"
    assert db.key_opens_database(db.derive_db_key(key_a)), "DB local ainda abre"


async def test_restore_refuses_bundle_that_does_not_open_local_archives(
    client, api_env, tmp_path
):
    bundle, key_b = _foreign_bundle(tmp_path)
    key_a = _local_vault(api_env)
    archive = _write_manager_aes(api_env, key=key_a)

    await _login(client)
    resp = await client.post(
        "/api/setup/restore-backup",
        files=_bundle_bytes(bundle.read_bytes()),
        data={"aes_key_b64": base64.b64encode(key_b).decode()},
    )

    assert resp.status_code == 409
    assert archive.exists(), "archive local preservado"


async def test_setup_restore_backup_invalid_key_400(client, api_env, tmp_path):
    await _login(client)
    resp = await client.post(
        "/api/setup/restore-backup",
        files=_bundle_bytes(b"junk"),
        data={"aes_key_b64": base64.b64encode(b"curta").decode()},
    )
    assert resp.status_code == 400


# --------------------------------------- web-first-run B: bootstrap/init/reset


@pytest.fixture
async def fresh_client(app_env):
    """Client SEM hash admin (estado virgin — onboarding web)."""
    from httpx import ASGITransport, AsyncClient

    from adapter.main import app

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"Accept-Language": "pt-BR"},
    ) as ac:
        yield ac


async def test_bootstrap_onboarding_virgin(fresh_client, app_env):
    resp = await fresh_client.post("/api/setup/bootstrap")
    assert resp.status_code == 200
    body = resp.json()
    assert body["mode"] == "onboarding"
    assert body["state"]["admin_hash_present"] is False
    assert body["state"]["archives"] == {"manager": 0, "real": 0}
    assert resp.cookies.get("pwm_session"), "sessão emitida para onboarding"


async def test_bootstrap_401_when_hash_present(client):
    """S7/S8: config com senha → login normal, stateless (D-c)."""
    resp = await client.post("/api/setup/bootstrap")
    assert resp.status_code == 401


async def test_bootstrap_blocked_never_issues_session(fresh_client, app_env):
    """S6: `.aes` sem cofre → guia, sem sessão, sem avanço."""
    _write_manager_aes(app_env)
    resp = await fresh_client.post("/api/setup/bootstrap")
    assert resp.status_code == 200
    assert resp.json()["mode"] == "blocked"
    assert not resp.cookies.get("pwm_session")


async def test_bootstrap_admin_reset_with_intact_crypto(fresh_client, app_env):
    """S3: vault + sentinela, só falta o hash → reset de admin."""
    _vault_and_sentinel()
    resp = await fresh_client.post("/api/setup/bootstrap")
    assert resp.status_code == 200
    assert resp.json()["mode"] == "admin_reset"
    assert resp.cookies.get("pwm_session")


async def test_bootstrap_admin_reset_no_sentinel_zero_aes(fresh_client, app_env):
    """S4: vault sem sentinela e 0 `.aes` → reset; sentinela nasce no unlock."""
    vault.get_vault_salt()
    resp = await fresh_client.post("/api/setup/bootstrap")
    assert resp.status_code == 200
    assert resp.json()["mode"] == "admin_reset"


async def test_bootstrap_blocked_sentinel_missing_with_aes(fresh_client, app_env):
    """S5: vault + `.aes` + sem sentinela → restore incompleto, bloqueado."""
    vault.get_vault_salt()
    _write_manager_aes(app_env)
    resp = await fresh_client.post("/api/setup/bootstrap")
    assert resp.status_code == 200
    assert resp.json()["mode"] == "blocked"
    assert not resp.cookies.get("pwm_session")


async def test_initialize_creates_vault_hash_and_login_works(
    fresh_client, app_env
):
    from pwm.config import get_settings

    boot = await fresh_client.post("/api/setup/bootstrap")
    assert boot.status_code == 200

    resp = await fresh_client.post(
        "/api/setup/initialize", json={"admin_password": "segura123"}
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["state"]["vault_present"] is True
    assert body["state"]["admin_hash_present"] is True
    assert len(base64.b64decode(body["crypto_params"]["salt_b64"])) > 0

    env_file = app_env.parent / ".env"
    assert env_file.exists()
    assert (env_file.stat().st_mode & 0o777) == 0o600
    get_settings.cache_clear()
    assert get_settings().admin_password_hash

    login = await fresh_client.post(
        "/api/auth/login", json={"password": "segura123"}
    )
    assert login.status_code == 200


async def test_initialize_requires_bootstrap_session(fresh_client, app_env):
    resp = await fresh_client.post(
        "/api/setup/initialize", json={"admin_password": "segura123"}
    )
    assert resp.status_code == 401


async def test_initialize_refuses_corrupt_vault(fresh_client, app_env):
    boot = await fresh_client.post("/api/setup/bootstrap")
    assert boot.status_code == 200
    (app_env / "vault.json").write_text("{")

    resp = await fresh_client.post(
        "/api/setup/initialize", json={"admin_password": "segura123"}
    )

    assert resp.status_code == 409
    assert (app_env / "vault.json").read_text() == "{"


async def test_initialize_refuses_under_archives(fresh_client, app_env):
    """Invariante v1 F1/F2: nunca gerar salt novo sob `.aes`."""
    boot = await fresh_client.post("/api/setup/bootstrap")
    assert boot.status_code == 200
    _write_manager_aes(app_env)

    resp = await fresh_client.post(
        "/api/setup/initialize", json={"admin_password": "segura123"}
    )
    assert resp.status_code == 409


async def test_initialize_short_password_rejected(fresh_client, app_env):
    await fresh_client.post("/api/setup/bootstrap")
    resp = await fresh_client.post(
        "/api/setup/initialize", json={"admin_password": "curta"}
    )
    assert resp.status_code == 422


async def test_initialize_rejects_password_over_72_bytes(fresh_client, app_env):
    await fresh_client.post("/api/setup/bootstrap")

    resp = await fresh_client.post(
        "/api/setup/initialize", json={"admin_password": "😀" * 40}
    )

    assert resp.status_code == 400
    assert "72 bytes" in resp.json()["detail"]["message"]
    assert not (app_env / "vault.json").exists()


async def test_admin_password_sets_hash_and_is_once(fresh_client, app_env):
    _vault_and_sentinel()
    boot = await fresh_client.post("/api/setup/bootstrap")
    assert boot.json()["mode"] == "admin_reset"

    resp = await fresh_client.post(
        "/api/setup/admin-password", json={"admin_password": "novasenha1"}
    )
    assert resp.status_code == 200, resp.text

    login = await fresh_client.post(
        "/api/auth/login", json={"password": "novasenha1"}
    )
    assert login.status_code == 200

    again = await fresh_client.post(
        "/api/setup/admin-password", json={"admin_password": "outrasenha1"}
    )
    assert again.status_code == 409, "hash nunca é sobrescrito"


async def test_admin_password_refused_sentinel_missing_with_aes(
    fresh_client, app_env
):
    vault.get_vault_salt()
    boot = await fresh_client.post("/api/setup/bootstrap")
    assert boot.json()["mode"] == "admin_reset"
    _write_manager_aes(app_env)

    resp = await fresh_client.post(
        "/api/setup/admin-password", json={"admin_password": "novasenha1"}
    )
    assert resp.status_code == 409


def test_password_switch_rekeys_ciphered_db(app_env):
    """P4 × D5: após a troca, a db_key NOVA (HKDF da nova senha) precisa abrir
    o SQLCipher — senão o próximo unlock destrava um cofre irrecuperável."""
    from pwm import db

    init_db()
    old_key = vault.derive_vault_key(b"velha")
    new_key = vault.derive_vault_key(b"nova")
    _vault_and_sentinel(old_key)

    db.set_database_key(db.derive_db_key(old_key))
    assert db.migrate_db_to_cipher(old_key)
    db.clear_database_key()

    _make_decrypted_profile_dirs()
    db.set_database_key(db.derive_db_key(old_key))  # warmup pós-unlock

    result = vault.run_password_switch(old_key, new_key)
    assert result["complete"] is True

    assert db.key_opens_database(db.derive_db_key(new_key)), (
        "DB ainda abrindo só com a senha antiga — troca ignora o SQLCipher"
    )
    assert not db.key_opens_database(db.derive_db_key(old_key))
    db.clear_database_key()


def test_password_switch_rekey_phase_resumes_after_crash(app_env):
    """Crash no meio do rekey (sentinela ainda VELHA, DB ainda VELHO):
    retomada com a senha antiga completa rekey → reconfirm → reencrypt."""
    from pwm import db

    init_db()
    old_key = vault.derive_vault_key(b"velha")
    new_key = vault.derive_vault_key(b"nova")
    _vault_and_sentinel(old_key)

    db.set_database_key(db.derive_db_key(old_key))
    assert db.migrate_db_to_cipher(old_key)  # RAM = db_key velha
    _make_decrypted_profile_dirs()
    vault.record_vault_state("password_switch", stage="rekey")

    result = vault.run_password_switch(old_key, new_key)
    assert result["complete"] is True
    assert result["rekeyed"] is True
    assert vault.read_vault_state() is None
    assert db.key_opens_database(db.derive_db_key(new_key))
    assert not db.key_opens_database(db.derive_db_key(old_key))
    db.clear_database_key()


def test_password_switch_rekey_idempotent_when_already_done(app_env):
    """Crash entre o replace do DB e o registro da próxima fase: DB já abre
    com a NOVA chave, sentinela ainda velha — retomada sem re-exportar."""
    from pwm import db

    init_db()
    old_key = vault.derive_vault_key(b"velha")
    new_key = vault.derive_vault_key(b"nova")
    _vault_and_sentinel(old_key)

    db.set_database_key(db.derive_db_key(new_key))
    assert db.migrate_db_to_cipher(new_key)  # DB já na chave nova
    _make_decrypted_profile_dirs()
    vault.record_vault_state("password_switch", stage="rekey")

    # retomada típica: RAM/typed key = NOVA (o disco só abre com ela)
    result = vault.run_password_switch(new_key, new_key)
    assert result["complete"] is True
    assert db.key_opens_database(db.derive_db_key(new_key))
    assert vault.verify_sentinel(new_key)
    db.clear_database_key()
