import os
from enum import Enum
from functools import lru_cache
from pathlib import Path
from subprocess import TimeoutExpired, run

from pwm.db import get_connection

# Constante de módulo: permite redirecionar em testes (sandbox)
APPS_DIR = Path.home() / ".local/share/applications"


class DesktopEnv(str, Enum):
    KDE = "kde"
    GNOME = "gnome"
    CINNAMON = "cinnamon"
    UNKNOWN = "unknown"


@lru_cache(maxsize=1)
def detect_de() -> DesktopEnv:
    xdg = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
    if "kde" in xdg:
        return DesktopEnv.KDE
    if "gnome" in xdg:
        return DesktopEnv.GNOME
    if "cinnamon" in xdg:
        return DesktopEnv.CINNAMON
    return DesktopEnv.UNKNOWN


def _get_desktop_path(app_id: str) -> Path:
    """Retorna caminho atual do .desktop ou .deskcrypt."""
    for ext in (".desktop", ".deskcrypt"):
        candidate = APPS_DIR / f"{app_id}{ext}"
        if candidate.exists():
            return candidate
    raise FileNotFoundError(f"Nenhum arquivo encontrado para {app_id}")


def toggle_visibility(app_id: str, hide: bool) -> Path:
    """Renomeia .desktop <-> .deskcrypt idempotentemente.
    Registra estado no DB para reconciliação futura."""
    current_path = _get_desktop_path(app_id)
    target_ext = ".deskcrypt" if hide else ".desktop"

    # Já está no estado desejado? (idempotência crítica)
    if current_path.suffix == target_ext:
        return current_path

    new_path = current_path.with_suffix(target_ext)

    # Atomic rename
    current_path.replace(new_path)

    # Atualiza DB (upsert idempotente)
    with get_connection() as conn:
        conn.execute("""
            INSERT INTO desktop_files (app_id, original_name, is_hidden)
            VALUES (?, ?, ?)
            ON CONFLICT(app_id) DO UPDATE SET
                is_hidden = excluded.is_hidden,
                updated_at = CURRENT_TIMESTAMP
        """, (app_id, new_path.stem + ".desktop", hide))

    # Reload DE menu (best-effort, nunca bloqueia)
    de = detect_de()
    try:
        if de == DesktopEnv.KDE:
            run(["update-desktop-database", str(new_path.parent)],
                capture_output=True, timeout=5, check=False)
        elif de in (DesktopEnv.GNOME, DesktopEnv.CINNAMON):
            run(["gtk-update-icon-cache", "-f", str(new_path.parent)],
                capture_output=True, timeout=5, check=False)
    except (TimeoutExpired, FileNotFoundError):
        pass  # Non-fatal: DE vai recarregar eventualmente

    return new_path
