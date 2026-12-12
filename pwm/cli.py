import atexit
import functools
import os
import sys
from pathlib import Path

import typer
from rich.console import Console

from pwm import firefoxpwa
from pwm.cli_i18n import (
    bootstrap_argv_lang,
    cli_tr,
    cli_tr_map,
    refresh_lang,
    set_cli_lang,
)
from pwm.config import ENV_FILE, ensure_directories, get_settings
from pwm.crypto import decrypt_profile, encrypt_profile
from pwm.db import initialize_db
from pwm.errors import PwmError
from pwm.logging_config import get_logger, setup_logging
from pwm.recovery import run_full_scan

bootstrap_argv_lang()
app = typer.Typer(help=cli_tr("cli.app.help"), no_args_is_help=True)
console = Console()


_MAINTENANCE_HINT_KEYS = {
    "active": "cli.maintenance.active",
    "interrupted": "cli.maintenance.interrupted",
    "failed": "cli.maintenance.failed",
}


def _print_error(exc: Exception, *, prefix_key: str | None = None) -> None:
    prefix = f"{cli_tr(prefix_key)}: " if prefix_key else ""
    if isinstance(exc, PwmError):
        if exc.code == "maintenance.blocked":
            state = getattr(exc, "state", "")
            key = _MAINTENANCE_HINT_KEYS.get(state, "cli.maintenance.pending")
            message = cli_tr(key)
        elif exc.code == "maintenance.locked":
            message = cli_tr_map("cli.maintenance.locked", exc.params)
        else:
            message = cli_tr_map(exc.code, exc.params)
    else:
        get_logger("cli").exception("untranslated CLI error", exc_info=exc)
        message = cli_tr("cli.error.unexpected")
    console.print(f"[red]⛔ {prefix}{message}[/]")


def _guard_mutation(fn):
    """Bloqueia comandos mutantes durante lock/marker de manutenção (v4)."""

    @functools.wraps(fn)
    def _wrapped(*args, **kwargs):
        from pwm import maintenance

        try:
            maintenance.guard_mutation()
        except (maintenance.MaintenanceBlocked, maintenance.MaintenanceLocked) as e:
            _print_error(e)
            raise typer.Exit(1) from e
        return fn(*args, **kwargs)

    return _wrapped

# Contorno documentado para caixas sem o runtime. VIVE só no ambiente do
# processo (Environment= da unit) — NUNCA no .env: Settings é extra="forbid"
# e qualquer chave desconhecida ali derruba o boot (RP-10 / docs).
SKIP_DEP_ENV = "PWM_SKIP_DEP_FIREFOXPWA"
FIREFOXPWA_INSTALL_URL = "https://pwasforfirefox.filips.si/installation"


def _ensure_db_key(*, seal: bool = True) -> None:
    """Gate do banco cifrado (Fase 2/mestre, §F2.3): comandos que tocam DB.

    DB plaintext ou chave já na RAM: no-op. DB cipher sem chave, três fontes:
    `PWM_INIT_MASTER_PASSWORD` (não interativo — installer/chaos), prompt
    (TTY) ou, em boot sem TTY e sem env, NO-OP silencioso — os comandos
    desenham a queda honesta (FS-mode) via `DatabaseLockedError`.

    Selo dos metadados (v3/D10): com a chave carregada e confirmada, o gate
    desela o inventário (`meta.unseal_all`) e registra `atexit` o RE-SELO
    exatamente do conjunto deselado — o CLI devolve o disco ao estado de
    selo encontrado na entrada (I7), janela plaintext = vida do processo.
    Saída do selo só no log (stdout é contrato JSON de recovery/sync).
    `seal=False` (`change-master-password`, D9): gate puro, sem efeitos de
    selo — quem desela/re-sela é o próprio `run_password_switch`.
    """
    from pwm import db

    if not db.db_file_encrypted() or db.get_database_key() is not None:
        return
    pwd = os.environ.get("PWM_INIT_MASTER_PASSWORD")
    if pwd is None and sys.stdin.isatty():
        pwd = typer.prompt("Master password (encrypted database)", hide_input=True)
    if pwd is None:
        return  # FS-mode: workflow do comando decide (ex.: ExecStartPre)

    # DERIVAÇÃO SOMENTE-LEITURA: `derive_vault_key` criaria um vault novo
    # aqui (0 `.aes` passa no guard D2) — reinstaurando salt sob DB câmara
    # cifrada/junk = perda de dados silenciosa. Cofre ausente → queda honesta.
    import base64

    from pwm import vault as _vault_mod
    from pwm.crypto import derive_key

    vault = _vault_mod.load_vault()
    if vault is None:
        from pwm.logging_config import get_logger

        get_logger("cli").warning("encrypted DB without vault.json — command continues in FS-mode/corruption")
        return
    key = derive_key(
        pwd.encode(),
        base64.b64decode(vault["salt_b64"]),
        int(vault.get("iterations", 600_000)),
    )
    from pwm import db as _db_mod

    db_key = _db_mod.derive_db_key(key)
    try:
        _db_mod.set_database_key(db_key)
        with _db_mod.get_connection():
            pass
    except Exception as e:
        _db_mod.clear_database_key()
        if os.environ.get("PWM_INIT_MASTER_PASSWORD"):
            # Fonte não interativa (installer/chaos/boot-like): NÃO mata o
            # comando — a conexão real devolve o erro por cima, e comandos
            # FS-mode detectam impossibilidade em vez de abortar às cegas.
            from pwm.logging_config import get_logger

            get_logger("cli").warning("env master password does not open the DB: %s", e)
            return
        _print_error(e)
        raise typer.Exit(1) from e
    # NOTA: sem print no stdout — comandos JSON-providers (recovery/sync)
    # não podem ter linhas antes do JSON; sinal vai ao log rotativo.
    from pwm.logging_config import get_logger

    get_logger("cli").info("db_key carregada na RAM da sessão do comando")

    _gate_seal_start(key, seal=seal)


# ---------------------------------------------------------------------------
# Selo dos metadados no ciclo do processo CLI (v3/D10 + I7): a vault key
# fica na RAM até a saída; o atexit re-sela só o conjunto que este processo
# deselou — plaintext na entrada = sessão ativa do adapter = CLI não toca
# no selo. `change-master-password` (D9/I7) NÃO registra re-selo: a fase
# reencrypt do switch sela com a chave NOVA (re-selo com a antiga seria
# inconsistente com o sentinel pós-reconfirm).
# ---------------------------------------------------------------------------

_gate_vault_key: bytes | None = None
_gate_unsealed: set[Path] = set()


def _gate_seal_start(key: bytes, *, seal: bool = True) -> None:
    global _gate_vault_key, _gate_unsealed

    from pwm.logging_config import get_logger

    logger = get_logger("cli")
    _gate_vault_key = key
    _gate_unsealed = set()
    if not seal:
        return
    try:
        from pwm import meta

        report = meta.unseal_all(key)
    except Exception as e:  # noqa: BLE001 — falha de selo não derruba o comando
        logger.warning("unseal dos metadados (v3) falhou: %s", e)
        return
    _gate_unsealed = {Path(p) for p in report["sealed"]}
    for f in report["failed"]:
        logger.warning("unseal de metadado falhou: %s: %s", f["id"], f["error"])
    if _gate_unsealed:
        atexit.register(_gate_seal_exit)


def _gate_seal_exit() -> None:
    if _gate_vault_key is None or not _gate_unsealed:
        return
    try:
        from pwm import meta

        meta.seal_all(_gate_vault_key, only=_gate_unsealed)
    except Exception as e:  # noqa: BLE001 — saída do CLI não pode falhar feio
        from pwm.logging_config import get_logger

        get_logger("cli").warning("re-selo dos metadados na saída falhou: %s", e)


@app.callback()
def _cli_main(
    log_level: str = typer.Option(
        None,
        "--log-level",
        envvar="PWM_LOG_LEVEL",
        help=cli_tr("cli.option.log_level.help"),
    ),
    lang: str = typer.Option(
        None,
        "--lang",
        help=cli_tr("cli.option.lang.help"),
    ),
):
    """PWA Manager v2."""
    refresh_lang()
    set_cli_lang(lang)
    setup_logging(log_level)


