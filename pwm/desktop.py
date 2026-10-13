import os
from enum import Enum
from functools import lru_cache
from pathlib import Path
from subprocess import TimeoutExpired, run

from pwm import external
from pwm.db import get_connection

# Constante de módulo: permite redirecionar em testes (sandbox).
# Raiz única (`PWM_EXTERNAL_HOME`) + override novo `PWM_APPS_DIR` (ES-D5/E5).
APPS_DIR = external.apps_dir()

# Fase 7: o firefoxpwa cria entradas como `FFPWA-<app_id>.desktop`. O prefixo
# é configurável e há fallback para o nome sem prefixo (DEs customizados).
DESKTOP_PREFIX = "FFPWA-"
SUFFIX_VISIBLE = ".desktop"
SUFFIX_HIDDEN = ".deskcrypt"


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


def _candidates(app_id: str) -> list[Path]:
    """Caminhos possíveis, na ordem real: FFPWA-<id> e depois <id>."""
    names = [f"{DESKTOP_PREFIX}{app_id}", app_id]
    return [
        APPS_DIR / f"{name}{suffix}"
        for name in names
        for suffix in (SUFFIX_VISIBLE, SUFFIX_HIDDEN)
    ]


def find_desktop(app_id: str) -> Path | None:
    """Primeiro arquivo existente (.desktop ou .deskcrypt); None se ausente."""
    for candidate in _candidates(app_id):
        if candidate.exists():
            return candidate
    return None


def desktop_path(app_id: str, hidden: bool) -> Path:
    """Caminho canônico desejado (prefixo FFPWA-)."""
    suffix = SUFFIX_HIDDEN if hidden else SUFFIX_VISIBLE
    return APPS_DIR / f"{DESKTOP_PREFIX}{app_id}{suffix}"


def _get_desktop_path(app_id: str) -> Path:
    """Retorna caminho atual do .desktop ou .deskcrypt."""
    found = find_desktop(app_id)
    if found is None:
        raise FileNotFoundError(f"Nenhum arquivo encontrado para {app_id}")
    return found


def toggle_visibility(app_id: str, hide: bool) -> Path:
    """Renomeia .desktop <-> .deskcrypt idempotentemente.
    Registra estado no DB para reconciliação futura."""
    external.assert_writable(APPS_DIR)  # ES-5: launchers do menu
    current_path = _get_desktop_path(app_id)
    target_ext = SUFFIX_HIDDEN if hide else SUFFIX_VISIBLE

    # Já está no estado desejado? (idempotência crítica)
    if current_path.suffix == target_ext:
        return current_path

    new_path = current_path.with_suffix(target_ext)

    # Atomic rename
    current_path.replace(new_path)

    # Fase 11 (F11-E3): o launcher oculto sai do menu, mas o arquivo continua em
    # `~/.local/share/applications` (0755). Restringe ao dono para que o
    # `Name=` (o site) não fique legível para outros usuários.
    if hide:
        os.chmod(new_path, 0o600)

    # Atualiza DB (upsert idempotente)
    with get_connection() as conn:
        conn.execute("""
            INSERT INTO desktop_files (app_id, original_name, is_hidden)
            VALUES (?, ?, ?)
            ON CONFLICT(app_id) DO UPDATE SET
                is_hidden = excluded.is_hidden,
                updated_at = CURRENT_TIMESTAMP
        """, (app_id, new_path.stem + SUFFIX_VISIBLE, hide))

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
    drift: list[str] = []
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT app_id, is_hidden FROM desktop_files"
        ).fetchall()

    for r in rows:
        app_id = r["app_id"]
        is_hidden = bool(r["is_hidden"])
        found = find_desktop(app_id)
        if found is None:
            continue  # arquivo sumiu: não é drift recuperável por reapply
        actual_hidden = found.suffix == SUFFIX_HIDDEN
        if actual_hidden != is_hidden:
            drift.append(app_id)

    return sorted(drift)


def reapply_visibility(app_id: str) -> Path:
    """Reaplica a visibilidade desejada (do DB) sobre o filesystem."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT is_hidden FROM desktop_files WHERE app_id = ?", (app_id,)
        ).fetchone()
    if row is None:
        raise FileNotFoundError(f"{app_id} não registrado em desktop_files")

    return toggle_visibility(app_id, hide=bool(row["is_hidden"]))
