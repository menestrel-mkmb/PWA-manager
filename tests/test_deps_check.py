"""Guard do runtime firefoxpwa (docs/firefoxpwa-guard-and-fresh-start.md, Parte A).

`pwm deps-check` é o ExecStartPre que impede o serviço de subir verde quando o
binário `firefoxpwa` não existe — sem ele Sync/Apply viram no-op silencioso.
"""
from typer.testing import CliRunner

from pwm import firefoxpwa
from pwm.cli import SKIP_DEP_ENV, app

runner = CliRunner()


def test_deps_check_fails_without_binary(app_env, monkeypatch):
    monkeypatch.setattr(firefoxpwa, "cli_path", lambda: None)
    monkeypatch.setattr(firefoxpwa, "find_config_path", lambda: None)

    result = runner.invoke(app, ["deps-check"])

    assert result.exit_code == 1, result.output
    assert "firefoxpwa não encontrado" in result.output
    assert "pwasforfirefox.filips.si" in result.output


def test_deps_check_ok_with_binary(app_env, monkeypatch):
    monkeypatch.setattr(firefoxpwa, "cli_path", lambda: "/usr/bin/firefoxpwa")
    monkeypatch.setattr(firefoxpwa, "find_config_path", lambda: None)

    result = runner.invoke(app, ["deps-check"])

    assert result.exit_code == 0, result.output
    assert "firefoxpwa ok" in result.output


def test_deps_check_missing_config_warns_but_passes(app_env, monkeypatch):
    """config.json ausente NÃO bloqueia: é criado no 1º uso do firefoxpwa."""
    monkeypatch.setattr(firefoxpwa, "cli_path", lambda: "/usr/bin/firefoxpwa")
    monkeypatch.setattr(firefoxpwa, "find_config_path", lambda: None)

    result = runner.invoke(app, ["deps-check"])

    assert result.exit_code == 0, result.output
    assert "ainda não existe" in result.output


def test_deps_check_skip_env_overrides_hard_block(app_env, monkeypatch):
    """PWM_SKIP_DEP_FIREFOXPWA=1 (Environment= da unit) é o escape hatch."""
    monkeypatch.setenv(SKIP_DEP_ENV, "1")
    monkeypatch.setattr(firefoxpwa, "cli_path", lambda: None)

    result = runner.invoke(app, ["deps-check"])

    assert result.exit_code == 0, result.output
    assert "ignorado" in result.output


def test_skip_env_constant_never_documented_as_dotenv_key():
    """RP-10: chave desconhecida no .env derruba o boot — o contorno é env de
    PROCESSO, por isso o nome não pode aparecer no Settings."""
    from pwm.config import Settings

    assert SKIP_DEP_ENV not in Settings.model_fields


# ------------------------------------- fresh start / installer (Parte B) ---

def test_installer_bootstraps_db_before_start():
    """FG-15 + web-first-run: `pwm init` (estrutura/guards) vem ANTES do
    enable --now — fresh roda structure-only (sem senha nenhuma)."""
    from pathlib import Path

    script = (
        Path(__file__).resolve().parents[1] / "scripts" / "install-service.sh"
    ).read_text(encoding="utf-8")

    assert '"$VENV_BIN/pwm" init' in script
    assert "PWM_INIT_STRUCTURE_ONLY=1" in script
    assert script.index('"$VENV_BIN/pwm" init') < script.index(
        "systemctl --user restart pwa-manager.service"
    )


def test_installer_never_asks_passwords():
    """Web-first-run: zero prompts de senha no instalador — a senha nasce
    na web (initialize) e o output aponta o primeiro acesso."""
    from pathlib import Path

    script = (
        Path(__file__).resolve().parents[1] / "scripts" / "install-service.sh"
    ).read_text(encoding="utf-8")

    assert "prompt_secret" not in script
    assert 'read -r -s' not in script
    assert "first-run: open http://" in script
    assert "  first-run: http://127.0.0.1:$PORT (create your passwords)" in script
    assert "created in the web onboarding (first-run)" in script


def test_smoke_test_handles_first_run_pending():
    """Sem hash/DB (first-run) o smoke pula as checagens com o motivo."""
    from pathlib import Path

    script = (
        Path(__file__).resolve().parents[1] / "scripts" / "smoke-test.sh"
    ).read_text(encoding="utf-8")

    assert "first-run pending (create your passwords in the web UI)" in script
    assert "DB is born at the first unlock" in script
    assert "NO_HASH" in script and "NO_DB" in script


def test_installer_warns_early_when_firefoxpwa_missing():
    """FG-3: preflight tem que avisar com a URL antes de instalar tudo."""
    from pathlib import Path

    script = (
        Path(__file__).resolve().parents[1] / "scripts" / "install-service.sh"
    ).read_text(encoding="utf-8")

    assert "command -v firefoxpwa" in script
    assert "pwasforfirefox.filips.si" in script


def test_smoke_test_checks_firefoxpwa_runtime():
    from pathlib import Path

    script = (
        Path(__file__).resolve().parents[1] / "scripts" / "smoke-test.sh"
    ).read_text(encoding="utf-8")

    assert "command -v firefoxpwa" in script
    assert "PWM_SKIP_DEP_FIREFOXPWA" in script


def test_installer_has_custom_install_and_smoke_flags():
    """Flags novas: prompts so com --custom-install; smoke so com --smoke-test."""
    from pathlib import Path

    script = (
        Path(__file__).resolve().parents[1] / "scripts" / "install-service.sh"
    ).read_text(encoding="utf-8")

    assert "--custom-install" in script
    assert "--smoke-test" in script