@app.command()
@_guard_mutation
def init():
    """Inicializa estrutura, DB e gera hash admin se não existir.

    Guard do plano v1 (§4.1/D1): avalia o estado cripto do diretório de
    dados ANTES de tocar qualquer coisa (dirs/DB/`.env`). Com `.aes` e
    vault.json / key-sentinel.aes / .env ausentes, levanta bloqueio
    absoluto listando TODAS as peças + solução — gerar salt novo sob
    `.aes` órfãos = perda de dados irreversível. `.env` ausente em TTY
    (cripto íntegra) é bootstrapped com prompt abaixo, não aborta.
    """
    from pwm.vault import archived_profiles, load_vault, sentinel_exists

    aes = archived_profiles()
    vault_ok = load_vault() is not None
    sentinel_ok = sentinel_exists()
    settings = get_settings()
    env_ok = bool(settings.admin_password_hash)

    if aes and not (vault_ok and sentinel_ok and env_ok):
        crypto_ok = vault_ok and sentinel_ok
        if not crypto_ok or not sys.stdin.isatty():
            # Abort: report the status of ALL THREE restore pieces at once
            # and the solution for each missing one (zero knowledge).
            console.print(f"[red]{cli_tr('cli.init.locked', count=len(aes))}[/]")
            console.print(
                cli_tr(
                    "cli.init.restore_state",
                    vault=cli_tr(
                        "cli.init.present" if vault_ok else "cli.init.missing"
                    ),
                    sentinel=cli_tr(
                        "cli.init.present" if sentinel_ok else "cli.init.missing"
                    ),
                    env=cli_tr(
                        "cli.init.present_admin"
                        if env_ok
                        else "cli.init.missing_admin"
                    ),
                )
            )
            console.print(f"[red]{cli_tr('cli.init.solution')}[/]")
            if not crypto_ok:
                console.print(f"[red]{cli_tr('cli.init.solution.crypto')}[/]")
            if not env_ok:
                console.print(f"[red]{cli_tr('cli.init.solution.env')}[/]")
            console.print(f"[red]{cli_tr('cli.init.solution.restart')}[/]")
            raise typer.Exit(1)
        # Interactive + crypto intact: the missing .env is bootstrapped below.

    if aes:
        console.print(f"[yellow]{cli_tr('cli.init.encrypted_warning')}[/]")

    # Web-first-run (plano web-first-run, Fase A2): o instalador fresh roda
    # com PWM_INIT_STRUCTURE_ONLY=1 — só a estrutura base, sem senha nenhuma
    # (zero prompts, sem vault, sem DB, sem hash). Os guards ACIMA continuam
    # obrigatórios: `.aes` com estado incompleto aborta igual. O onboarding
    # web cria cofre/hash/DB no primeiro acesso; em TTY sem a env, o
    # comportamento humano explícito abaixo permanece.
    if os.environ.get("PWM_INIT_STRUCTURE_ONLY") == "1":
        ensure_directories()
        if env_ok:
            console.print(cli_tr("cli.init.structure_only"))
        else:
            console.print(cli_tr("cli.init.structure_only_first_run"))
        return

    ensure_directories()

    # Fase 2 (mestre): instalação NOVA pede senha mestra e cria o DB JÁ CIFRADO
    # (vault.json + SQLCipher). Com vault/cofre restaurado: o DB existente
    # (cifrado pelo backup ou plaintext legado) abre/migra pós-unlock.
    # `PWM_INIT_MASTER_PASSWORD` é a fuga do modo não interativo (installer):
    # usada UMA vez na criação do cofre e jamais logada.
    if not vault_ok and not aes:
        from pwm import db
        from pwm.vault import derive_vault_key

        master_env = os.environ.get("PWM_INIT_MASTER_PASSWORD")
        if master_env:
            master = master_env.encode()
        else:
            master = typer.prompt(
                cli_tr("cli.init.prompt.master_password"),
                hide_input=True,
                confirmation_prompt=True,
            ).encode()
        vault_key = derive_vault_key(master)
        db.set_database_key(db.derive_db_key(vault_key))
        try:
            initialize_db()
        finally:
            db.clear_database_key()
        console.print(f"[green]{cli_tr('cli.init.vault_created')}[/]")
    else:
        try:
            initialize_db()
        except Exception:  # noqa: BLE001, S110 — SQLCipher é sempre cifrada em repouso; o unlock abre depois (esperado, não loga)
            pass

    if not settings.admin_password_hash:
        console.print(f"[yellow]{cli_tr('cli.init.admin_hash_missing')}[/]")
        pwd = typer.prompt(
            cli_tr("cli.init.prompt.admin_password"),
            hide_input=True,
            confirmation_prompt=True,
        )
        from pwm.config import overwrite_admin_hash

        try:
            overwrite_admin_hash(pwd)
        except ValueError as e:
            console.print(f"[red]{cli_tr('cli.init.password_too_long')}[/]")
            raise typer.Exit(1) from e
        console.print(f"[green]{cli_tr('cli.init.hash_saved')}[/]")
    else:
        console.print(f"[green]{cli_tr('cli.init.env_found')}[/]")

    # Hash bcrypt é alvo de brute-force offline: restrito ao dono,
    # inclusive em .env pré-existentes com permissão frouxa
    os.chmod(ENV_FILE, 0o600)


@app.command(name="crypto-test")
def crypto_test():
    """Valida ciclo completo de criptografia em memória."""
    test_data = b"PWMv2 Foundation Test Data"
    test_pass = b"test-password-123"
    test_file = Path("/tmp/pwm-test.aes")

    try:
        encrypt_profile(test_data, test_pass, test_file)
        decrypted = decrypt_profile(test_file, test_pass)
        assert decrypted == test_data
        console.print(f"[green]{cli_tr('cli.crypto.ok')}[/]")
    except Exception as e:  # noqa: BLE001 — comando de diagnóstico deve reportar qualquer falha
        console.print(f"[red]{cli_tr('cli.crypto.failed', error=e)}[/]")
        raise typer.Exit(1)
    finally:
        if test_file.exists():
            test_file.unlink()


@app.command(name="deps-check")
def deps_check():
    """Verifica dependências externas obrigatórias (runtime firefoxpwa).

    Duas travas, ambas com exit 1 (FG-D1 e ES-D7):

    - **stores externos do host**: imprime os 4 caminhos resolvidos e recusa
      o boot enquanto o host não estiver autorizado — `PWM_EXTERNAL_HOME`
      declarado ou `PWM_HOST_STORES=1` na `Environment=` da unit;
    - **binário `firefoxpwa` no PATH**: sem ele o manager sobe, mas
      Sync/Apply viram no-op silencioso (`PWM_SKIP_DEP_FIREFOXPWA=1`).
    """
    from pwm import external

    st = external.status()
    for name, info in st["stores"].items():
        mark = "✓" if info["writable"] else "✗"
        console.print(
            cli_tr("cli.deps.store", mark=mark, name=name, path=info["path"])
        )
    if not st["authorized"]:
        console.print(f"[red]{cli_tr('cli.deps.not_authorized')}[/]")
        console.print(
            cli_tr(
                "cli.deps.option_a",
                env=external.EXTERNAL_HOME_ENV,
            )
        )
        console.print(
            cli_tr(
                "cli.deps.option_b",
                env=external.HOST_STORES_ENV,
            )
        )
        raise typer.Exit(1)
    console.print(f"[green]{cli_tr('cli.deps.authorized')}[/]")

    if os.environ.get(SKIP_DEP_ENV) == "1":
        console.print(
            f"[yellow]{cli_tr('cli.deps.skipped', env=SKIP_DEP_ENV)}[/]"
        )
        return

    if firefoxpwa.cli_path() is None:
        console.print(f"[red]{cli_tr('cli.deps.firefoxpwa_missing')}[/]")
        console.print(
            cli_tr("cli.deps.install", url=FIREFOXPWA_INSTALL_URL)
        )
        console.print(cli_tr("cli.deps.workaround", env=SKIP_DEP_ENV))
        raise typer.Exit(1)

    # config.json ausente NÃO bloqueia: é criado no 1º uso do firefoxpwa
    if firefoxpwa.find_config_path() is None:
        console.print(f"[yellow]{cli_tr('cli.deps.config_missing')}[/]")
    console.print(f"[green]{cli_tr('cli.deps.firefoxpwa_ok')}[/]")


# ----------------------------------------------------------- systemd service ---

service_app = typer.Typer(help="Serviço systemd --user")
app.add_typer(service_app, name="service")


@service_app.command("enable")
def service_enable():
    """Garante o serviço habilitado em default.target e ativo (idempotente).

    Roda `daemon-reload` antes de checar: em home criptografado (ecryptfs) o
    `systemd --user` pode iniciar antes do mount e só passa a enxergar
    `~/.config/systemd/user` depois de um reload (docs/plans/enable-on-boot.md).
    """
    from pwm.service import ServiceError, ensure, log_to_journal

    try:
        result = ensure()
    except ServiceError as exc:
        console.print(f"[red]✗ {exc}[/]")
        raise typer.Exit(1)

    console.print(
        f"[green]{cli_tr('cli.service.enabled', value=result.enabled, now=cli_tr('cli.service.now') if result.enabled_now else '')}[/]"
    )
    console.print(
        f"[green]{cli_tr('cli.service.active', value=result.active, now=cli_tr('cli.service.started_now') if result.started_now else '')}[/]"
    )
    console.print(cli_tr("cli.service.wanted_by", value=result.wanted_by))
    console.print(cli_tr("cli.service.linger", value=result.linger))
    log_to_journal(
        f"pwa-manager: enabled={result.enabled} active={result.active} "
        f"wanted_by={result.wanted_by} linger={result.linger}"
    )


@app.command()
@_guard_mutation
def recovery(
    full_scan: bool = typer.Option(False, "--full-scan"),
    strict: bool = typer.Option(
        False,
        "--strict",
        help=cli_tr("cli.option.recovery.strict.help"),
    ),
):
    """Executa verificação de integridade e reconciliação.

    Fase 2: gate com queda GRACIOSA — em TTY pede a senha; em boot (sem TTY,
    sem env) segue silencioso e o manifesto sai FS-mode honesto.
    """
    _ensure_db_key()
    if full_scan:
        manifest = run_full_scan(strict=strict)
        console.print_json(data=manifest)
    else:
        console.print(cli_tr("cli.recovery.use_full_scan"))


# ------------------------------------------------------------------
# Fase 5: Resilience — db / lock timeout / resolve offline
# ------------------------------------------------------------------

db_app = typer.Typer(help="Operações do banco de dados")
app.add_typer(db_app, name="db")


@db_app.command("verify-integrity")
def db_verify_integrity():
    """PRAGMA quick_check + foreign_key_check + schema version.

    Fase 2 (FS-mode): DB cifrado sem chave (ExecStartPre) NÃO é falha —
    a verificação completa roda pós-unlock (adapter/warmup); exit 0 here.
    First-run web (web-first-run-setup): DB inexistente SEM cofre = máquina
    virgem (installer sem senha) — exit 0, o DB nasce no boot/unlock; com
    cofre presente, DB ausente é suspeito (backup incompleto) → exit 1.
    """
    from pwm.db import DB_PATH, db_file_encrypted, get_database_key, verify_integrity

    if not DB_PATH.exists() or DB_PATH.stat().st_size == 0:
        from pwm.vault import load_vault

        if load_vault() is None:
            console.print(f"[yellow]{cli_tr('cli.db.first_run_pending')}[/]")
            return  # exit 0 — ExecStartPre não barra o boot virgem (onboarding)
        # DB ausente COM cofre = estado suspeito: cai no quick_check (exit 1)

    if db_file_encrypted() and get_database_key() is None:
        from pwm.vault import load_vault

        if load_vault() is not None:
            console.print(f"[yellow]{cli_tr('cli.db.encrypted_deferred')}[/]")
            return  # exit 0 — ExecStartPre não deve travar o boot em FS-mode
        # DB "cifrado" SEM cofre = corrupção: cai no quick_check real (exit 1)

    report = verify_integrity()
    console.print_json(data=report)
    if not report["ok"]:
        raise typer.Exit(1)


