"""Acesso aos profiles reais do Firefox PWA (Fase 6, decisão D2).

Diferente de `data/profiles/` (cópia gerenciada do manager), aqui ficam os
dados reais em `~/.local/share/firefoxpwa/profiles/<profile_id>/`. É este
diretório que precisa ser criptografado para o threat model fazer sentido.
"""
import os
import subprocess
from pathlib import Path

from pwm import config
from pwm.logging_config import get_logger

log = get_logger("profiles_io")


def _default_real_profiles_dir() -> Path:
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg) if xdg else Path.home() / ".local" / "share"
    return base / "firefoxpwa" / "profiles"


# Constante de módulo: monkeypatchável nos testes (sandbox)
REAL_PROFILES_DIR = Path(
    os.environ.get("PWM_REAL_PROFILES_DIR", str(_default_real_profiles_dir()))
)


def profile_path(profile_id: str) -> Path:
    return REAL_PROFILES_DIR / profile_id


def archive_path(profile_id: str) -> Path:
    """Arquivo `.aes` do profile real, sob `data/real-profiles/` (Fase 7).

    Mantido dentro de `data/` para entrar no bundle de rescue; o plaintext
    continua em REAL_PROFILES_DIR (store real do firefoxpwa).
    """
    return config.REAL_ARCHIVE_DIR / f"{profile_id}.aes"


def is_profile_in_use(profile_id: str, use_lsof: bool = True) -> bool:
    """Detecta profile aberto pelo Firefox.

    Convenção real do Firefox: `.parentlock` (e o symlink `lock`). O `.lock`
    usado antes (Fase 5) não existe na prática, o que permitia criptografar
    um profile em uso e corrompê-lo.
    """
    d = profile_path(profile_id)
    if not d.is_dir():
        return False

    for marker in (".parentlock", "lock", ".lock"):
        p = d / marker
        # lexists: o symlink `lock` pode estar quebrado mas indicar uso
        if p.exists() or p.is_symlink():
            return True

    if use_lsof:
        try:
            result = subprocess.run(
                ["lsof", "+D", str(d)],
                capture_output=True,
                timeout=2,
                check=False,
            )
            if result.returncode == 0 and result.stdout.strip():
                return True
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
            pass  # lsof ausente/sem permissão: cai no resultado dos markers

    return False
