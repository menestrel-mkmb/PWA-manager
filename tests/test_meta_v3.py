"""Fase 3 do plano mestre vault-n-backup-v2 — selo dos metadados (v3).

Cobertura (docs/plans/vault-n-backup-v3.md §5): T-roundtrip por tier,
T-conflict (D4), T-lifecycle (unlock → lock SSE → shutdown), T-addon-store
(D11), T-switch×selo (D9), T-gate CLI + re-selo (D10), T-import-order (D12),
T-fs-mode (config_ok None), T-protectivos, T-inventory (I6) e D6 (labels
fora do log).
"""

import base64
import io
import json
import tarfile
from pathlib import Path

from db_helpers import add_site, init_db
from typer.testing import CliRunner

from pwm import cli, db, meta, vault

runner = CliRunner()
MASTER = "mestra-v3"
NEW = "n0va-chave-2026"
NEW_ADMIN = "n0va-adm1n-2026"


def _key(master: str = MASTER) -> bytes:
    return vault.derive_vault_key(master.encode())


def _vault_sentinel(key: bytes) -> bytes:
    vault.load_or_create_vault()
    vault.create_sentinel(key)
    return key


def _live_path(app_env) -> Path:
    """Caminho do config vivo no sandbox (convenção do conftest: tmp/live-config.json)."""
    return app_env.parent / "live-config.json"


def _seal_targets(app_env) -> dict[Path, bytes]:
    """Semeia um exemplar de cada tier de arquivo; devolve caminho → bytes."""
    from pwm.config import DATA_DIR

    live = _live_path(app_env)
    env_dir = DATA_DIR / "addon-envelopes"
    env_dir.mkdir(parents=True, exist_ok=True)
    pb_dir = DATA_DIR / "policy-backups"
    pb_dir.mkdir(parents=True, exist_ok=True)

    contents: dict[Path, bytes] = {}
    envelope = env_dir / "ub.json"
    envelope.write_text(json.dumps({"filters": "x", "config": {"k": 1}}))
    contents[envelope] = envelope.read_bytes()

    policy_bak = pb_dir / "policies-1.json"
    policy_bak.write_text(json.dumps({"ExtensionSettings": {}}))
    contents[policy_bak] = policy_bak.read_bytes()

    journal = DATA_DIR / "addon-state.json"
    journal.write_text(json.dumps({"version": 1, "entries": {}}))
    contents[journal] = journal.read_bytes()

    snapshot = DATA_DIR / "config.complete.json"
    snapshot.write_text(json.dumps({"personas": {}}))
    contents[snapshot] = snapshot.read_bytes()

    (DATA_DIR / "config.last_valid.json").write_text(json.dumps({"personas": {}}))
    contents[DATA_DIR / "config.last_valid.json"] = b'{"personas": {}}'

    live.write_text(json.dumps({"sites": {"a": 1}}))
    contents[live] = live.read_bytes()
    return contents


def _aes(plain: Path) -> Path:
    return Path(str(plain) + ".aes")


def _cipher_db(master: str = MASTER) -> bytes:
    """DB plaintext → SQLCipher com a vault key (F2.1), sem chave na RAM."""
    init_db()
    key = _vault_sentinel(_key(master))
    db.set_database_key(db.derive_db_key(key))
    db.migrate_db_to_cipher(key)
    db.clear_database_key()
    return key


def _seed_addon_store_backup() -> Path:
    from pwm.config import BACKUP_DIR

    backup_dir = BACKUP_DIR / "addon-store" / "p1" / "uid" / "12345"
    backup_dir.mkdir(parents=True)
    (backup_dir / "manifest.json").write_text(
        json.dumps({"files": {"store.sqlite": "h1"}})
    )
    (backup_dir / "store.sqlite").write_bytes(b"raw-sqlite-bytes")
    return backup_dir


# ------------------------------------------------------------------ D1: chave


def test_derive_meta_key_domain_separation():
    vault_key = b"\x07" * 32
    k1 = meta.derive_meta_key(vault_key)
    k2 = meta.derive_meta_key(vault_key)
    assert k1 == k2 and len(k1) == 32
    assert k1 != vault_key
    assert k1 != db.derive_db_key(vault_key), "domínios HKDF separados"


# ------------------------------------------------------------------ D2/D3: roundtrip por tier


def test_seal_roundtrip_all_file_tiers(app_env):

    key = _vault_sentinel(_key())
    contents = _seal_targets(app_env)

    report = meta.seal_all(key)
    assert not report["failed"] and not report["skipped"]
    assert {p.name for p in report["sealed"]} == {
        "addon-state.json",
        "config.complete.json",
        "config.last_valid.json",
        "ub.json",
        "policies-1.json",
        "live-config.json",
    }
    for plain in contents:
        assert not plain.exists(), "plaintext removido só após prova (I3)"
        assert _aes(plain).exists(), "par `.aes` ao lado (D2)"

    unseal = meta.unseal_all(key)
    assert not unseal["failed"]
    assert {Path(p) for p in unseal["sealed"]} == set(contents)
    for plain, blob in contents.items():
        assert plain.read_bytes() == blob, f"{plain.name} íntegro no roundtrip"