@db_app.command("backup")
def db_backup(
    dest: Path | None = typer.Option(
        None, "--dest", help=cli_tr("cli.option.db.backup.dest.help")
    ),
):
    """Cópia consistente do DB (sqlite backup API)."""
    _ensure_db_key()
    from pwm.db import backup_db

    path = backup_db(dest)
    console.print(f"[green]✅ {cli_tr('cli.db.backup.created')}[/] {path}")


@db_app.command("rebuild-from-snapshot")
@_guard_mutation
def db_rebuild_from_snapshot(snapshot: Path = typer.Argument(...)):
    """Recria personas/sites/vínculos a partir de um config JSON salvo."""
    _ensure_db_key()
    from pwm.sync import rebuild_db_from_snapshot

    try:
        n = rebuild_db_from_snapshot(snapshot)
    except FileNotFoundError as e:
        console.print(
            f"[red]{cli_tr('cli.db.rebuild.not_found', path=snapshot)}[/]"
        )
        raise typer.Exit(1) from e
    console.print(
        f"[green]✅ {cli_tr('cli.db.rebuild.imported', count=n, snapshot=snapshot)}[/]"
    )


# ------------------------------------------------------------------
# Fase 2: Core Logic
# ------------------------------------------------------------------


profile_app = typer.Typer(help="Operações sobre perfis")
desktop_app = typer.Typer(help="Integração com Desktop Environment")
catalog_app = typer.Typer(help="Catálogo do firefoxpwa (catalog lock reversível)")
script_app = typer.Typer(help="Scripts declarativos (user.js em lote)")
addon_app = typer.Typer(help="Storage de add-ons (v2 Plano A)")
persona_app = typer.Typer(help="Backup portátil de personas (export/import)")
app.add_typer(profile_app, name="profile")
app.add_typer(desktop_app, name="desktop")
app.add_typer(catalog_app, name="catalog")
app.add_typer(script_app, name="script")
app.add_typer(addon_app, name="addon")
app.add_typer(persona_app, name="persona")


@catalog_app.command("status")
def catalog_status():
    """Mostra o caminho do catálogo e se há backup de suspensão."""
    _ensure_db_key()
    from pwm import catalog

    path = catalog.catalog_path()
    bak = catalog.backup_path(path)
    console.print_json(
        data={
            "config": str(path) if path else None,
            "backup": str(bak) if bak and bak.exists() else None,
            "exists": bool(path and path.exists()),
        }
    )


@catalog_app.command("restore")
def catalog_restore():
    """Restaura o catálogo integral do backup (config.json.pwm.bak)."""
    _ensure_db_key()
    from pwm import catalog

    if catalog.restore_catalog():
        console.print(f"[green]✅ {cli_tr('cli.catalog.restored')}[/]")
    else:
        console.print(f"[yellow]{cli_tr('cli.catalog.nothing')}[/]")


@app.command()
@_guard_mutation
def merge(
    output: Path | None = typer.Option(None, "--output", "-o"),
    backup: bool = typer.Option(True, "--backup/--no-backup"),
):
    """Gera config.json ordenado e deduplicado a partir do DB."""
    _ensure_db_key()
    from pwm.config import DATA_DIR
    from pwm.merge import write_config

    out_path = output or (DATA_DIR / "config.complete.json")
    bak_path = DATA_DIR / "config.last_valid.json" if backup else None

    write_config(out_path, bak_path)
    console.print(
        f"[green]✅ {cli_tr('cli.merge.generated', path=out_path)}[/]"
    )


@app.command()
def sync():
    """Executa reconciliação tripartite (read-only)."""
    _ensure_db_key()
    from pwm.sync import run_sync

    report = run_sync()

    if report.requires_resolution:
        console.print(f"[yellow]{cli_tr('cli.sync.anomalies')}[/]")
        for a in report.anomalies:
            # \[ escapado: tipo de anomalia não pode ser confundido com markup
            console.print(f"  • \\[{a['type']}] {a['entity_id']}: {a['details']}")
        console.print(f"\n{cli_tr('cli.sync.resolution_phase')}")
    else:
        console.print(f"[green]✅ {cli_tr('cli.sync.consistent')}[/]")


@app.command()
@_guard_mutation
def lock(
    force: bool = typer.Option(
        False, "--force", help=cli_tr("cli.option.lock.force.help")
    ),
    timeout: float = typer.Option(
        None,
        "--timeout",
        help=cli_tr("cli.option.lock.timeout.help"),
    ),
):
    """Encerra sessão segura: criptografa profiles reais e limpa estado."""
    _ensure_db_key()
    from pwm.effective import lock_all
    from pwm.vault import derive_vault_key

    # v3/D10: o gate já derivou e provou a vault key contra o DB — reuse
    # evita o segundo prompt no banco cifrado (e a chave reuse é estritamente
    # mais segura: é a que o cofre confirma).
    if _gate_vault_key is not None:
        key = _gate_vault_key
    else:
        pwd = typer.prompt(
            cli_tr("cli.prompt.master_password"), hide_input=True
        ).encode()
        key = derive_vault_key(pwd)

    def progress(current: int, total: int, msg: str) -> None:
        console.print(f"[{current + 1}/{total}] {msg}")

    results = lock_all(key, progress_cb=progress, force=force, deadline_seconds=timeout)

    # v3/D5: selo dos metadados no lock CLI — mesmo estado final "locked"
    # da UI (perfis `.aes` + metadados `.aes`).
    from pwm import meta

    seal = meta.seal_all(key)
    console.print(
        cli_tr(
            "cli.lock.seal",
            sealed=len(seal["sealed"]),
            skipped=len(seal["skipped"]),
            failed=len(seal["failed"]),
        )
    )

    if results["failed"]:
        console.print(
            f"[red]{cli_tr('cli.lock.failed', count=len(results['failed']))}[/]"
        )
        for f in results["failed"]:
            console.print(f"  • {f['id']}: {f['error']}")
        raise typer.Exit(1)
    console.print(
        f"[green]{cli_tr('cli.lock.done', count=len(results['encrypted']))}[/]"
    )
    if results["skipped"]:
        console.print(
            f"[yellow]{cli_tr('cli.lock.pending', count=len(results['skipped']))}[/]"
        )


@profile_app.command("edit")
def profile_edit(
    profile_id: str,
    set_values: list[str] = typer.Option(
        None, "--set", help="Pref no formato key=value (replicável)"
    ),
):
    """Edita user.js do perfil com backup e rollback automáticos."""
    _ensure_db_key()
    from pwm.profiles import set_pref

    if not set_values:
        console.print("[red]Nada a fazer: informe --set key=value[/]")
        raise typer.Exit(1)

    for pair in set_values:
        key, _, value = pair.partition("=")
        set_pref(profile_id, key.strip(), value.strip())
        console.print(f"[green]✅ {key.strip()} definido[/]")


# ------------------------------------------------------------------
# Aba Scripts: prefs declarativas em lote (docs/scripts-tab.md)
# ------------------------------------------------------------------


def _coerce_pref_value(raw: str):
    """'true'/'false' -> bool; inteiro -> int; resto -> str."""
    lowered = raw.lower()
    if lowered in ("true", "false"):
        return lowered == "true"
    try:
        return int(raw)
    except ValueError:
        return raw


def _print_batch(result: dict, verb_key: str) -> None:
    console.print(
        f"[green]✅ {cli_tr(f'cli.script.batch.{verb_key}', count=len(result['applied']))}[/]"
    )
    for s in result["skipped"]:
        console.print(f"[yellow]⏸️  {s['id']}: {s['reason']}[/]")
    for f in result["failed"]:
        console.print(f"[red]❌ {f['id']}: {f['error']}[/]")
    t = result.get("template")
    if t is not None:
        if t.get("status") == "ok":
            console.print(
                f"[green]✅ {cli_tr('cli.script.batch.template_ok')}[/]"
            )
        else:
            console.print(
                f"[yellow]{cli_tr('cli.script.batch.template', reason=t.get('reason') or t.get('status'))}[/]"
            )
    if result["failed"]:
        raise typer.Exit(1)


@script_app.command("list")
def script_list():
    """Lista os scripts cadastrados (título, id, nº de prefs)."""
    _ensure_db_key()
    from pwm.scripts import list_scripts

    rows = list_scripts()
    if not rows:
        console.print(f"[yellow]{cli_tr('cli.script.none')}[/]")
        return
    for s in rows:
        console.print(
            f"[cyan]{s['id']}[/] "
            f"{cli_tr('cli.script.row', title=s['title'], count=len(s['prefs']))}"
        )


@script_app.command("show")
def script_show(script_id: str):
    """Detalhe do script + contagem de sites por status."""
    _ensure_db_key()
    from collections import Counter

    from pwm.scripts import get_script, script_status

    script = get_script(script_id)
    if script is None:
        console.print(
            f"[red]{cli_tr('cli.script.not_found', id=script_id)}[/]"
        )
        raise typer.Exit(1)
    console.print_json(data=script)
    status = script_status(script)
    counts = Counter(i["status"] for i in status["items"])
    console.print(dict(counts))
    console.print(
        cli_tr("cli.script.template", value=status["template"])
    )


@script_app.command("create")
@_guard_mutation
def script_create(
    title: str,
    description: str = typer.Option("", "--description"),
    pref: list[str] = typer.Option(
        None, "--pref", help=cli_tr("cli.option.script.pref.help")
    ),
):
    """Cria um script (prefs aceitam bool/int/texto)."""
    _ensure_db_key()
    from pwm.scripts import ScriptError, create_script

    prefs = []
    for pair in pref or []:
        key, _, value = pair.partition("=")
        prefs.append({"key": key.strip(), "value": _coerce_pref_value(value)})
    try:
        script = create_script(title, description, prefs)
    except ScriptError as e:
        _print_error(e)
        raise typer.Exit(1) from e
    console.print(
        f"[green]✅ {cli_tr('cli.script.created')}[/] {script['id']}"
    )


