"""Resolução de idioma do CLI e comportamento do entrypoint."""

import ast
import json
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pwm.cli import _print_error, app
from pwm.cli_i18n import (
    _env_lang,
    bootstrap_argv_lang,
    cli_lang,
    set_cli_lang,
)
from pwm.errors import PwmError
from pwm.i18n import catalog, tr_map
from pwm.progress import Progress, localize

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


def test_runtime_uses_lang_option() -> None:
    runner = CliRunner()
    en = runner.invoke(app, ["--lang", "en-US", "crypto-test"])
    pt = runner.invoke(app, ["--lang", "pt-BR", "crypto-test"])
    assert en.exit_code == 0, en.output
    assert pt.exit_code == 0, pt.output
    assert "Crypto round-trip OK" in en.output
    assert "Criptografia OK" in pt.output


def test_runtime_env_chain() -> None:
    runner = CliRunner()
    cases = (
        ({"PWM_LANG": "en-US"}, "Crypto round-trip OK"),
        ({"LANGUAGE": "pt_BR"}, "Criptografia OK"),
        ({"LC_ALL": "pt_BR.UTF-8"}, "Criptografia OK"),
        ({"LC_MESSAGES": "pt_BR.UTF-8"}, "Criptografia OK"),
        ({"LANG": "pt_BR.UTF-8"}, "Criptografia OK"),
    )
    for overrides, expected in cases:
        env = {key: None for key in _ENV_KEYS}
        env.update(overrides)
        result = runner.invoke(app, ["crypto-test"], env=env)
        assert expected in result.output, (overrides, result.output)


def test_runtime_invalid_pwm_lang_falls_back_to_system() -> None:
    runner = CliRunner()
    env = {key: None for key in _ENV_KEYS}
    env.update({"PWM_LANG": "xx-YY", "LANG": "pt_BR.UTF-8"})
    result = runner.invoke(app, ["crypto-test"], env=env)
    assert "Criptografia OK" in result.output


def test_runtime_defaults_to_en_us() -> None:
    runner = CliRunner()
    env = {key: None for key in _ENV_KEYS}
    result = runner.invoke(app, ["crypto-test"], env=env)
    assert "Crypto round-trip OK" in result.output


class _TitleRequired(PwmError):
    code = "scripts.title_required"


def test_print_error_localizes_domain_code(capsys: pytest.CaptureFixture[str]) -> None:
    set_cli_lang("en-US")
    _print_error(_TitleRequired())
    assert "Title is required." in capsys.readouterr().out

    set_cli_lang("pt-BR")
    _print_error(_TitleRequired())
    assert "Título é obrigatório." in capsys.readouterr().out


def test_print_error_hides_and_logs_uncoded_error(
    capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    set_cli_lang("en-US")
    with caplog.at_level(logging.ERROR):
        _print_error(ValueError("boom"))
    assert "Unexpected error." in capsys.readouterr().out
    assert "untranslated CLI error" in caplog.text


def test_machine_json_is_identical_in_both_languages(app_env: Path) -> None:
    from db_helpers import add_persona, add_site, init_db

    init_db()
    add_persona("trab", "Trabalho")
    add_site("site-a", "Site A")
    runner = CliRunner()

    en = runner.invoke(app, ["--lang", "en-US", "script", "export", "-"])
    pt = runner.invoke(app, ["--lang", "pt-BR", "script", "export", "-"])
    assert en.exit_code == 0, en.output
    assert en.stdout == pt.stdout
    assert json.loads(en.stdout)["format"] == "pwm-scripts"

    en = runner.invoke(app, ["--lang", "en-US", "persona", "export", "-"])
    pt = runner.invoke(app, ["--lang", "pt-BR", "persona", "export", "-"])
    assert en.exit_code == 0, en.output
    assert en.stdout == pt.stdout
    assert json.loads(en.stdout)["format"] == "pwm-personas"


def test_no_literal_prompts_or_option_help() -> None:
    source = (ROOT / "pwm" / "cli.py").read_text(encoding="utf-8")
    assert 'typer.prompt("' not in source
    assert 'typer.confirm("' not in source
    assert 'help="' not in source


def test_machine_payload_calls_do_not_use_catalog() -> None:
    source = (ROOT / "pwm" / "cli.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr not in ("print_json", "dumps"):
            continue
        segment = ast.get_source_segment(source, node) or ""
        assert "cli_tr" not in segment, segment


def test_strength_codes_and_progress_keys() -> None:
    from pwm.strength import check_master_strength

    assert check_master_strength(b"short") == "strength.too_short"
    assert check_master_strength(b"abcdefghij") == "strength.too_simple"
    assert check_master_strength(b"password1!") == "strength.common"
    assert check_master_strength(b"Str0ng!Pass") is None

    for code in ("too_short", "too_simple", "common", "invalid"):
        assert f"cli.strength.{code}" in catalog("en-US")
        assert f"cli.strength.{code}" in catalog("pt-BR")

    encrypting = Progress("progress.encrypting", {"label": "LABEL"})
    skipping = Progress("progress.deadline_skipped", {"label": "LABEL"})
    set_cli_lang("en-US")
    assert localize(encrypting, cli_lang()) == "Encrypting LABEL..."
    assert tr_map(encrypting.key, cli_lang(), encrypting.params) == "Encrypting LABEL..."
    assert localize(skipping, cli_lang()) == "Deadline reached — skipping LABEL"
    set_cli_lang("pt-BR")
    assert localize(encrypting, cli_lang()) == "Criptografando LABEL..."
    assert localize(skipping, cli_lang()) == "Deadline atingido — pulando LABEL"
    assert localize("texto legado", cli_lang()) == "texto legado"


def test_every_literal_cli_key_exists_in_both_catalogs() -> None:
    source = (ROOT / "pwm" / "cli.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    keys = {
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and node.value.startswith("cli.")
        and not node.value.endswith(".")
    }
    assert keys
    for lang in ("en-US", "pt-BR"):
        missing = sorted(keys - set(catalog(lang)))
        assert not missing, (lang, missing)