def test_seal_all_refuses_key_that_does_not_match(app_env):
    """Chave que o lock recusou não pode selar: o plaintext seria apagado e
    o `.aes` ficaria sob uma meta_key que o próximo unlock não deriva."""
    key = _vault_sentinel(_key())
    live = _live_path(app_env)
    live.write_text('{"a": 1}\n')

    report = meta.seal_all(b"\x09" * 32)

    assert report["sealed"] == []
    assert report["failed"][0]["id"] == "vault_key"
    assert live.exists(), "plaintext preservado"
    assert not _aes(live).exists()

    ok = meta.seal_all(key)
    assert live.name in {p.name for p in ok["sealed"]}


def test_seal_and_unseal_are_idempotent(app_env):
    key = _vault_sentinel(_key())
    contents = _seal_targets(app_env)

    assert meta.seal_all(key)["sealed"]
    second = meta.seal_all(key)
    assert second["sealed"] == [] and not second["failed"], "segunda passada no-op"

    meta.unseal_all(key)
    again = meta.unseal_all(key)
    assert again["sealed"] == [] and not again["failed"]
    assert len(again["plain"]) == len(contents), "sem `.aes` → plain (no-op)"


# ------------------------------------------------------------------ D11: backup de add-on


def test_seal_roundtrip_addon_store_backup(app_env):
    from pwm.crypto import decrypt_profile

    key = _vault_sentinel(_key())
    backup_dir = _seed_addon_store_backup()
    tar_aes = backup_dir.parent / "12345.tar.aes"

    report = meta.seal_all(key)
    sealed = next(p for p in report["sealed"] if p.name == "12345")
    assert sealed == backup_dir
    assert tar_aes.exists() and not backup_dir.exists(), "I3: dir após prova"
    assert not (backup_dir.parent / "12345.tar").exists(), "tar sem resíduo"

    blob = decrypt_profile(tar_aes, meta.derive_meta_key(key))
    with tarfile.open(fileobj=io.BytesIO(blob)) as tar:
        assert "manifest.json" in tar.getnames(), "manifest (sha256) segue no tar"

    unseal = meta.unseal_all(key)
    assert not unseal["failed"]
    assert (backup_dir / "store.sqlite").read_bytes() == b"raw-sqlite-bytes"
    assert not tar_aes.exists()


def test_unseal_restores_dir_from_genuine_tar_aes(app_env):
    """D4 no tier de diretório: crash mid-unseal (dir removido) → o `.tar.aes`
    autêntico vence e restaura o backup."""
    import shutil

    from pwm.crypto import encrypt_profile_from_file

    key = _vault_sentinel(_key())
    backup_dir = _seed_addon_store_backup()
    tar_aes = backup_dir.parent / "12345.tar.aes"
    staging = backup_dir.parent / ".staging.tar"
    with tarfile.open(staging, "w") as tar:
        tar.add(backup_dir / "manifest.json", arcname="manifest.json")
        tar.add(backup_dir / "store.sqlite", arcname="store.sqlite")
    encrypt_profile_from_file(staging, meta.derive_meta_key(key), tar_aes)
    staging.unlink()
    shutil.rmtree(backup_dir)

    unseal = meta.unseal_all(key)
    assert not unseal["failed"]
    assert (backup_dir / "store.sqlite").read_bytes() == b"raw-sqlite-bytes"
    assert not tar_aes.exists()


def test_addon_store_seal_refuses_coexistence(app_env):
    import shutil

    from pwm.crypto import encrypt_profile_from_file

    key = _vault_sentinel(_key())
    backup_dir = _seed_addon_store_backup()
    tar_aes = backup_dir.parent / "12345.tar.aes"
    tar_aes.write_bytes(b"junk-nunca-selado-por-ninguem")

    seal = meta.seal_all(key)
    assert "12345" in {p.name for p in seal["skipped"]}, "D4: conflito recusado"
    assert backup_dir.exists(), "plaintext preservado"

    unseal = meta.unseal_all(key)
    assert unseal["failed"], "junk não-PWM2 → `.aes` não provado"
    assert backup_dir.exists() and tar_aes.exists(), "nada apagado"

    # resolução real do conflito: o DONO troca o `.aes` junk pelo autêntico
    tar_aes.unlink()
    staging = backup_dir.parent / ".staging.tar"
    with tarfile.open(staging, "w") as tar:
        for f in sorted(backup_dir.iterdir()):
            tar.add(f, arcname=f.name)
    encrypt_profile_from_file(staging, meta.derive_meta_key(key), tar_aes)
    staging.unlink()
    shutil.rmtree(backup_dir)

    resolved = meta.unseal_all(key)
    assert not resolved["failed"]
    assert (backup_dir / "store.sqlite").read_bytes() == b"raw-sqlite-bytes"


# ------------------------------------------------------------------ D4: conflitos honestos


def test_seal_refuses_coexistence_and_preserves_plain(app_env):
    from pwm.config import DATA_DIR

    key = _vault_sentinel(_key())
    target = DATA_DIR / "addon-state.json"
    target.write_text("{}")
    _aes(target).write_bytes(b"pre-existent-junk")

    report = meta.seal_all(key)
    assert not report["sealed"] and not report["failed"]
    assert report["skipped"], "recusa honesta (D4)"
    assert target.exists(), "plaintext intacto"

    unseal = meta.unseal_all(key)
    assert len(unseal["failed"]) == 1, "junk não-PWM2 → `.aes` não provado"
    assert target.exists() and _aes(target).exists(), "nada apagado"