@script_app.command("delete")
@_guard_mutation
def script_delete(script_id: str):
    """Remove um script do catálogo (não mexe nos user.js)."""
    _ensure_db_key()
    from pwm.scripts import delete_script

    try:
        delete_script(script_id)
    except LookupError as e:
        console.print(
            f"[red]{cli_tr('cli.script.not_found', id=script_id)}[/]"
        )
        raise typer.Exit(1) from e
    console.print(
        f"[green]✅ {cli_tr('cli.script.deleted', id=script_id)}[/]"
    )


def _batch_targets(site: list[str] | None, all_sites: bool) -> list[str]:
    if all_sites:
        from pwm.scripts import all_site_ids

        return all_site_ids()
    return list(site or [])


@script_app.command("apply")
@_guard_mutation
def script_apply(
    script_id: str,
    site: list[str] = typer.Option(
        None, "--site", help=cli_tr("cli.option.script.site.help")
    ),
    all_sites: bool = typer.Option(
        False, "--all", help=cli_tr("cli.option.script.all.help")
    ),
    template: bool = typer.Option(
        False, "--template", help=cli_tr("cli.option.script.template.help")
    ),
):
    """Aplica as prefs do script nos sites/template selecionados."""
    _ensure_db_key()
    from pwm.scripts import ScriptError, apply_script, get_script

    script = get_script(script_id)
    if script is None:
        console.print(
            f"[red]{cli_tr('cli.script.not_found', id=script_id)}[/]"
        )
        raise typer.Exit(1)
    targets = _batch_targets(site, all_sites)
    if not targets and not template:
        console.print(
            f"[red]{cli_tr('cli.script.targets_required')}[/]"
        )
        raise typer.Exit(1)
    try:
        result = apply_script(script, targets, template)
    except ScriptError as e:
        _print_error(e)
        raise typer.Exit(1) from e
    _print_batch(result, "applied")


@script_app.command("remove")
@_guard_mutation
def script_remove(
    script_id: str,
    site: list[str] = typer.Option(
        None, "--site", help=cli_tr("cli.option.script.site.help")
    ),
    all_sites: bool = typer.Option(
        False, "--all", help=cli_tr("cli.option.script.all.help")
    ),
    template: bool = typer.Option(
        False, "--template", help=cli_tr("cli.option.script.template.help")
    ),
):
    """Remove as prefs do script dos sites/template selecionados."""
    _ensure_db_key()
    from pwm.scripts import get_script, remove_from_script

    script = get_script(script_id)
    if script is None:
        console.print(
            f"[red]{cli_tr('cli.script.not_found', id=script_id)}[/]"
        )
        raise typer.Exit(1)
    targets = _batch_targets(site, all_sites)
    if not targets and not template:
        console.print(
            f"[red]{cli_tr('cli.script.targets_required')}[/]"
        )
        raise typer.Exit(1)
    _print_batch(remove_from_script(script, targets, template), "removed")


@script_app.command("export")
def script_export(
    dest: str = typer.Argument(
        "scripts.json", help=cli_tr("cli.option.export.dest.help")
    ),
):
    """Exporta a lista de scripts como JSON (conteúdo não sensível)."""
    _ensure_db_key()
    import json

    from pwm.scripts import export_scripts

    payload = export_scripts()
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if dest == "-":
        typer.echo(text)
        return
    path = Path(dest)
    path.write_text(text + "\n", encoding="utf-8")
    console.print(
        f"[green]✅ {cli_tr('cli.script.exported', count=len(payload['scripts']))}[/] -> {path}"
    )


@script_app.command("import")
@_guard_mutation
def script_import(
    src: str = typer.Argument(..., help=cli_tr("cli.option.import.src.help")),
    replace: bool = typer.Option(
        False,
        "--replace/--merge",
        help=cli_tr("cli.option.script.replace.help"),
    ),
):
    """Importa scripts de um JSON (merge por id; --replace remove os demais)."""
    _ensure_db_key()
    import json
    import sys

    from pwm.scripts import ScriptError, import_scripts

    if src == "-":
        raw = sys.stdin.read()
    else:
        path = Path(src)
        if not path.exists():
            console.print(
                f"[red]{cli_tr('cli.error.file_not_found', path=src)}[/]"
            )
            raise typer.Exit(1)
        raw = path.read_text(encoding="utf-8")
    try:
        payload = json.loads(raw)
    except ValueError as e:
        console.print(f"[red]{cli_tr('cli.error.invalid_json', error=e)}[/]")
        raise typer.Exit(1) from e
    try:
        result = import_scripts(payload, replace=replace)
    except ScriptError as e:
        _print_error(e)
        raise typer.Exit(1) from e
    console.print(
        f"[green]✅ {cli_tr('cli.script.imported', created=result['created'], updated=result['updated'], removed=result['removed'])}[/]"
    )


@script_app.command("doctor")
def script_doctor(
    profile: str | None = typer.Option(
        None, "--profile", help=cli_tr("cli.option.script.profile.help")
    ),
):
    """Varre todas as chaves de user.js (perfis + template) por conflitos."""
    _ensure_db_key()
    from pwm.scripts import doctor

    report = doctor(profile)
    if not report:
        console.print(f"[green]✅ {cli_tr('cli.script.doctor.ok')}[/]")
        return
    for entry in report:
        console.print(f"[red bold]✗ {entry['where']}[/]")
        for conflict in entry["conflicts"]:
            console.print(f"  [red]{conflict['key']}[/]")
            for oc in conflict["occurrences"]:
                console.print(
                    cli_tr(
                        "cli.script.doctor.line", line=oc["line"], raw=oc["raw"]
                    )
                )
    keys = sum(len(e["conflicts"]) for e in report)
    console.print(
        f"[red]{cli_tr('cli.script.doctor.conflicts', keys=keys, profiles=len(report))}[/]"
    )
    raise typer.Exit(1)


# ------------------------------------------------------------------
# Backup portátil de personas (docs/plans/personas-backup.md)
# ------------------------------------------------------------------


@persona_app.command("export")
def persona_export(
    dest: str = typer.Argument(
        "personas.json", help=cli_tr("cli.option.export.dest.help")
    ),
    with_profiles: bool = typer.Option(
        False,
        "--with-profiles",
        help=cli_tr("cli.option.persona.with_profiles.help"),
    ),
):
    """Exporta personas + sites como JSON portátil (conteúdo não sensível)."""
    _ensure_db_key()
    import json

    from pwm.personas import export_personas

    payload = export_personas(include_profiles=with_profiles)
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if dest == "-":
        typer.echo(text)
        return
    path = Path(dest)
    path.write_text(text + "\n", encoding="utf-8")
    console.print(
        f"[green]✅ {cli_tr('cli.persona.exported', personas=len(payload['personas']), sites=len(payload['sites']))}[/] -> {path}"
    )


@persona_app.command("import")
@_guard_mutation
def persona_import(
    src: str = typer.Argument(..., help=cli_tr("cli.option.import.src.help")),
    replace: bool = typer.Option(
        False,
        "--replace/--merge",
        help=cli_tr("cli.option.persona.replace.help"),
    ),
):
    """Importa personas de um JSON (merge por id; --replace remove as demais)."""
    _ensure_db_key()
    import json
    import sys

    from pwm.effective import set_reconcile_pending
    from pwm.merge import publish_config
    from pwm.personas import PersonaError, import_personas

    if src == "-":
        raw = sys.stdin.read()
    else:
        path = Path(src)
        if not path.exists():
            console.print(
                f"[red]{cli_tr('cli.error.file_not_found', path=src)}[/]"
            )
            raise typer.Exit(1)
        raw = path.read_text(encoding="utf-8")
    try:
        payload = json.loads(raw)
    except ValueError as e:
        console.print(f"[red]{cli_tr('cli.error.invalid_json', error=e)}[/]")
        raise typer.Exit(1) from e
    key = _gate_vault_key  # None em FS-mode/DB plaintext: .aes pulado c/ aviso
    if key is None and isinstance(payload, dict) and payload.get("profiles"):
        console.print(
            f"[yellow]{cli_tr('cli.persona.session_key_missing')}[/]"
        )
    try:
        result = import_personas(payload, replace=replace, key=key)
    except PersonaError as e:
        _print_error(e)
        raise typer.Exit(1) from e
    publish_config()
    set_reconcile_pending(True)
    console.print(
        f"[green]✅ {cli_tr('cli.persona.imported', created=result['created'], updated=result['updated'], removed=result['removed'], sites=result['sites_created'], linked=result['linked'], unlinked=result['unlinked'])}[/]"
    )


# ------------------------------------------------------------------
# v2 Plano A: storage de add-ons (docs/scripts-tab-enhanced-v2.md)
# ------------------------------------------------------------------

ADDON_UBLOCK = "uBlock0@raymondhill.net"


@addon_app.command("export")
def addon_export(
    addon_id: str = typer.Argument(
        ADDON_UBLOCK, help=cli_tr("cli.option.addon.id.help")
    ),
    profile: str | None = typer.Option(
        None, "--profile", help=cli_tr("cli.option.addon.profile_ref.help")
    ),
    output: str | None = typer.Option(
        None,
        "-o",
        "--output",
        help=cli_tr("cli.option.addon.output.help"),
    ),
):
    """Exporta a config do addon (storage.local) como envelope JSON."""
    _ensure_db_key()
    import json

    from pwm.addons import AddonError, export_addon

    try:
        envelope = export_addon(addon_id, profile)
    except AddonError as e:
        _print_error(e)
        raise typer.Exit(1) from e
    text = json.dumps(envelope, ensure_ascii=False, indent=2)
    dest = output or f"{addon_id}.json"
    if dest == "-":
        typer.echo(text)
        return
    path = Path(dest)
    path.write_text(text + "\n", encoding="utf-8")
    skipped = envelope["skipped"]
    console.print(
        f"[green]✅ {cli_tr('cli.addon.exported', keys=len(envelope['keys']), skipped=len(skipped))}[/] -> {path}"
    )


