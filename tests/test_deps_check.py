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
    assert "pulado" in result.output


def test_skip_env_constant_never_documented_as_dotenv_key():
    """RP-10: chave desconhecida no .env derruba o boot — o contorno é env de
    PROCESSO, por isso o nome não pode aparecer no Settings."""
    from pwm.config import Settings

    assert SKIP_DEP_ENV not in Settings.model_fields


# ------------------------------------- fresh start / installer (Parte B) ---

def test_installer_bootstraps_db_before_start():
    """FG-15: sem DB o ExecStartPre --strict abortava e o installer morria em
    'servico nao subiu'. O `pwm init` tem que vir ANTES do enable --now."""
    from pathlib import Path

    script = (
        Path(__file__).resolve().parents[1] / "scripts" / "install-service.sh"
    ).read_text(encoding="utf-8")

    assert '"$VENV_BIN/pwm" init' in script
    assert script.index('"$VENV_BIN/pwm" init') < script.index(
        "systemctl --user enable --now"
    )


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


def test_unit_blocks_start_without_runtime():
    """G2: deps-check é o PRIMEIRO ExecStartPre — falha legível no journal."""
    from pathlib import Path

    unit = (
        Path(__file__).resolve().parents[1] / "systemd" / "pwa-manager.service"
    ).read_text(encoding="utf-8")

    assert "pwm deps-check" in unit
    pres = [ln for ln in unit.splitlines() if ln.startswith("ExecStartPre=")]
    assert pres[0].endswith("pwm deps-check"), pres