def test_unseal_resolves_coexistence_preferring_valid_aes(app_env):
    from pwm.config import DATA_DIR
    from pwm.crypto import encrypt_profile

    key = _vault_sentinel(_key())
    target = DATA_DIR / "config.complete.json"
    target.write_text(json.dumps({"personas": {"antigo": 1}}))
    encrypt_profile(
        b'{"personas": {"do-aes": 1}}', meta.derive_meta_key(key), _aes(target)
    )

    unseal = meta.unseal_all(key)
    assert len(unseal["conflicts"]) == 1, "coexistência resolvida pelo `.aes`"
    assert not _aes(target).exists()
    assert target.read_text() == '{"personas": {"do-aes": 1}}'


def test_seal_failure_keeps_plain_never_deletes_only_copy(app_env, monkeypatch):
    """I3: prova falhando → output próprio removido; plaintext preservado."""
    import pwm.crypto
    from pwm.config import DATA_DIR

    key = _vault_sentinel(_key())
    target = DATA_DIR / "addon-state.json"
    target.write_text("{}")

    original_check = pwm.crypto.decrypt_check

    def broken_check(path, password):
        if path.name == "addon-state.json.aes":
            raise PermissionError("senha incorreta ou arquivo corrompido")
        return original_check(path, password)

    monkeypatch.setattr(pwm.crypto, "decrypt_check", broken_check)
    report = meta.seal_all(key)

    assert len(report["failed"]) == 1
    assert target.exists(), "plaintext nunca apagado sem prova"
    assert not _aes(target).exists(), "output próprio falho removido"


# ------------------------------------------------------------------ T-lifecycle (unlock → lock SSE → shutdown)


async def _auth(client, key: bytes):
    assert (
        await client.post("/api/auth/login", json={"password": "testpw"})
    ).status_code == 200
    r = await client.post(
        "/api/auth/unlock", json={"aes_key_b64": base64.b64encode(key).decode()}
    )
    assert r.status_code == 204, r.text


async def _lock_events(client) -> list[tuple[str | None, str]]:
    events: list[tuple[str | None, str]] = []
    async with client.stream("POST", "/api/actions/lock") as resp:
        assert resp.status_code == 200
        current = None
        async for line in resp.aiter_lines():
            if line.startswith("event:"):
                current = line.split(":", 1)[1].strip()
            elif line.startswith("data:") and current:
                events.append((current, line.split(":", 1)[1].strip()))
    return events


async def test_unlock_warmup_unseals_and_lock_sse_reseals(client, api_env):
    from pwm.config import DATA_DIR

    key = _vault_sentinel(_key())
    _seal_targets(api_env)
    meta.seal_all(key)  # estado pré-unlock: TUDO selado

    init_db()
    await _auth(client, key)

    assert (DATA_DIR / "addon-state.json").exists(), "warm-up desela (primeiro passo)"
    assert _live_path(api_env).exists(), "config vivo aberto para o sync"
    assert not meta.sealed_any()

    events = await _lock_events(client)
    assert events[-1][0] == "wiped", "evento wiped inalterado (contrato SSE)"
    assert meta.sealed_any(), "lock SSE re-sela (D5 — incondicional)"
    assert not (DATA_DIR / "addon-state.json").exists()
    assert _aes(DATA_DIR / "addon-state.json").exists()


async def test_lock_sse_seals_even_with_lock_on_logout_false(client, api_env):
    from pwm.config import DATA_DIR

    key = _vault_sentinel(_key())
    init_db()
    await _auth(client, key)
    _seal_targets(api_env)  # diários/snapshots nascem em claro na sessão
    await client.post("/api/settings/lock-on-logout", json={"enabled": False})

    events = await _lock_events(client)
    complete = json.loads(next(d for e, d in events if e == "complete"))
    assert complete.get("disabled") is True, "logout sem cifragem de perfis"
    assert events[-1][0] == "wiped"

    # D5: o selo dos metadados roda MESMO sem cifragem de perfis
    assert _aes(DATA_DIR / "addon-state.json").exists()
    assert not (DATA_DIR / "addon-state.json").exists()


async def test_shutdown_seals_unconditionally(client, api_env):
    from adapter.dependencies import get_session_store
    from adapter.main import app, lifespan
    from pwm.config import DATA_DIR

    key = _vault_sentinel(_key())
    init_db()
    await _auth(client, key)
    _seal_targets(api_env)

    async with lifespan(app):
        pass

    assert get_session_store()._store == {}
    assert _aes(DATA_DIR / "addon-state.json").exists(), "shutdown sela (D5)"
    assert not (DATA_DIR / "addon-state.json").exists()


# ------------------------------------------------------------------ T-fs-mode


def test_recovery_config_ok_none_when_live_config_sealed(app_env):
    from pwm.recovery import run_full_scan

    sealed = _aes(_live_path(app_env))
    sealed.write_bytes(b"PWM2" + b"\x00" * 60)

    manifest = run_full_scan(strict=False)
    assert manifest["integrity"]["config_ok"] is None
    assert manifest["anomalies"]["config_drift"] == [], "sem falso drift"