@addon_app.command("import")
@_guard_mutation
def addon_import(
    src: str = typer.Argument(
        ..., help=cli_tr("cli.option.addon.import.src.help")
    ),
    profile: str = typer.Option(
        ..., "--profile", help=cli_tr("cli.option.addon.profile.help")
    ),
):
    """Importa config no storage do addon (backup raw + verify + rollback)."""
    _ensure_db_key()
    import json
    import sys

    from pwm.addons import AddonError, import_addon

    if src == "-":
        raw = sys.stdin.read()
    else:
        path = Path(src)
        if not path.exists():
            console.print(
                f"[red]{cli_tr('cli.error.file_not_found', path=src)}[/]"
            )
            raise typer.Exit(1)
        raw = path.read_text(encoding="utf-8")
    try:
        envelope = json.loads(raw)
    except ValueError as e:
        console.print(f"[red]{cli_tr('cli.error.invalid_json', error=e)}[/]")
        raise typer.Exit(1) from e
    try:
        entry = import_addon(
            envelope,
            profile,
            envelope_path=None if src == "-" else os.path.abspath(src),
        )
    except AddonError as e:
        _print_error(e)
        raise typer.Exit(1) from e
    console.print(
        f"[green]✅ {cli_tr('cli.addon.imported', state=entry['state'], written=entry.get('written', 0), kept=entry.get('kept', 0))}[/]"
    )


@addon_app.command("rollback")
@_guard_mutation
def addon_rollback(
    profile: str = typer.Option(
        ..., "--profile", help=cli_tr("cli.option.addon.profile.help")
    ),
    addon_id: str = typer.Argument(
        ADDON_UBLOCK, help=cli_tr("cli.option.addon.id.help")
    ),
    to: str | None = typer.Option(
        None, "--to", help=cli_tr("cli.option.addon.to.help")
    ),
):
    """Restaura o backup raw do store do addon (bytes exatos)."""
    _ensure_db_key()
    from pwm.addons import AddonError, rollback_addon

    try:
        entry = rollback_addon(profile, addon_id, to=to)
    except AddonError as e:
        _print_error(e)
        raise typer.Exit(1) from e
    console.print(
        f"[green]✅ {cli_tr('cli.addon.rolled_back', state=entry['state'], files=entry.get('restored_files', 0), backup=entry.get('backup'))}[/]"
    )


@addon_app.command("verify")
def addon_verify(
    profile: str = typer.Option(
        ..., "--profile", help=cli_tr("cli.option.addon.profile.help")
    ),
    addon_id: str = typer.Argument(
        ADDON_UBLOCK, help=cli_tr("cli.option.addon.id.help")
    ),
    envelope: str | None = typer.Option(
        None, "--envelope", help=cli_tr("cli.option.addon.envelope.help")
    ),
):
    """Re-lê o store e compara canonicamente contra o envelope."""
    _ensure_db_key()
    from pwm.addons import AddonError, verify_addon

    try:
        result = verify_addon(profile, addon_id, envelope_path=envelope)
    except AddonError as e:
        _print_error(e)
        raise typer.Exit(1) from e
    console.print(
        f"[green]✅ {cli_tr('cli.addon.verified', state=result['state'], keys=result['keys'])}[/]"
    )


@addon_app.command("status")
def addon_status():
    """Estados do ciclo de vida por perfil × addon."""
    _ensure_db_key()
    from pwm.addons import status_rows

    rows = status_rows()
    if not rows:
        console.print(f"[yellow]{cli_tr('cli.addon.status.none')}[/]")
        return
    for e in rows:
        extra = f" — {e['reason']}" if e.get("reason") else ""
        console.print(
            f"• {e['addon']} [{e['profile']}]:"
            f" [bold]{e['state']}[/]{extra} ({e['updated_at']})"
        )


@desktop_app.command("toggle")
def desktop_toggle(
    app_id: str,
    hide: bool = typer.Option(True, "--hide/--show"),
):
    """Renomeia .desktop <-> .deskcrypt idempotentemente."""
    _ensure_db_key()
    from pwm.desktop import toggle_visibility

    result_path = toggle_visibility(app_id, hide)
    state = "oculto (.deskcrypt)" if hide else "visível (.desktop)"
    console.print(f"[green]✅ {app_id}: {state}[/] -> {result_path}")


@desktop_app.command("doctor")
def desktop_doctor(
    as_json: bool = typer.Option(False, "--json", help="Saída JSON"),
):
    """Diagnostica a colisão de StartupWMClass que agrupa PWAs no KDE."""
    from pwm.desktop import diagnose_kde_grouping

    report = diagnose_kde_grouping()
    if as_json:
        console.print_json(data=report.as_dict())
        return

    console.print(f"Desktop: [bold]{report.desktop_env.value}[/]")
    if report.runtime_name:
        console.print(f"Runtime: [bold]{report.runtime_name}[/] ({report.runtime_source})")
    else:
        console.print("[red]Runtime do firefoxpwa não encontrado.[/]")
        return

    active = [c for c in report.collisions if c.status == "active"]
    protected = [c for c in report.collisions if c.status == "protected"]
    for collision in active:
        console.print(
            f"[yellow]⚠️  {collision.desktop_id}[/]: "
            f"StartupWMClass={collision.startup_wm_class} "
            f"({collision.scope}) -> {collision.path}"
        )
        console.print(f"   override proposto: {collision.shadow_path}")
    for collision in protected:
        console.print(
            f"[yellow]⚠️  {collision.desktop_id}[/]: launcher FFPWA com "
            f"StartupWMClass={collision.startup_wm_class}; não será alterado."
        )
    if report.already_shadowed:
        console.print(
            "[green]✅ Já corrigido por override:[/] "
            + ", ".join(report.already_shadowed)
        )
    if active:
        console.print(
            "\n[bold]Corrija com:[/] pwm desktop fix-kde"
            "  (ou veja o plano com --dry-run)"
        )
    elif not protected:
        console.print("[green]✅ Nenhuma colisão de StartupWMClass.[/]")


@desktop_app.command("fix-kde")
def desktop_fix_kde(
    dry_run: bool = typer.Option(False, "--dry-run", help="Só mostra o plano"),
    restore: bool = typer.Option(False, "--restore", help="Remove os overrides"),
    rebuild: bool = typer.Option(
        True, "--rebuild/--no-rebuild", help="Atualiza o cache do KDE"
    ),
):
    """Corrige o agrupamento de PWAs no KDE Plasma 6.8 (reversível)."""
    from pwm.desktop import (
        KdeGroupingError,
        fix_kde_grouping,
        restore_kde_grouping,
    )

    try:
        if restore:
            result = restore_kde_grouping(dry_run=dry_run, rebuild=rebuild)
        else:
            result = fix_kde_grouping(dry_run=dry_run, rebuild=rebuild)
    except KdeGroupingError as exc:
        console.print(f"[red]✗ {exc}[/]")
        raise typer.Exit(1)

    for collision in result.skipped:
        console.print(
            f"[yellow]⚠️  {collision.desktop_id}: launcher FFPWA protegido;"
            " não alterado.[/]"
        )

    if not result.changed:
        if restore:
            console.print("[yellow]Nenhum override do PWA Manager encontrado.[/]")
        else:
            console.print("[green]✅ Nada a corrigir.[/]")
        return

    action = "seria" if dry_run else "foi"
    if restore:
        for path in result.changed:
            console.print(f"{action} restaurado: {path}")
    else:
        for path in result.changed:
            console.print(f"{action} criado/atualizado: {path}")
        for backup in result.backups:
            console.print(f"backup: {backup}")

    if not dry_run and result.cache_command:
        console.print(f"[green]✅ Cache do KDE atualizado ({result.cache_command}).[/]")
    elif not dry_run and rebuild:
        console.print(
            "[yellow]kbuildsycoca não encontrado; faça logout/login para "
            "reavaliar os launchers.[/]"
        )
    if not restore:
        console.print(
            "Reabra as janelas dos PWAs se o agrupamento ainda persistir."
        )


@app.command()
@_guard_mutation
def resolve(
    anomaly_type: str = typer.Option(..., "--type", help="ex.: orphan_archive"),
    entity_id: str = typer.Option(..., "--id"),
    action: str = typer.Option(...),
    target: str | None = typer.Option(
        None, "--target", help="dir p/ relink (missing/relink)"
    ),
):
    """Resolve uma anomalia offline (mesmas ações da RecoveryView)."""
    _ensure_db_key()
    from pwm import sync as sync_mod

    try:
        result_msg = ""

        if anomaly_type == "config_drift" and action == "regenerate":
            result_msg = f"regenerado -> {sync_mod.regenerate_config()}"
        elif anomaly_type == "config_drift" and action == "restore_snapshot":
            result_msg = f"restaurado -> {sync_mod.restore_snapshot()}"
        elif anomaly_type == "unmanaged_decrypted" and action == "import":
            pid = sync_mod.resolve_unmanaged_import(target or entity_id)
            result_msg = f"persona '{pid}' criada"
        elif anomaly_type == "unmanaged_decrypted" and action == "archive":
            from pwm.session import archive_profile
            from pwm.vault import derive_vault_key

            pwd = typer.prompt("Master Password", hide_input=True).encode()
            path = archive_profile(entity_id, derive_vault_key(pwd))
            result_msg = f"arquivado -> {path}"

        elif anomaly_type == "orphan_archive" and action == "archive":
            path = sync_mod.resolve_orphan_archive(entity_id)
            result_msg = f"movido -> {path}"
        elif anomaly_type == "missing_profile" and action == "forget":
            sync_mod.resolve_missing_forget(entity_id)
            result_msg = f"persona '{entity_id}' esquecida"
        elif anomaly_type == "missing_profile" and action == "relink":
            if not target:
                console.print("[red]relink exige --target (nome atual da pasta)[/]")
                raise typer.Exit(1)
            path = sync_mod.resolve_missing_relink(entity_id, target)
            result_msg = f"relinkado -> {path}"
        elif anomaly_type == "missing_profile" and action == "restore_archive":
            path = sync_mod.resolve_missing_restore_archive(entity_id)
            result_msg = f".aes restaurado -> {path}"
        elif anomaly_type == "pending_decrypt" and action == "complete":
            from pwm.vault import derive_vault_key

            pwd = typer.prompt("Master Password", hide_input=True).encode()
            path = sync_mod.resolve_pending_complete(entity_id, derive_vault_key(pwd))
            result_msg = f"ciclo concluído -> {path}"
        elif anomaly_type == "pending_decrypt" and action == "discard":
            path = sync_mod.resolve_pending_discard(entity_id)
            result_msg = f"dir descartado; mantido {path}"
        elif anomaly_type == "desktop_visibility_drift" and action == "reapply":
            from pwm.desktop import reapply_visibility

            path = reapply_visibility(entity_id)
            result_msg = f"visibilidade reaplicada -> {path}"
        elif anomaly_type == "real_pending_decrypt" and action == "complete":
            path = sync_mod.resolve_real_pending_complete(entity_id)
            result_msg = f"ciclo concluído (dir mantido) -> {path}"
        elif anomaly_type == "real_pending_decrypt" and action == "discard":
            path = sync_mod.resolve_real_pending_discard(entity_id)
            result_msg = f"dir descartado; mantido {path}"
        elif anomaly_type == "catalog_drift" and action == "reapply":
            result = sync_mod.resolve_catalog_reapply()
            result_msg = f"catálogo reaplicado -> {result.get('suspended', [])}"
        else:
            console.print(f"[red]Combinação não suportada: {anomaly_type}/{action}[/]")
            raise typer.Exit(1)

        console.print(f"[green]✅ {result_msg}[/]")
    except (FileNotFoundError, FileExistsError, PermissionError) as e:
        console.print(f"[red]{e}[/]")
        raise typer.Exit(1)


