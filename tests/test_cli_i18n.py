"""Resolução de idioma do CLI e comportamento do entrypoint."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from pwm.cli_i18n import (
    _env_lang,
    bootstrap_argv_lang,
    cli_lang,
    set_cli_lang,
)

ROOT = Path(__file__).resolve().parents[1]
_ENV_KEYS = ("PWM_LANG", "LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG")


@pytest.fixture(autouse=True)
def _restore_lang():
    before = cli_lang()
    yield
    set_cli_lang(before)


def _run(*args: str, **env: str) -> subprocess.CompletedProcess[str]:
    full_env = {k: v for k, v in os.environ.items() if k not in _ENV_KEYS}
    full_env.update(env)
    return subprocess.run(
        [sys.executable, "-m", "pwm.cli", *args],
        check=False,
        cwd=ROOT,
        capture_output=True,
        text=True,
        env=full_env,
        timeout=60,
    )


def test_env_chain_ignores_invalid_values(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in _ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("LANG", "pt_BR.UTF-8")
    assert _env_lang() == "pt-BR"

    monkeypatch.setenv("LC_ALL", "en_US.UTF-8")
    assert _env_lang() == "en-US"

    monkeypatch.setenv("PWM_LANG", "xx-YY")
    assert _env_lang() == "en-US"

    monkeypatch.setenv("PWM_LANG", "pt")
    assert _env_lang() == "pt-BR"


def test_bootstrap_reads_lang_from_argv() -> None:
    set_cli_lang("en-US")
    bootstrap_argv_lang(["--lang", "pt-BR", "sync"])
    assert cli_lang() == "pt-BR"

    bootstrap_argv_lang(["--lang=xx-YY", "sync"])
    assert cli_lang() == "pt-BR"


def test_help_respects_lang_option() -> None:
    assert "Initialize structure" in _run("--lang", "en-US", "--help").stdout
    assert "Inicializa estrutura" in _run("--lang", "pt-BR", "--help").stdout


def test_help_respects_environment() -> None:
    assert "Inicializa estrutura" in _run("--help", PWM_LANG="pt-BR").stdout
    assert "Inicializa estrutura" in _run("--help", LANG="pt_BR.UTF-8").stdout
    assert "Initialize structure" in _run("--help", LANG="C.UTF-8").stdout


def test_invalid_lang_falls_back_to_system_language() -> None:
    result = _run("--lang", "xx-YY", "--help", LANG="pt_BR.UTF-8")
    assert "Inicializa estrutura" in result.stdout

    result = _run("--lang", "xx-YY", "--help", LANG="C.UTF-8")
    assert "Initialize structure" in result.stdout


def test_click_usage_error_is_prefixed() -> None:
    result = _run("--nope")
    assert result.returncode == 2
    assert "[DEPS] CLICK ERROR: No such option: --nope" in result.stderr
    assert "Traceback" not in result.stderr


def test_lang_after_subcommand_is_rejected() -> None:
    result = _run("sync", "--lang", "pt-BR")
    assert result.returncode == 2
    assert "[DEPS] CLICK ERROR: No such option: --lang" in result.stderr


def test_no_args_shows_help() -> None:
    result = _run()
    assert result.returncode == 0
    assert "Usage:" in result.stdout
    assert "CLICK ERROR" not in result.stderr