# ------------------------------------------------------------------ T-protectivos + T-inventory (I6)


def test_seal_leaves_protected_artifacts_untouched(app_env):
    from pwm.config import DATA_DIR

    key = _vault_sentinel(_key())
    vault_json = DATA_DIR / "vault.json"
    sentinel = DATA_DIR / "key-sentinel.aes"
    before = (vault_json.read_bytes(), sentinel.read_bytes())
    xpi = DATA_DIR / "addon-xpi" / "u.xpi"
    xpi.parent.mkdir(parents=True, exist_ok=True)
    xpi.write_bytes(b"xpi-bytes")
    log_file = DATA_DIR / "pwm.log"
    log_file.write_text("linha de log\n")

    _seal_targets(app_env)
    meta.seal_all(key)

    assert vault_json.read_bytes() == before[0], "vault.json NUNCA selado (pré-unlock)"
    assert sentinel.read_bytes() == before[1], "sentinel inalterado"
    assert xpi.read_bytes() == b"xpi-bytes", "addon-xpi permanece plaintext"
    assert log_file.read_text() == "linha de log\n", "pwm.log permanece (D6)"


def test_post_seal_data_dir_has_no_loose_json_or_tar(app_env):
    """I6/T-inventory: nenhum metadado plaintext fora da whitelist sobra."""
    from pwm.config import DATA_DIR

    key = _vault_sentinel(_key())
    _seal_targets(app_env)
    _seed_addon_store_backup()

    report = meta.seal_all(key)
    assert not report["failed"] and not report["skipped"]

    loose_json = [
        p
        for p in DATA_DIR.rglob("*.json")
        if "addon-xpi" not in p.parts and p.name != "vault.json"
    ]
    assert not loose_json, f"plaintext fora da whitelist: {loose_json}"
    assert not list(DATA_DIR.rglob("*.tar")), "tar intermediário deliberado"


# ------------------------------------------------------------------ T-switch×selo (D9)


def _seed_profile_dirs():
    from pwm import profiles_io
    from pwm.config import PROFILES_DIR

    mgr = PROFILES_DIR / "mgr1"
    mgr.mkdir(parents=True, exist_ok=True)
    (mgr / "user.js").write_text('user_pref("k", true);\n')
    real = profiles_io.REAL_PROFILES_DIR / "real1"
    real.mkdir(parents=True, exist_ok=True)
    (real / "user.js").write_text('user_pref("r", false);\n')


def test_password_switch_unseals_sealed_metadata(app_env):
    """D9 no ciclo v2 (sem re-encrypt): selo sob meta_key_old é DESELADO na
    fase decrypt e segue plaintext — o lock normal re-sela com a nova."""
    init_db()
    old_key = _vault_sentinel(_key("velha"))
    new_key = vault.derive_vault_key(b"nova")
    _seed_profile_dirs()
    contents = _seal_targets(app_env)
    meta.seal_all(old_key)  # estado pós-lock típico: perfis + metadados selados

    result = vault.run_password_switch(old_key, new_key)
    assert result["complete"] is True, result

    for plain, blob in contents.items():
        assert plain.is_file(), f"{plain.name}: deselado (ciclo fresh-start)"
        assert not _aes(plain).exists(), "nada é re-selado no switch"
        assert plain.read_bytes() == blob, "conteúdo preservado"

    assert not meta.unseal_all(new_key)["sealed"], "inventário já está aberto"
    assert vault.verify_sentinel(new_key)
    assert not vault.verify_sentinel(old_key)


def test_password_switch_resume_post_reconfirm_keeps_meta_plain(app_env):
    """Crash pós-reconfirm: plaintext de metadados NÃO é selado pela
    retomada (ciclo v2, sem re-encrypt) — o lock normal sela depois."""
    from pwm.config import DATA_DIR

    init_db()
    new_key = vault.derive_vault_key(b"nova")
    _vault_sentinel(new_key)  # sentinela já é da nova (crash pós-reconfirm)
    _seed_profile_dirs()
    _seal_targets(app_env)  # plaintext: deselado antes do crash
    vault.record_vault_state("password_switch", stage="reconfirm")

    result = vault.run_password_switch(new_key, new_key)
    assert result["complete"] is True

    assert (DATA_DIR / "addon-state.json").is_file()
    assert not _aes(DATA_DIR / "addon-state.json").exists(), (
        "nada é re-selado no switch (ciclo fresh-start)"
    )


def test_password_switch_aborts_when_meta_unseal_fails(app_env):
    init_db()
    old_key = _vault_sentinel(_key("velha"))
    new_key = vault.derive_vault_key(b"nova")
    _seed_profile_dirs()
    _seal_targets(app_env)
    assert meta.seal_all(old_key)["sealed"]

    (app_env / "addon-state.json.aes").write_bytes(b"PWM2\x01" + b"\x00" * 60)

    result = vault.run_password_switch(old_key, new_key)
    assert result["complete"] is False
    assert any(
        f["id"].endswith("addon-state.json") for f in result["failed"]
    ), "metadado corrompido aborta o switch (viraria perda após reconfirm)"
    assert vault.verify_sentinel(old_key), "sentinela antiga intacta"