# ------------------------------------------------------------------
# Fase 6: cofre portátil — restore e export/import
# ------------------------------------------------------------------

vault_app = typer.Typer(help="Export/import do cofre portátil (rescue)")
app.add_typer(vault_app, name="vault")


@app.command()
@_guard_mutation
def restore(
    profile_id: str = typer.Argument(None, help="ID do perfil (.aes) a restaurar"),
    restore_all_flag: bool = typer.Option(
        False, "--all", help="Restaura todos os .aes"
    ),
):
    """Descriptografa .aes de volta para diretórios utilizáveis.

    Considera os profiles reais (data/real-profiles/) e as cópias do manager
    (data/profiles/). `--all` restaura ambos os namespaces.
    """
    _ensure_db_key()
    from pwm.session import restore_all, restore_one
    from pwm.vault import derive_vault_key

    if not restore_all_flag and not profile_id:
        console.print("[red]Informe um <profile_id> ou use --all[/]")
        raise typer.Exit(1)

    pwd = typer.prompt("Master Password", hide_input=True).encode()
    key = derive_vault_key(pwd)

    if restore_all_flag:
        results = restore_all(key)
    else:
        try:
            origin = restore_one(profile_id, key)
            console.print(f"[green]✅ restaurado ({origin}): {profile_id}[/]")
            return
        except Exception as e:  # noqa: BLE001 — CLI reporta e sai
            console.print(f"[red]❌ {profile_id}: {e}[/]")
            raise typer.Exit(1)

    for pid in results["restored"]:
        console.print(f"[green]✅ restaurado: {pid}[/]")
    for f in results["failed"]:
        console.print(f"[red]❌ {f['id']}: {f['error']}[/]")
    if results["failed"]:
        raise typer.Exit(1)


@vault_app.command("export")
def vault_export(
    dest: Path = typer.Argument(..., help="Destino do .tar.gz"),
    plaintext: bool = typer.Option(
        False, "--plaintext",
        help="Fluxo otimista: recusa se existir qualquer `.aes` (nada cifrado sai)",
    ),
):
    """Empacota profiles/ + vault.json + manifest + README (resgate/troca)."""
    _ensure_db_key()
    from pwm import meta
    from pwm.vault import BundleEncryptedState, bundle_archive_counts, export_bundle

    # v3/D12: honesto — com artefato de metadado SELADO e sem chave, o
    # bundle sairia silenciosamente sem envelopes/scripts.
    if meta.sealed_any() and _gate_vault_key is None:
        console.print(
            "[red]⛔ Metadados selados e sem senha mestra: o bundle sairia "
            "sem envelopes/scripts. Desbloqueie o cofre (unlock) ou forneça "
            "a senha e repita.[/]"
        )
        raise typer.Exit(1)

    counts = bundle_archive_counts()
    total = counts["aes_manager"] + counts["aes_real"]
    if plaintext and total > 0:
        console.print(
            f"[red]⛔ Export plaintext recusado: {total} arquivo(s) `.aes` "
            "presentes. Descriptografe tudo primeiro ou use o export padrão "
            "(legível apenas com a senha mestra de origem).[/]"
        )
        raise typer.Exit(1)

    try:
        path = export_bundle(dest)
    except BundleEncryptedState as e:
        console.print(f"[red]⛔ {e}[/]")
        raise typer.Exit(1)
    if total:
        console.print(
            f"[yellow]⚠️  Bundle contém {counts['aes_manager']} `.aes` de manager "
            f"e {counts['aes_real']} reais — a senha mestra de origem será exigida.[/]"
        )
    console.print(f"[green]✅ Bundle exportado: {path}[/]")


@vault_app.command("import")
@_guard_mutation
def vault_import(
    src: Path = typer.Argument(..., help="Bundle .tar.gz a restaurar"),
    assume_yes: bool = typer.Option(
        False, "--yes",
        help="Confirma sobreposição de salt divergente (sem prompt)",
    ),
):
    """Restaura profiles/, vault.json e scripts a partir de um bundle."""
    # v3/D12: o gate desela o inventário ANTES de qualquer extração —
    # extrair sobre `<nome>.json.aes` local criaria coexistência em que o
    # unseal (D4) sobrescreveria o envelope recém-importado.
    _ensure_db_key()
    from pwm import meta
    from pwm.vault import BundleSaltMismatch, import_bundle, read_bundle_manifest

    if meta.sealed_any() and _gate_vault_key is None:
        console.print(
            "[red]⛔ Metadados selados e sem senha mestra: extrair sobre o "
            "selo corromperia envelopes. Desbloqueie o cofre e repita.[/]"
        )
        raise typer.Exit(1)

    try:
        manifest = read_bundle_manifest(src)
    except (FileNotFoundError, ValueError) as e:
        console.print(f"[red]{e}[/]")
        raise typer.Exit(1)

    counts = manifest["aes_manager"] + manifest["aes_real"]
    if counts:
        console.print(
            f"[yellow]⚠️  Bundle contém {counts} `.aes` — restaurar vai exigir "
            "a senha mestra de origem nos restores.[/]"
        )

    confirm = assume_yes
    confirmed_mismatch = False
    try:
        summary = import_bundle(src, confirm=confirm)
    except BundleSaltMismatch as e:
        console.print(f"[yellow]⚠️  {e}[/]")
        answer = typer.confirm(
            "Proceder com a sobreposição do salt local?", default=False
        )
        if not answer:
            raise typer.Exit(1)
        confirmed_mismatch = True
        summary = import_bundle(src, confirm=True)
    except FileNotFoundError as e:
        console.print(f"[red]{e}[/]")
        raise typer.Exit(1)
    if confirmed_mismatch:
        # v3/D10+I7: o vault foi SOBRESCRITO (salt do bundle) — o re-selo do
        # atexit com a chave antiga selaria o plaintext sob `meta_key` que a
        # nova vault não reopena. Cancela o re-selo: o plaintext fica para o
        # lock seguinte (que já sela com a chave nova; transição documentada).
        atexit.unregister(_gate_seal_exit)
    console.print(
        f"[green]✅ Bundle importado em data/ "
        f"(aes_manager={summary['aes_manager']}, aes_real={summary['aes_real']})[/]"
    )


