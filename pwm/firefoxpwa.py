"""Integração com o firefoxpwa (PWAsForFirefox).

Centraliza a descoberta/leitura do `config.json` do firefoxpwa para que o
core (`pwm`) não precise importar o adapter (inversão de camada corrigida
na Fase 6). Detecção é sempre read-only.
"""
import json
import os
import shutil
import subprocess
from pathlib import Path

from pwm.logging_config import get_logger

log = get_logger("firefoxpwa")


def find_config_path() -> Path | None:
    """Localiza o config.json do firefoxpwa (nativo ou Flatpak).

    Override por `PWM_FIREFOX_CONFIG` (testes/sandbox).
    """
    override = os.environ.get("PWM_FIREFOX_CONFIG")
    if override:
        p = Path(override)
        return p if p.exists() else None

    home = Path.home()
    for candidate in (
        home / ".local" / "share" / "firefoxpwa" / "config.json",
        home / ".var" / "app" / "org.mozilla.firefox"
        / ".local" / "share" / "firefoxpwa" / "config.json",
    ):
        if candidate.exists():
            return candidate
    return None


def read_config(path: Path | None = None) -> dict:
    """Lê o config do firefoxpwa. Retorna {} se ausente/ilegível."""
    path = path or find_config_path()
    if not path or not path.exists():
        return {}
    try:
        return json.loads(path.read_text())
    except (json.JSONDecodeError, OSError) as e:
        log.warning("config.json do firefoxpwa ilegível: %s", e)
        return {}


def read_sites(path: Path | None = None) -> dict:
    """Mapa app_id -> dados do site conforme o config do firefoxpwa."""
    return read_config(path).get("sites", {})


def site_ids() -> set[str]:
    return set(read_sites().keys())


def cli_path() -> str | None:
    return shutil.which("firefoxpwa")


def list_profiles_cli() -> list[str] | None:
    """IDs de profile via `firefoxpwa profile list`, ou None se indisponível.

    Complementa a leitura do config.json: detecta profiles que existem sem
    sites instalados e é resiliente a mudanças de schema do arquivo.
    """
    exe = cli_path()
    if not exe:
        return None
    try:
        result = subprocess.run(
            [exe, "profile", "list"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("firefoxpwa profile list falhou: %s", e)
        return None
    if result.returncode != 0:
        return None

    import re

    ids: set[str] = set()
    for line in result.stdout.splitlines():
        for token in re.findall(r"[0-9A-Za-z]{20,}", line):
            ids.add(token)
    return sorted(ids)
