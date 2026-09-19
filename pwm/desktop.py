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

    # Reload DE menu (best-effort, nunca bloqueia).
    # `update-desktop-database` é o comando correto para o cache de menu em
    # KDE/GNOME/Cinnamon; `gtk-update-icon-cache` cuida só de ícones.
    try:
        run(
            ["update-desktop-database", str(new_path.parent)],
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (TimeoutExpired, FileNotFoundError):
        pass  # Non-fatal: DE vai recarregar eventualmente

    return new_path


def detect_visibility_drift() -> list[str]:
    """Sites cujo estado no DB diverge do filesystem.

    Caso típico: `firefoxpwa site update` recria o `.desktop` de um app que
    o manager havia ocultado. Retorna os app_ids divergentes (read-only).
    """
    from pwm.db import get_connection

    drift: list[str] = []
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT app_id, is_hidden FROM desktop_files"
        ).fetchall()

    for r in rows:
        app_id = r["app_id"]
        is_hidden = bool(r["is_hidden"])
        desktop_exists = (APPS_DIR / f"{app_id}.desktop").exists()
        deskcrypt_exists = (APPS_DIR / f"{app_id}.deskcrypt").exists()

        # Esperado oculto mas .desktop presente, ou esperado visível mas só
        # há .deskcrypt -> drift (ex.: firefoxpwa recriou o .desktop)
        drifted = (
            (is_hidden and desktop_exists)
            or (not is_hidden and deskcrypt_exists and not desktop_exists)
        )
        if drifted:
            drift.append(app_id)

    return sorted(drift)


def reapply_visibility(app_id: str) -> Path:
    """Reaplica a visibilidade desejada (do DB) sobre o filesystem."""
    from pwm.db import get_connection

    with get_connection() as conn:
        row = conn.execute(
            "SELECT is_hidden FROM desktop_files WHERE app_id = ?", (app_id,)
        ).fetchone()
    if row is None:
        raise FileNotFoundError(f"{app_id} não registrado em desktop_files")

    return toggle_visibility(app_id, hide=bool(row["is_hidden"]))