def _seed_admin_hash(password: bytes = b"testpw") -> str:
    """Hash admin no .env do sandbox (prova bcrypt do ciclo v3 §5.2)."""
    import bcrypt

    from pwm.config import get_settings

    ENV_FILE = cli.ENV_FILE  # conftest redireciona o mesmo Path
    hashed = bcrypt.hashpw(password, bcrypt.gensalt()).decode()
    ENV_FILE.write_text(f"ADMIN_PASSWORD_HASH={hashed}\n")
    get_settings.cache_clear()
    return hashed


def test_change_master_password_cli_gains_gate_and_keeps_cycle(
    app_env, monkeypatch
):
    """F6.5 no CLI: comando toca DB cifrado (gate corrige o crash
    DatabaseLockedError) e o ciclo v2 mantém perfis/selo desbloqueados.

    Plano change-master-password-cycle: o CLI agora é um saga — backup
    forçado de personas+scripts, código de autorização split (A+B digitado)
    e teste de força da nova senha. v3 §5: a mestra ATUAL vem PRIMEIRO
    (sem hash admin no sandbox, o prompt de admin não aparece)."""
    from pwm import profiles_io
    from pwm.config import PROFILES_DIR

    _cipher_db()  # vault + sentinel sob MASTER; DB cipher sem chave na RAM
    _seed_profile_dirs()
    contents = _seal_targets(app_env)
    meta.seal_all(_key())

    monkeypatch.setenv("PWM_INIT_MASTER_PASSWORD", MASTER)
    monkeypatch.setattr(
        profiles_io, "running_profile_dirs", lambda: frozenset()
    )  # host desta máquina tem firefoxpwa reais em /proc (scan ilude o sandbox)
    # Código de autorização determinístico: metade A = 28×'a', B = 28×'b'.
    monkeypatch.setattr("secrets.token_hex", lambda n: "a" * 28 + "b" * 28)

    result = runner.invoke(
        cli.app, ["vault", "change-master-password"],
        input=f"{MASTER}\n{'a' * 28}{'b' * 28}\n{NEW}\n{NEW}\n",
    )
    assert result.exit_code == 0, result.output
    assert "metade A do código de autorização" in result.output
    assert "metade B do código de autorização" in result.output
    assert "Senha mestra (atual)" in result.output

    new_key = vault.derive_vault_key(NEW.encode())
    assert vault.verify_sentinel(new_key)
    assert not vault.verify_sentinel(_key(MASTER)), "sentinela trocou"
    # ciclo v2 (sem re-encrypt): perfis seguem desbloqueados, selo segue
    # plaintext (o lock normal re-sela com a chave nova depois).
    assert (PROFILES_DIR / "mgr1").is_dir(), "perfil segue desbloqueado"
    assert not _aes(PROFILES_DIR / "mgr1").exists()
    for plain in contents:
        assert plain.is_file() and not _aes(plain).exists()


def test_change_master_password_cli_blocks_in_use_profiles(
    app_env, monkeypatch
):
    """Precondição do chamador: perfil em uso bloqueia a troca no CLI
    (o switch pwm-level não toca perfis no ciclo v2 — recusa é na entrada)."""
    from pwm import profiles_io

    _cipher_db()
    _seed_profile_dirs()

    monkeypatch.setenv("PWM_INIT_MASTER_PASSWORD", MASTER)
    monkeypatch.setattr(
        profiles_io, "running_profile_dirs",
        lambda: frozenset({profiles_io.REAL_PROFILES_DIR / "real1"}),
    )
    result = runner.invoke(
        cli.app, ["vault", "change-master-password"],
        input=f"{'a' * 28}{'b' * 28}\n{MASTER}\n",
    )
    assert result.exit_code == 1, result.output
    assert "profiles_in_use" in result.output
    assert vault.verify_sentinel(_key(MASTER)), "sentinela intacta"


def test_change_master_password_cli_blocks_encrypted_profiles(
    app_env, monkeypatch
):
    """D1: com qualquer `.aes` de perfil presente, o CLI recusa a troca —
    nem iniciar, nem retomar (recuperação = backup pré-troca)."""
    from pwm import profiles_io
    from pwm.config import PROFILES_DIR

    _cipher_db()
    _seed_profile_dirs()
    (PROFILES_DIR / "p1.aes").write_bytes(b"perfil selado")

    monkeypatch.setenv("PWM_INIT_MASTER_PASSWORD", MASTER)
    monkeypatch.setattr(
        profiles_io, "running_profile_dirs", lambda: frozenset()
    )
    monkeypatch.setattr("secrets.token_hex", lambda n: "a" * 28 + "b" * 28)
    result = runner.invoke(
        cli.app, ["vault", "change-master-password"],
        input=f"{'a' * 28}{'b' * 28}\n{MASTER}\n",
    )
    assert result.exit_code == 1, result.output
    assert "encrypted_profiles" in result.output
    assert "não confere" not in result.output  # aborta ANTES do prompt de senha
    assert vault.verify_sentinel(_key(MASTER)), "sentinela intacta"


# ------------------------------------------------------------------ ciclo v3 (duas senhas)