@vault_app.command("change-master-password")
def vault_change_master_password():
    """Troca as senhas — mestra e/ou administrador (ciclo v3, plano
    change-master-password-cycle-v2 §5; paridade com o wizard web).

    Fluxo (§5): 1) "Senha mestra (atual)" provada no sentinel; 2) "Senha de
    administrador (atual)" provada no bcrypt — o MESMO string que passa nas
    duas = senha única detectada (troca AS DUAS com uma senha nova só);
    divergentes → menu 1=mestra / 2=admin / 3=ambas. 3) Mestra: saga do
    backup forçado (metades A/B do código de autorização) + teste de força
    + `run_password_switch` (decrypt → rekey do SQLCipher → reconfirm;
    ciclo v2 §10: SEM re-encrypt — perfis seguem desbloqueados). Admin:
    re-hash no `.env` (0600), SEM saga (D-c) — executada ANTES da mestra
    (a troca da mestra invalida a sessão/chave da RAM). Retomada (fase
    gravada): conclui SÓ a mestra — o admin pode ter sido re-hashed antes
    do crash (estado consistente por desenho; §9 do plano v3).
    Precondições (fonte única `pwm.vault.switch_precondition`): nenhum
    perfil `.aes`, nenhuma pendência de lock, nenhuma reconciliação
    pendente, sentinel presente, nenhum conflito de selo.
    """
    import hmac
    import secrets

    import bcrypt

    from pwm import maintenance, strength
    from pwm.config import get_settings, overwrite_admin_hash
    from pwm.vault import (
        backup_personas_scripts,
        compare_backup_to_current,
        derive_vault_key,
        read_vault_state,
        restore_admin_from_backup,
        run_password_switch,
        switch_precondition,
        verify_pre_switch_backup,
        verify_sentinel,
    )

    try:
        maintenance.ensure_no_pending_marker()
    except maintenance.MaintenanceBlocked as e:
        console.print(f"[red]⛔ {e.hint}[/]")
        console.print(
            "[yellow]Use `pwm vault resume-pre-switch`, "
            "`restore-pre-switch` ou `discard-pre-switch`.[/]"
        )
        raise typer.Exit(1) from e

    # Gate puro (v3/F6.5: o comando TOCA o DB — runtime_state/precondições;
    # sem gate ele crashava em DatabaseLockedError contra o DB cifrado).
    # `seal=False` (D9/I7): o próprio switch desela na fase decrypt com a
    # chave antiga e re-sela na reencrypt com a NOVA — um re-selo do atexit
    # com a chave antiga pós-reconfirm seria perda de dados.
    _ensure_db_key(seal=False)

    state = read_vault_state() or {}
    stage = state.get("stage") if state.get("mode") == "password_switch" else None
    resume = bool(stage)

    # Precondições rígidas (rígidas: a troca mexe em todos os perfis).
    # v4: retomada com sentinel ausente é permitida; uma troca nova não.
    reason, hint = switch_precondition(allow_resume=resume)
    if reason:
        console.print(f"[red]⛔ Troca bloqueada ({reason}) — {hint}[/]")
        raise typer.Exit(1)
    if stage:
        console.print(f"[yellow]⏳ Retomando troca de senha na fase '{stage}'[/]")

    # v3 §5.1/v4: prova da mestra ATUAL. Com sentinel, ele arbitra; sem
    # sentinel (crash após a remoção), o DB é a fonte de verdade.
    from pwm import db as _db_mod
    from pwm.vault import sentinel_exists

    while True:
        master_pwd = typer.prompt(
            "Senha mestra (atual)", hide_input=True
        ).encode()
        old_key = derive_vault_key(master_pwd)
        if sentinel_exists():
            if verify_sentinel(old_key):
                break
        elif _db_mod.key_opens_database(_db_mod.derive_db_key(old_key)):
            break
        console.print(
            f"[red]Senha mestra não confere com o cofre "
            f"(fase '{stage or 'decrypt'}').[/]"
        )

    # v3 §5.2: prova do admin ATUAL (bcrypt) + checagem de replicação —
    # o MESMO string que abre as duas = senha única (decisão do dono: o
    # fluxo dinâmico aproveita o input em vez de perguntar).
    admin_hash = get_settings().admin_password_hash
    admin_pwd: bytes | None = None
    if admin_hash:
        while True:
            admin_pwd = typer.prompt(
                "Senha de administrador (atual)", hide_input=True
            ).encode()
            try:
                ok = bcrypt.checkpw(admin_pwd, admin_hash.encode())
            except ValueError:
                ok = False
            if ok:
                break
            console.print("[red]Senha de administrador não confere.[/]")

    new_admin_pwd: bytes | None = None
    new_master_pwd: bytes | None = None
    change_master = change_admin = False

    if resume:
        # Retomada: conclui a mestra (admin decide-se antes do crash).
        change_master = True
    elif admin_pwd is None:
        # Sem hash admin (instalação pré-login): nada de admin a trocar.
        change_master = True
    elif hmac.compare_digest(admin_pwd, master_pwd):
        console.print(
            "[green]🔐 Senha única detectada — a troca mudará AS DUAS "
            "senhas (mestra e administrador).[/]"
        )
        change_master = change_admin = True
    else:
        choice = ""
        while choice not in ("1", "2", "3"):
            choice = typer.prompt(
                "As senhas são diferentes. O que trocar? "
                "[1] mestra, [2] admin, [3] ambas"
            )
        change_master = choice in ("1", "3")
        change_admin = choice in ("2", "3")

    backup_info: dict | None = None
    if change_master and not resume:
        # Saga step 1: início sinalizado + backup (metade A sai aqui).
        auth_code = secrets.token_hex(28)
        console.print("[bold]Início da troca de senha — backup forçado[/]")
        try:
            backup = backup_personas_scripts()
            verify_pre_switch_backup(backup["backup_id"])
        except Exception as e:  # noqa: BLE001 — sem backup não há troca (D5)
            console.print(f"[red]⛔ Backup pré-troca falhou: {e}[/]")
            raise typer.Exit(1)
        console.print(
            f"[green]✅ Backup: {backup['personas']} persona(s), "
            f"{backup['sites']} site(s), {backup['scripts']} script(s)[/] "
            f"-> {backup['dir']}"
        )
        unlinked = backup.get("unlinked_sites") or []
        if unlinked:
            console.print(
                "[yellow]⚠️  Sites sem persona não entram no backup: "
                + ", ".join(s.get("name") or s["app_id"] for s in unlinked)
                + "[/]"
            )
            if not typer.confirm(
                "Continuar sem vincular esses sites?", default=False
            ):
                raise typer.Exit(1)
        comparison = compare_backup_to_current(backup["backup_id"])
        if not comparison.get("ok"):
            console.print(
                f"[red]⛔ Backup não confere com o estado atual "
                f"({comparison.get('reason')}): {comparison.get('hint')}[/]"
            )
            raise typer.Exit(1)
        backup_info = backup
        console.print(f"  metade A do código de autorização: {auth_code[:28]}")

        # Saga step 2: verificação do backup (metade B sai aqui).
        verify_pre_switch_backup(backup["backup_id"])
        console.print("[green]✅ Backup verificado (sha256 + conteúdo ok)[/]")
        console.print(f"  metade B do código de autorização: {auth_code[28:]}")

        # Saga step 3: A+B digitado unido autoriza o pedido da senha nova.
        for attempt in range(3):
            joined = typer.prompt(
                "Código de autorização (metade A + metade B)"
            )
            if hmac.compare_digest(joined, auth_code):
                break
            console.print("[red]Código não confere — junte as metades A+B.[/]")
        else:
            console.print("[red]⛔ Código de autorização esgotado — troca abortada.[/]")
            raise typer.Exit(1)

    # Novas senhas (admin primeiro: a execução também é admin→mestra).
    if change_admin and not (change_master and admin_pwd is not None
                             and hmac.compare_digest(admin_pwd, master_pwd)):
        while True:
            new_admin_pwd = typer.prompt(
                "Nova senha de administrador", hide_input=True,
                confirmation_prompt=True,
            ).encode()
            weak = strength.check_master_strength(new_admin_pwd)
            if weak:
                console.print(f"[red]{weak}[/]")
                continue
            break
    if change_master and not resume:
        replicated_cli = (
            change_admin and admin_pwd is not None
            and hmac.compare_digest(admin_pwd, master_pwd)
        )
        while True:
            new_master_pwd = typer.prompt(
                "Nova senha (mestra e administrador)" if replicated_cli
                else "Nova senha mestra",
                hide_input=True, confirmation_prompt=True,
            ).encode()
            weak = strength.check_master_strength(new_master_pwd)
            if weak:
                console.print(f"[red]{weak}[/]")
                continue
            new_key = derive_vault_key(new_master_pwd)
            if new_key == old_key:
                console.print(
                    "[red]A nova senha é idêntica à atual — nada a fazer.[/]"
                )
                raise typer.Exit(1)
            break
        if replicated_cli:
            # Replicada: a MESMA senha nova vira o hash do admin também.
            new_admin_pwd = new_master_pwd

    # Execução: admin e mestra dentro do MESMO lock/marker (v4).
    result = None
    lock = None
    admin_changed = False
    if change_master:
        marker = maintenance.read_marker() or {}
        operation_id = (
            (backup_info or {}).get("operation_id")
            or marker.get("operation_id")
            or secrets.token_hex(16)
        )
        backup_id = (
            (backup_info or {}).get("backup_id") or marker.get("backup_id")
        )
        try:
            lock = maintenance.acquire(
                operation_id=operation_id,
                backup_id=backup_id,
                owner="cli",
            )
            maintenance.write_marker(
                "active",
                operation_id=operation_id,
                backup_id=backup_id,
                phase="prepared",
            )
            with maintenance.internal():
                if change_admin and new_admin_pwd is not None:
                    overwrite_admin_hash(new_admin_pwd.decode())
                    admin_changed = True
                    console.print(
                        "[green]✅ Senha de administrador trocada "
                        "(re-hash, 0600).[/]"
                    )
                # Retomada pós-reconfirm: a chave digitada é a NOVA
                # (sentinela já reescrita); decrypt-stage é no-op e o rekey
                # é idempotente.
                result = (
                    run_password_switch(old_key, old_key, lock=lock)
                    if resume
                    else run_password_switch(old_key, new_key, lock=lock)
                )
            if result.get("complete"):
                maintenance.clear_marker()
            else:
                maintenance.write_marker(
                    "failed",
                    operation_id=operation_id,
                    backup_id=backup_id,
                    phase=lock.metadata.get("phase") or "unknown",
                    rekey_done=bool(lock.metadata.get("rekey_done")),
                    admin_changed=admin_changed,
                    failure={"phase": lock.metadata.get("phase"), "error": "incomplete"},
                )
                if admin_changed and backup_id:
                    restore_admin_from_backup(backup_id)
        except Exception as e:
            maintenance.write_marker(
                "failed",
                operation_id=operation_id,
                backup_id=backup_id,
                phase=(lock.metadata.get("phase") if lock else "prepared"),
                rekey_done=bool(lock.metadata.get("rekey_done")) if lock else False,
                admin_changed=admin_changed,
                failure={"phase": lock.metadata.get("phase") if lock else "prepared",
                         "error": str(e)},
            )
            if admin_changed and backup_id:
                try:
                    restore_admin_from_backup(backup_id)
                except Exception as rollback_error:  # noqa: BLE001
                    console.print(
                        f"[yellow]⚠️  rollback da admin falhou: "
                        f"{rollback_error}[/]"
                    )
            console.print(f"[red]⛔ Troca falhou: {e}[/]")
            raise typer.Exit(1) from e
        finally:
            if lock is not None:
                lock.release()

    if change_master:
        _print_switch_report(result)
        if not result.get("complete"):
            raise typer.Exit(1)
        console.print(
            "[green]✅ Senha mestre alterada — DB e sentinela sob a chave nova; "
            "perfis seguem desbloqueados (ciclo pós-first-run).[/]"
        )
        console.print(
            "[yellow]Runtime: reinicie o serviço e relogue "
            "(a RAM/sessões guardam a chave antiga): "
            "systemctl --user restart pwa-manager[/]"
        )
    else:
        if change_admin and new_admin_pwd is not None:
            overwrite_admin_hash(new_admin_pwd.decode())
            console.print(
                "[green]✅ Senha de administrador trocada (re-hash, 0600).[/]"
            )
        console.print(
            "[green]✅ Troca concluída: só a senha de administrador mudou "
            "(sessões existentes seguem válidas).[/]"
        )


