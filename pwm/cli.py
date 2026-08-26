import os
from pathlib import Path

import bcrypt
import typer
from rich.console import Console
from rich.panel import Panel

from pwm.config import ENV_FILE, ensure_directories, get_settings
from pwm.crypto import decrypt_profile, encrypt_profile
from pwm.db import initialize_db
from pwm.recovery import run_full_scan

app = typer.Typer(help="PWA Manager v2 CLI", no_args_is_help=True)
console = Console()


@app.command()
def init():
    """Inicializa estrutura, DB e gera hash admin se não existir."""
    ensure_directories()
    initialize_db()

    settings = get_settings()
    if not settings.admin_password_hash:
        console.print("[yellow]⚠️  ADMIN_PASSWORD_HASH não encontrado no .env[/]")
        pwd = typer.prompt("Defina a senha de admin", hide_input=True, confirmation_prompt=True)
        hashed = bcrypt.hashpw(pwd.encode(), bcrypt.gensalt()).decode()

        with open(ENV_FILE, "w") as f:
            f.write(f"ADMIN_PASSWORD_HASH={hashed}\n")
        console.print("[green]✅ Hash gerado e salvo em .env[/]")
    else:
        console.print("[green]✅ .env já configurado[/]")

    # Hash bcrypt é alvo de brute-force offline: restrito ao dono,
    # inclusive em .env pré-existentes com permissão frouxa
    os.chmod(ENV_FILE, 0o600)

    console.print(Panel("🏗️  Foundation inicializada com sucesso!", border_style="blue"))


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
        console.print("[green]✅ Crypto round-trip OK[/]")
    except Exception as e:  # noqa: BLE001 — comando de diagnóstico deve reportar qualquer falha
        console.print(f"[red]❌ Crypto FAILED: {e}[/]")
        raise typer.Exit(1)
    finally:
        if test_file.exists():
            test_file.unlink()


@app.command()
def recovery(full_scan: bool = typer.Option(False, "--full-scan")):
    """Executa verificação de integridade e reconciliação."""
    if full_scan:
        manifest = run_full_scan()
        console.print_json(data=manifest)
    else:
        console.print("Use --full-scan para execução completa.")


# ------------------------------------------------------------------
# Fase 2: Core Logic
# ------------------------------------------------------------------


profile_app = typer.Typer(help="Operações sobre perfis")
desktop_app = typer.Typer(help="Integração com Desktop Environment")
app.add_typer(profile_app, name="profile")
app.add_typer(desktop_app, name="desktop")


@app.command()
def merge(
    output: Path | None = typer.Option(None, "--output", "-o"),
    backup: bool = typer.Option(True, "--backup/--no-backup"),
):
    """Gera config.json ordenado e deduplicado a partir do DB."""
    from pwm.config import DATA_DIR
    from pwm.merge import write_config

    out_path = output or (DATA_DIR / "config.complete.json")
    bak_path = DATA_DIR / "config.last_valid.json" if backup else None

    write_config(out_path, bak_path)
    console.print(f"[green]✅ Config gerado: {out_path}[/]")


@app.command()
def sync():
    """Executa reconciliação tripartite (read-only)."""
    from pwm.sync import run_sync

    report = run_sync()

    if report.requires_resolution:
        console.print("[yellow]⚠️  Anomalias detectadas:[/]")
        for a in report.anomalies:
            # \[ escapado: tipo de anomalia não pode ser confundido com markup
            console.print(f"  • \\[{a['type']}] {a['entity_id']}: {a['details']}")
        console.print("\nResolução guiada chega na Fase 3 (adapter/UI).")
    else:
        console.print("[green]✅ Sistema consistente[/]")


@app.command()
def lock(
    force: bool = typer.Option(False, "--force", help="Ignora .lock files"),
):
    """Encerra sessão segura: criptografa perfis e limpa estado."""
    from pwm.session import secure_lock

    pwd = typer.prompt("Master Password", hide_input=True).encode()

    def progress(current: int, total: int, msg: str) -> None:
        console.print(f"[{current + 1}/{total}] {msg}")

    results = secure_lock(pwd, progress_cb=progress, force=force)

    if results["failed"]:
        console.print(f"[red]❌ {len(results['failed'])} perfis falharam[/]")
        for f in results["failed"]:
            console.print(f"  • {f['id']}: {f['error']}")
        raise typer.Exit(1)
    console.print(
        f"[green]✅ {len(results['encrypted'])} perfis criptografados. "
        f"Sessão encerrada.[/]"
    )


@profile_app.command("edit")
def profile_edit(
    profile_id: str,
    set_values: list[str] = typer.Option(
        None, "--set", help='Pref no formato key=value (replicável)'
    ),
):
    """Edita user.js do perfil com backup e rollback automáticos."""
    from pwm.profiles import set_pref

    if not set_values:
        console.print("[red]Nada a fazer: informe --set key=value[/]")
        raise typer.Exit(1)

    for pair in set_values:
        key, _, value = pair.partition("=")
        set_pref(profile_id, key.strip(), value.strip())
        console.print(f"[green]✅ {key.strip()} definido[/]")


@desktop_app.command("toggle")
def desktop_toggle(
    app_id: str,
    hide: bool = typer.Option(True, "--hide/--show"),
):
    """Renomeia .desktop <-> .deskcrypt idempotentemente."""
    from pwm.desktop import toggle_visibility

    result_path = toggle_visibility(app_id, hide)
    state = "oculto (.deskcrypt)" if hide else "visível (.desktop)"
    console.print(f"[green]✅ {app_id}: {state}[/] -> {result_path}")


if __name__ == "__main__":
    app()