def _change_password_cli(monkeypatch, inputs: str):
    """Invocação padrão do comando no sandbox: gate via env, perfis livres
    e código de autorização determinístico (metade A = 'a'*28, B = 'b'*28)."""
    from pwm import profiles_io

    monkeypatch.setenv("PWM_INIT_MASTER_PASSWORD", MASTER)
    monkeypatch.setattr(profiles_io, "running_profile_dirs", lambda: frozenset())
    monkeypatch.setattr("secrets.token_hex", lambda n: "a" * 28 + "b" * 28)
    return runner.invoke(cli.app, ["vault", "change-master-password"], input=inputs)


def test_change_master_password_cli_replicated_changes_both(app_env, monkeypatch):
    """v3 §5: o MESMO string prova sentinel E bcrypt = senha única — as
    DUAS trocam com uma senha nova só (decisão D-b do dono)."""
    import bcrypt

    from pwm.config import get_settings

    _cipher_db()
    _seed_profile_dirs()
    old_admin_hash = _seed_admin_hash(MASTER.encode())  # replicada da mestra

    result = _change_password_cli(
        monkeypatch, f"{MASTER}\n{MASTER}\n{'a' * 28}{'b' * 28}\n{NEW}\n{NEW}\n"
    )
    assert result.exit_code == 0, result.output
    assert "AS DUAS" in result.output

    new_key = vault.derive_vault_key(NEW.encode())
    assert vault.verify_sentinel(new_key), "mestra trocada"
    assert not vault.verify_sentinel(_key(MASTER))
    new_admin_hash = get_settings().admin_password_hash
    assert new_admin_hash != old_admin_hash, "admin re-hashed"
    assert bcrypt.checkpw(NEW.encode(), new_admin_hash.encode())
    assert not bcrypt.checkpw(MASTER.encode(), new_admin_hash.encode())


def test_change_master_password_cli_divergent_master_only(app_env, monkeypatch):
    """v3 §5: senhas divergentes + opção 1 = SÓ a mestra (saga completo);
    o hash do admin permanece o mesmo."""
    from pwm.config import get_settings

    _cipher_db()
    _seed_profile_dirs()
    ADMIN = "senha-admin-distinta"
    old_admin_hash = _seed_admin_hash(ADMIN.encode())

    result = _change_password_cli(
        monkeypatch,
        f"{MASTER}\n{ADMIN}\n1\n{'a' * 28}{'b' * 28}\n{NEW}\n{NEW}\n",
    )
    assert result.exit_code == 0, result.output
    assert vault.verify_sentinel(vault.derive_vault_key(NEW.encode()))
    assert get_settings().admin_password_hash == old_admin_hash, (
        "admin intocado (só a mestra trocou)"
    )


def test_change_master_password_cli_admin_only(app_env, monkeypatch):
    """v3 §5/D-c: opção 2 = SÓ a admin — re-hash instantâneo, SEM saga de
    backup; sentinel e cofre intactos; sessões continuam válidas."""
    import bcrypt

    from pwm.config import get_settings

    _cipher_db()
    _seed_profile_dirs()
    ADMIN = "senha-admin-distinta"
    _seed_admin_hash(ADMIN.encode())
    NEW_ADMIN = "n0va-adm1n-2026"

    result = _change_password_cli(
        monkeypatch, f"{MASTER}\n{ADMIN}\n2\n{NEW_ADMIN}\n{NEW_ADMIN}\n"
    )
    assert result.exit_code == 0, result.output
    assert "só a senha de administrador mudou" in result.output
    assert "backup forçado" not in result.output, "admin-only sem saga (D-c)"

    new_admin_hash = get_settings().admin_password_hash
    assert bcrypt.checkpw(NEW_ADMIN.encode(), new_admin_hash.encode())
    assert not bcrypt.checkpw(ADMIN.encode(), new_admin_hash.encode())
    assert vault.verify_sentinel(_key(MASTER)), "sentinela/cofre intactos"


def test_change_master_password_cli_divergent_both(app_env, monkeypatch):
    """v3 §5: opção 3 = ambas com senhas novas DISTINTAS — admin primeiro
    (re-hash), depois a mestra (saga + run_password_switch)."""
    import bcrypt

    from pwm.config import get_settings

    _cipher_db()
    _seed_profile_dirs()
    ADMIN = "senha-admin-distinta"
    _seed_admin_hash(ADMIN.encode())
    NEW_ADMIN = "n0va-adm1n-2026"

    result = _change_password_cli(
        monkeypatch,
        f"{MASTER}\n{ADMIN}\n3\n{'a' * 28}{'b' * 28}\n"
        f"{NEW_ADMIN}\n{NEW_ADMIN}\n{NEW}\n{NEW}\n",
    )
    assert result.exit_code == 0, result.output

    assert vault.verify_sentinel(vault.derive_vault_key(NEW.encode()))
    assert bcrypt.checkpw(
        NEW_ADMIN.encode(), get_settings().admin_password_hash.encode()
    ), "admin trocado com a senha própria"


# ------------------------------------------------------------------ T-gate CLI (D10)