@vault_app.command("resume-pre-switch")
def vault_resume_pre_switch():
    """Recria o sentinel com a mestra que abre o DB (marker interrupted)."""
    from pwm import db, maintenance
    from pwm.vault import (
        clear_vault_state,
        create_sentinel,
        derive_vault_key,
        restore_admin_from_backup,
        sentinel_exists,
        verify_sentinel,
    )

    marker = maintenance.read_marker() or {}
    if marker.get("state") != "interrupted":
        console.print("[red]⛔ Não há manutenção interrompida para retomar.[/]")
        raise typer.Exit(1)
    pwd = typer.prompt(
        "Master password (a que abre o banco)", hide_input=True
    ).encode()
    key = derive_vault_key(pwd)
    if not db.key_opens_database(db.derive_db_key(key)):
        console.print("[red]Senha mestra não abre o banco.[/]")
        raise typer.Exit(1)
    lock = maintenance.acquire(
        operation_id=marker.get("operation_id") or "resume",
        backup_id=marker.get("backup_id"),
        owner="cli",
    )
    try:
        with maintenance.internal():
            if marker.get("admin_changed") and marker.get("backup_id"):
                restore_admin_from_backup(marker["backup_id"])
            if not sentinel_exists() or not verify_sentinel(key):
                create_sentinel(key)
            clear_vault_state()
        maintenance.clear_marker()
    finally:
        lock.release()
    console.print("[green]✅ Manutenção retomada; sentinel recriado.[/]")


@vault_app.command("restore-pre-switch")
def vault_restore_pre_switch():
    """Restore one-click do backup da operação failed (replace + env.bak)."""
    import json

    from pwm import db, maintenance
    from pwm.vault import (
        clear_vault_state,
        compare_backup_to_current,
        create_sentinel,
        derive_vault_key,
        restore_pre_switch_backup,
    )

    marker = maintenance.read_marker() or {}
    if marker.get("state") != "failed":
        console.print("[red]⛔ Não há falha de manutenção para restaurar.[/]")
        raise typer.Exit(1)
    backup_id = marker.get("backup_id")
    if not backup_id:
        console.print("[red]⛔ Marker sem backup.[/]")
        raise typer.Exit(1)
    _ensure_db_key(seal=False)
    preview = compare_backup_to_current(backup_id, require_latest=False)
    console.print_json(json.dumps({
        "backup_id": backup_id,
        "ok": preview.get("ok"),
        "backup_counts": preview.get("backup_counts"),
        "current_counts": preview.get("current_counts"),
        "differences": preview.get("differences"),
    }, default=str))
    typed = typer.prompt("Digite RESTAURAR para confirmar")
    if typed != "RESTAURAR":
        console.print("[yellow]Restore cancelado.[/]")
        raise typer.Exit(1)
    lock = maintenance.acquire(
        operation_id=marker.get("operation_id") or "restore",
        backup_id=backup_id,
        owner="cli",
    )
    try:
        with maintenance.internal():
            pwd = typer.prompt(
                "Master password (a que abre o banco)", hide_input=True
            ).encode()
            vault_key = derive_vault_key(pwd)
            if not db.key_opens_database(db.derive_db_key(vault_key)):
                console.print("[red]Senha mestra não abre o banco.[/]")
                raise typer.Exit(1)
            report = restore_pre_switch_backup(backup_id, key=vault_key)
            create_sentinel(vault_key)
            clear_vault_state()
        maintenance.clear_marker()
    finally:
        lock.release()
    console.print(
        f"[green]✅ Restore concluído: {report['personas']['removed']} persona(s) "
        f"removida(s), {report['scripts']['removed']} script(s) removido(s); "
        f"admin restaurada={report['admin_restored']}.[/]"
    )


@vault_app.command("discard-pre-switch")
def vault_discard_pre_switch():
    """Descarta só o vínculo guiado; backup/env.bak permanecem no disco."""
    from pwm import maintenance
    from pwm.vault import clear_vault_state

    marker = maintenance.read_marker() or {}
    if marker.get("state") not in ("failed", "interrupted"):
        console.print("[red]⛔ Não há manutenção pendente para descartar.[/]")
        raise typer.Exit(1)
    typed = typer.prompt("Digite DESCARTAR para confirmar")
    if typed != "DESCARTAR":
        console.print("[yellow]Descarte cancelado.[/]")
        raise typer.Exit(1)
    lock = maintenance.acquire(
        operation_id=marker.get("operation_id") or "discard",
        backup_id=marker.get("backup_id"),
        owner="cli",
    )
    try:
        with maintenance.internal():
            try:
                clear_vault_state()
            except Exception:  # noqa: BLE001, S110 — DB locked/ausente
                pass
            maintenance.clear_marker()
    finally:
        lock.release()
    console.print(
        "[green]✅ Manutenção descartada; backup e env.bak permanecem.[/]"
    )


def _print_switch_report(result: dict) -> None:
    import json

    console.print_json(json.dumps(
        {k: v for k, v in result.items()
         if k in ("stage", "complete", "decrypted", "failed")},
        default=str,
    ))
    for f in result.get("failed", []):
        console.print(f"[red]❌ {f.get('id')}: {f.get('error')}[/]")


# ------------------------------------------------------------------
# Fase 6: pendências de lock (apps em uso) + retry
# ------------------------------------------------------------------


@app.command()
def pending():
    """Lista locks adiados porque o app estava em uso."""
    _ensure_db_key()
    from pwm.effective import get_pending

    items = get_pending()
    if not items:
        console.print("[green]✅ Nenhuma pendência de lock.[/]")
        return
    console.print(
        f"[yellow]⚠️  {len(items)} pendência(s) — feche os apps e rode 'pwm retry':[/]"
    )
    for it in items:
        label = it.get("label") or it["id"]
        status = "em uso" if it.get("in_use") else "obsoleto"
        console.print(
            f"  • [{it['kind']}] {label} — {it['reason']} ({status}, desde {it['since']})"
        )


@app.command()
@_guard_mutation
def retry(
    force: bool = typer.Option(False, "--force", help="Criptografa mesmo se em uso"),
):
    """Reaplica o estado efetivo nas pendências (após fechar o app)."""
    _ensure_db_key()
    from pwm.effective import get_pending, retry_pending
    from pwm.vault import derive_vault_key

    if not get_pending():
        console.print("[green]✅ Nenhuma pendência de lock.[/]")
        return

    pwd = typer.prompt("Master Password", hide_input=True).encode()
    report = retry_pending(derive_vault_key(pwd), force=force)

    for pid in report.locked:
        console.print(f"[green]✅ criptografado: {pid}[/]")
    for app_id in report.hidden:
        console.print(f"[green]✅ oculto no menu: {app_id}[/]")
    for it in report.pending:
        label = it.get("label") or it["id"]
        console.print(f"[yellow]⏸️  ainda em uso: {label}[/]")
    for f in report.failed:
        console.print(f"[red]❌ {f['id']}: {f['error']}[/]")

    if report.pending:
        raise typer.Exit(2)


@app.command()
@_guard_mutation
def kill(
    target: str = typer.Argument(..., help="app_id ou profile_id"),
    force: bool = typer.Option(False, "--force", help="SIGKILL se não fechar"),
):
    """Encerra o PWA (SIGTERM; --force = SIGKILL) e reaplica o lock (F9-D6)."""
    _ensure_db_key()
    from pwm import profiles_io
    from pwm.db import get_connection
    from pwm.effective import get_pending, retry_pending
    from pwm.vault import derive_vault_key

    profile_id = target
    with get_connection() as conn:
        row = conn.execute(
            "SELECT profile_id FROM sites WHERE app_id = ?", (target,)
        ).fetchone()
    if row and row["profile_id"]:
        profile_id = row["profile_id"]

    result = profiles_io.terminate_profile(profile_id, force=force)
    if not result["pids"]:
        console.print("[yellow]Nenhum processo encontrado para esse PWA.[/]")
    else:
        acao = "Forçado" if result["forced"] else "Encerrado"
        console.print(f"[green]✅ {acao}: pids {result['pids']}[/]")

    if get_pending():
        pwd = typer.prompt("Master Password", hide_input=True).encode()
        report = retry_pending(derive_vault_key(pwd), force=force)
        for p in report.pending:
            label = p.get("label") or p["id"]
            console.print(f"[yellow]⏸️  ainda em uso: {label}[/]")
        if report.locked:
            console.print(f"[green]✅ {len(report.locked)} criptografado(s).[/]")


def _localize_helps(typer_app, prefix: str = "") -> None:
    for group in typer_app.registered_groups:
        name = group.name
        group.typer_instance.info.help = cli_tr(f"cli.group.{prefix}{name}.help")
        _localize_helps(group.typer_instance, f"{prefix}{name}.")
    for command in typer_app.registered_commands:
        name = command.name or command.callback.__name__
        command.help = cli_tr(f"cli.command.{prefix}{name}.help")


_localize_helps(app)


def main() -> None:
    """Entrypoint do console script: prefixa erros de uso do Click/Typer."""
    try:
        exit_code = app(standalone_mode=False)
    except typer.Abort as e:
        typer.echo("[DEPS] CLICK ERROR: Aborted.", err=True)
        raise SystemExit(1) from e
    except Exception as e:
        if type(e).__name__ == "NoArgsIsHelpError" and hasattr(e, "ctx"):
            typer.echo(e.ctx.get_help())
            raise SystemExit(0) from e
        code = getattr(e, "exit_code", None)
        if isinstance(code, int) and hasattr(e, "format_message"):
            typer.echo(f"[DEPS] CLICK ERROR: {e.format_message()}", err=True)
            raise SystemExit(code) from e
        raise
    raise SystemExit(exit_code or 0)


if __name__ == "__main__":
    main()
