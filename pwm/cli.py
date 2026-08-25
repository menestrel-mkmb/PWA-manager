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


if __name__ == "__main__":
    app()