def test_gate_unseals_on_entry_and_reseals_on_exit(app_env, monkeypatch):
    from pwm.config import DATA_DIR

    key = _cipher_db()
    _seal_targets(app_env)
    meta.seal_all(key)
    assert meta.sealed_any()

    monkeypatch.setenv("PWM_INIT_MASTER_PASSWORD", MASTER)
    result = runner.invoke(cli.app, ["db", "backup"])
    assert result.exit_code == 0, result.output

    # janela do processo: plaintext; chave e conjunto retidos no gate
    assert (DATA_DIR / "addon-state.json").exists()
    assert cli._gate_vault_key == key
    assert len(cli._gate_unsealed) >= 1

    # fim do processo (atexit): re-selo do conjunto deselado (I7)
    cli._gate_seal_exit()
    assert meta.sealed_any(), "CLI devolve o disco ao estado de selo"
    assert not (DATA_DIR / "addon-state.json").exists()
    assert _aes(DATA_DIR / "addon-state.json").exists()


def test_gate_without_key_leaves_disk_sealed(app_env, monkeypatch):
    _cipher_db()
    _seal_targets(app_env)
    meta.seal_all(vault.derive_vault_key(MASTER.encode()))

    monkeypatch.delenv("PWM_INIT_MASTER_PASSWORD", raising=False)
    result = runner.invoke(cli.app, ["db", "verify-integrity"])
    assert result.exit_code == 0, result.output
    assert meta.sealed_any(), "FS-mode: sem chave → sem unseal"
    assert cli._gate_vault_key is None


def test_gate_wrong_env_password_falls_back_honestly(app_env, monkeypatch):
    _cipher_db()
    _seal_targets(app_env)
    meta.seal_all(vault.derive_vault_key(MASTER.encode()))
    monkeypatch.setenv("PWM_INIT_MASTER_PASSWORD", "senha-errada")

    result = runner.invoke(cli.app, ["db", "verify-integrity"])
    assert result.exit_code == 0, "env errado não derruba o comando (FS fallback)"
    assert meta.sealed_any(), "sem prova de chave → disco permanece selado"
    assert cli._gate_vault_key is None


# ------------------------------------------------------------------ T-gate CLI: vault export


def test_vault_export_refuses_when_sealed_without_key(app_env, tmp_path, monkeypatch):
    _cipher_db()
    _seal_targets(app_env)
    meta.seal_all(vault.derive_vault_key(MASTER.encode()))

    monkeypatch.delenv("PWM_INIT_MASTER_PASSWORD", raising=False)
    result = runner.invoke(cli.app, ["vault", "export", str(tmp_path / "b.tar.gz")])
    assert result.exit_code == 1, result.output
    assert "Metadados selados" in result.output
    assert not (tmp_path / "b.tar.gz").exists()


def test_vault_export_with_env_has_envelopes_scripts_and_reseals(
    app_env, tmp_path, monkeypatch
):
    from pwm.config import DATA_DIR

    init_db()
    key = _key()
    db.set_database_key(db.derive_db_key(key))
    db.migrate_db_to_cipher(key)
    from pwm.scripts import create_script

    create_script("Meu script", "", [{"key": "a.b", "value": True}])
    db.clear_database_key()

    _seal_targets(app_env)
    meta.seal_all(_key())

    monkeypatch.setenv("PWM_INIT_MASTER_PASSWORD", MASTER)
    result = runner.invoke(cli.app, ["vault", "export", str(tmp_path / "b.tar.gz")])
    assert result.exit_code == 0, result.output

    with tarfile.open(tmp_path / "b.tar.gz") as tar:
        names = tar.getnames()
    assert "addons/ub.json" in names, "envelope vai em claro no bundle (R1)"
    assert "scripts.json" in names, "scripts não caem no skip silencioso (D12)"

    cli._gate_seal_exit()
    assert _aes(DATA_DIR / "addon-envelopes" / "ub.json").exists(), "re-selo (I7)"
    assert not (DATA_DIR / "addon-envelopes" / "ub.json").exists()


# ------------------------------------------------------------------ T-import-order (D12)


def _bundle_with_members(tmp_path, scripts: dict | None = None) -> Path:
    """Bundle com vault.json do cofre corrente + envelope `addons/ub.json`."""
    bundle = tmp_path / "b.tar.gz"
    vault_json = vault._vault_path()
    with tarfile.open(bundle, "w:gz") as tar:
        if vault_json.exists():
            info = tarfile.TarInfo("vault.json")
            blob = vault_json.read_bytes()
            info.size = len(blob)
            tar.addfile(info, io.BytesIO(blob))
        payload = json.dumps({"imported": True}).encode()
        info = tarfile.TarInfo("addons/ub.json")
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))
        if scripts is not None:
            payload = json.dumps(scripts).encode()
            info = tarfile.TarInfo("scripts.json")
            info.size = len(payload)
            tar.addfile(info, io.BytesIO(payload))
    return bundle


SCRIPTS_PAYLOAD = {
    "format": "pwm-scripts",
    "version": 1,
    "scripts": [
        {
            "id": "abcd1234ef56",
            "title": "Importado",
            "description": "",
            "prefs": [{"key": "x.y", "value": 1}],
            "sort_order": 0,
        }
    ],
}