def test_installer_migrate_checkout_is_opt_in():
    """Prod ignora repo/data + repo/.env com aviso; so copia com a flag."""
    from pathlib import Path

    script = (
        Path(__file__).resolve().parents[1] / "scripts" / "install-service.sh"
    ).read_text(encoding="utf-8")

    assert "--migrate-checkout" in script
    assert "checkout data/ found — ignored" in script
    assert "checkout .env found — ignored" in script
    assert "--migrate-checkout skipped:" in script


def test_installer_migrate_checkout_uses_copy_never_move():
    """Migracao e sempre COPIA (cp -a); o mv destrutivo do checkout acabou."""
    from pathlib import Path

    script = (
        Path(__file__).resolve().parents[1] / "scripts" / "install-service.sh"
    ).read_text(encoding="utf-8")

    assert 'cp -a "$REPO_DATA/." "$DATA_DIR/"' in script
    assert "mv -t" not in script
    assert "migrating $REPO_DATA" not in script


def test_installer_does_not_enable_linger():
    """Decisao: o installer nao habilita nem reporta linger (operacao manual)."""
    from pathlib import Path

    script = (
        Path(__file__).resolve().parents[1] / "scripts" / "install-service.sh"
    ).read_text(encoding="utf-8")

    assert "loginctl" not in script


def test_installer_logs_summary_to_journal():
    """Avisos, erros e o resumo final vao para o journal do usuario."""
    from pathlib import Path

    script = (
        Path(__file__).resolve().parents[1] / "scripts" / "install-service.sh"
    ).read_text(encoding="utf-8")

    assert "systemd-cat --user -t pwa-install" in script
    assert "journalctl --user -t pwa-install" in script


def test_installer_is_emoji_free():
    """Saida da instalacao sem emojis — hierarquia via prefixo textual."""
    import re
    from pathlib import Path

    script = (
        Path(__file__).resolve().parents[1] / "scripts" / "install-service.sh"
    ).read_text(encoding="utf-8")
    smoke = (
        Path(__file__).resolve().parents[1] / "scripts" / "smoke-test.sh"
    ).read_text(encoding="utf-8")

    emoji = re.compile("[\U0001F000-\U0001FAFF☀-➿️]")
    assert not emoji.search(script), emoji.findall(script)
    assert not emoji.search(smoke), emoji.findall(smoke)


def test_unit_blocks_start_without_runtime():
    """G2: deps-check é o PRIMEIRO ExecStartPre — falha legível no journal."""
    from pathlib import Path

    unit = (
        Path(__file__).resolve().parents[1] / "systemd" / "pwa-manager.service"
    ).read_text(encoding="utf-8")

    assert "pwm deps-check" in unit
    pres = [ln for ln in unit.splitlines() if ln.startswith("ExecStartPre=")]
    assert pres[0].endswith("pwm deps-check"), pres


# ------------------------ guarda de stores externos do host (ES-D7/T8) ---

def test_deps_check_blocked_without_host_authorization(app_env, monkeypatch):
    """Sem raiz declarada e sem flag = exit 1: é o hard block do ExecStartPre."""
    monkeypatch.delenv("PWM_EXTERNAL_HOME", raising=False)
    monkeypatch.delenv("PWM_HOST_STORES", raising=False)
    monkeypatch.setattr(firefoxpwa, "cli_path", lambda: "/usr/bin/firefoxpwa")

    result = runner.invoke(app, ["deps-check"])

    assert result.exit_code == 1, result.output
    assert "não autorizados" in result.output
    assert "PWM_EXTERNAL_HOME" in result.output
    assert "PWM_HOST_STORES" in result.output


def test_deps_check_ok_with_host_stores_flag(app_env, monkeypatch):
    """PWM_HOST_STORES=1 (Environment= da unit) autoriza os 4 stores."""
    monkeypatch.delenv("PWM_EXTERNAL_HOME", raising=False)
    monkeypatch.setenv("PWM_HOST_STORES", "1")
    monkeypatch.setattr(firefoxpwa, "cli_path", lambda: "/usr/bin/firefoxpwa")
    monkeypatch.setattr(firefoxpwa, "find_config_path", lambda: None)

    result = runner.invoke(app, ["deps-check"])

    assert result.exit_code == 0, result.output
    assert "stores externos do host autorizados" in result.output


def test_deps_check_ok_with_declared_root(app_env, monkeypatch):
    """Raiz declarada já autoriza, sem nenhuma flag (ES-D4)."""
    monkeypatch.delenv("PWM_HOST_STORES", raising=False)
    monkeypatch.setattr(firefoxpwa, "cli_path", lambda: "/usr/bin/firefoxpwa")
    monkeypatch.setattr(firefoxpwa, "find_config_path", lambda: None)

    result = runner.invoke(app, ["deps-check"])

    assert result.exit_code == 0, result.output
    assert "stores externos do host autorizados" in result.output


def test_host_stores_knobs_never_become_settings_keys():
    """ES-D5/RP-10: vivem só em `Environment=` — no .env derrubam o boot."""
    from pwm.config import Settings

    assert "PWM_HOST_STORES" not in Settings.model_fields
    assert "PWM_EXTERNAL_HOME" not in Settings.model_fields


def test_unit_and_scripts_authorize_host_stores():
    """ES-D8: unit, shim do installer e dev.sh autorizam os stores do host."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    unit = (root / "systemd" / "pwa-manager.service").read_text(encoding="utf-8")
    installer = (root / "scripts" / "install-service.sh").read_text(encoding="utf-8")
    dev = (root / "scripts" / "dev.sh").read_text(encoding="utf-8")

    assert "Environment=PWM_HOST_STORES=1" in unit
    assert "PWM_HOST_STORES:-1" in installer
    assert "PWM_HOST_STORES:-1" in dev
