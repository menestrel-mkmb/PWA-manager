"""Resolução de idioma e tradução do CLI."""
from __future__ import annotations

import os
import sys
from typing import Any

from pwm.i18n import normalize_lang, tr_map

_ENV_ORDER = ("PWM_LANG", "LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG")


def _env_lang() -> str:
    for name in _ENV_ORDER:
        value = os.environ.get(name)
        if not value:
            continue
        for part in value.split(":"):
            tag = part.split(".")[0].replace("_", "-")
            lang = normalize_lang(tag)
            if lang:
                return lang
    return "en-US"


_current_lang = _env_lang()


def cli_lang() -> str:
    return _current_lang


def refresh_lang() -> None:
    """Re-resolve a cadeia de ambiente (CliRunner/embutido pode trocar env)."""
    global _current_lang
    _current_lang = _env_lang()


def set_cli_lang(tag: str | None) -> bool:
    """Aplica uma tag válida; tag inválida mantém o fallback atual."""
    global _current_lang
    if not tag:
        return False
    lang = normalize_lang(tag)
    if not lang:
        return False
    _current_lang = lang
    return True


def bootstrap_argv_lang(argv: list[str] | None = None) -> None:
    """Pré-lê `--lang` antes do Typer montar o help."""
    args = list(sys.argv[1:] if argv is None else argv)
    for index, arg in enumerate(args):
        if arg == "--lang" and index + 1 < len(args):
            set_cli_lang(args[index + 1])
        elif arg.startswith("--lang="):
            set_cli_lang(arg.split("=", 1)[1])


def cli_tr_map(key: str, params: dict[str, Any] | None = None) -> str:
    return tr_map(key, _current_lang, params)


def cli_tr(key: str, **params: Any) -> str:
    return cli_tr_map(key, params)