def test_vault_import_lands_envelope_in_seal_inventory(app_env, tmp_path, monkeypatch):
    """D12: extração de envelope vai para `addon-envelopes/` (SEALABLE) — o
    gate deselou antes; o plaintext importado é re-selado na saída do CLI."""
    from pwm.config import DATA_DIR

    key = _cipher_db()
    env_dir = DATA_DIR / "addon-envelopes"
    env_dir.mkdir(parents=True, exist_ok=True)
    (env_dir / "ub.json").write_text(json.dumps({"antigo": True}))
    meta.seal_all(key)

    bundle = _bundle_with_members(tmp_path)

    monkeypatch.setenv("PWM_INIT_MASTER_PASSWORD", MASTER)
    result = runner.invoke(cli.app, ["vault", "import", str(bundle)])
    assert result.exit_code == 0, result.output

    imported = json.loads((env_dir / "ub.json").read_text())
    assert imported == {"imported": True}, "importado prevalece (sem clobber D4)"
    assert not (DATA_DIR / "addons").exists(), "envelope não cai em palco solto"

    # fim do processo: o envelope IMPORTADO é re-selado com a mesma chave
    cli._gate_seal_exit()
    meta.unseal_all(key)
    assert json.loads((env_dir / "ub.json").read_text()) == {"imported": True}


def test_vault_import_scripts_reach_cipher_db(app_env, tmp_path, monkeypatch):
    from pwm.db import get_connection

    _cipher_db()
    bundle = _bundle_with_members(tmp_path, scripts=SCRIPTS_PAYLOAD)

    monkeypatch.setenv("PWM_INIT_MASTER_PASSWORD", MASTER)
    result = runner.invoke(cli.app, ["vault", "import", str(bundle)])
    assert result.exit_code == 0, result.output

    db.set_database_key(db.derive_db_key(_key()))
    with get_connection() as conn:
        rows = conn.execute("SELECT id FROM scripts").fetchall()
    assert {"abcd1234ef56"} <= {r["id"] for r in rows}, "scripts.json entra no DB (D12)"


async def test_restore_backup_refuses_when_local_seal_not_openable(
    client, api_env, tmp_path
):
    """D12: chave postada não abre o selo local → 409 genérico (R2); nada é
    extraído por cima do selo."""
    from pwm.config import DATA_DIR

    local_key = _vault_sentinel(_key("local"))
    init_db()
    env_dir = DATA_DIR / "addon-envelopes"
    env_dir.mkdir(parents=True, exist_ok=True)
    (env_dir / "ub.json").write_text("{}")
    meta.seal_all(local_key)

    # sessão (JWT) — o restore-backup roda pré-unlock
    assert (
        await client.post("/api/auth/login", json={"password": "testpw"})
    ).status_code == 200

    bundle = tmp_path / "b.tar.gz"
    with tarfile.open(bundle, "w:gz") as tar:
        payload = json.dumps({"import": 1}).encode()
        info = tarfile.TarInfo("addons/ub.json")
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))

    resp = await client.post(
        "/api/setup/restore-backup",
        files={
            "bundle": (
                "b.tar.gz",
                io.BytesIO(bundle.read_bytes()),
                "application/x-gzip",
            ),
        },
        data={"aes_key_b64": base64.b64encode(_key("bundle")).decode()},
    )
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["message"] == "salt ou senha mestra incorreta ou ausente"
    assert _aes(env_dir / "ub.json").exists(), "selo local intacto"
    assert not (env_dir / "ub.json").exists()


# ------------------------------------------------------------------ D6: labels fora do log


def test_scripts_mutate_log_does_not_leak_site_name(app_env, caplog, monkeypatch):
    import logging

    from pwm import profiles_io, scripts

    init_db()
    add_site("site-ulid-1", name="Site Secreto")
    from pwm.db import get_connection

    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id = 'p1'")
    target_dir = profiles_io.REAL_PROFILES_DIR / "p1"
    target_dir.mkdir(parents=True, exist_ok=True)

    def boom(path, prefs):
        raise OSError("falha simulada")

    monkeypatch.setattr(scripts, "set_prefs", boom)
    script = {
        "id": "x",
        "title": "T",
        "prefs": [{"key": "a.b", "value": 1}],
        "sort_order": 0,
    }
    with caplog.at_level(logging.WARNING, logger="pwm.scripts"):
        scripts._mutate(script, ["site-ulid-1"], False, add=True)

    messages = [r.getMessage() for r in caplog.records]
    assert messages, "warning registrado"
    assert all("Site Secreto" not in m for m in messages), (
        "nome de site fora do log (D6)"
    )


def test_addons_launch_log_does_not_leak_url(app_env, caplog, monkeypatch):
    import logging
    import subprocess

    from pwm import addons

    class FakeCompleted:
        returncode = 0
        stderr = ""
        stdout = ""

    monkeypatch.setattr("shutil.which", lambda p: "/fake/firefoxpwa")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: FakeCompleted())

    with caplog.at_level(logging.INFO, logger="pwm.addons"):
        launched = addons._spawn_launch(
            "site-ulid-1", "https://site-secreto.example/xpi"
        )

    assert launched is True
    messages = [r.getMessage() for r in caplog.records]
    assert messages
    assert all("site-secreto" not in m for m in messages), "url fora do log (D6)"
