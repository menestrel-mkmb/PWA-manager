import configparser
import os
import re
import shutil
from dataclasses import dataclass, field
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


# ---------------------------------------------------------------------------
# KDE Plasma 6.8: colisão de StartupWMClass entre o runtime e as PWAs.
#
# O Plasma 6.8 resolve `resourceName` contra `StartupWMClass` ANTES de olhar o
# `desktopFileName`/app_id da janela. O runtime do firefoxpwa herdou o
# `RemotingName` do navegador (ex.: `librewolf`) e TODAS as janelas FFPWA
# expõem `resourceName=librewolf`; o launcher do navegador no sistema declara
# `StartupWMClass=librewolf`, então ele captura os PWAs e o painel mostra um
# único ícone agrupado.
#
# Correção sem tocar em arquivos de pacote: um override no diretório de
# aplicações do usuário, com o mesmo nome do `.desktop` do sistema, sem a chave
# `StartupWMClass`. O `desktopFileName` (FFPWA-<id>) volta a decidir o ícone.
# O override é reversível (`--restore`) e guarda backup quando reescreve um
# arquivo que já era do usuário.
# ---------------------------------------------------------------------------

KDE_CACHE_COMMANDS = ("kbuildsycoca6", "kbuildsycoca5", "kbuildsycoca")
KDE_FIX_MARKER = "# pwm-kde-grouping-fix"
KDE_FIX_PREFIX = "# pwm-kde-grouping-"
KDE_BACKUP_SUFFIX = ".pwm.bak"


class KdeGroupingError(RuntimeError):
    """Não foi possível determinar o runtime do firefoxpwa para o fix."""


@dataclass(frozen=True)
class WmClassCollision:
    """Um `.desktop` cujo `StartupWMClass` captura as janelas do runtime."""

    desktop_id: str
    path: Path
    scope: str  # "user" | "system"
    startup_wm_class: str
    status: str  # "active" | "protected"
    shadow_path: Path

    def as_dict(self) -> dict[str, str]:
        return {
            "desktop_id": self.desktop_id,
            "path": str(self.path),
            "scope": self.scope,
            "startup_wm_class": self.startup_wm_class,
            "status": self.status,
            "shadow_path": str(self.shadow_path),
        }


@dataclass
class KdeGroupingReport:
    desktop_env: DesktopEnv
    runtime_name: str | None
    runtime_source: str | None
    collisions: list[WmClassCollision] = field(default_factory=list)
    already_shadowed: list[str] = field(default_factory=list)

    @property
    def needs_fix(self) -> bool:
        return any(c.status == "active" for c in self.collisions)

    def as_dict(self) -> dict:
        return {
            "desktop_env": self.desktop_env.value,
            "runtime_name": self.runtime_name,
            "runtime_source": self.runtime_source,
            "collisions": [c.as_dict() for c in self.collisions],
            "already_shadowed": list(self.already_shadowed),
            "needs_fix": self.needs_fix,
        }


@dataclass
class KdeFixResult:
    changed: list[Path] = field(default_factory=list)
    backups: list[Path] = field(default_factory=list)
    skipped: list[WmClassCollision] = field(default_factory=list)
    cache_command: str | None = None
    dry_run: bool = False


def system_apps_dirs() -> list[Path]:
    """Diretórios `applications/` do sistema, na ordem do `XDG_DATA_DIRS`."""
    raw = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    dirs: list[Path] = []
    for entry in raw.split(os.pathsep):
        entry = entry.strip()
        if not entry:
            continue
        path = Path(entry) / "applications"
        if path not in dirs:
            dirs.append(path)
    return dirs


def runtime_identity(
    runtime_dir: Path | None = None,
) -> tuple[str, str] | None:
    """`(RemotingName, origem)` do runtime do firefoxpwa.

    Prefere `application.ini` (`[App] RemotingName=...`); sem ele, resolve o
    symlink `runtime/firefox` (LibreWolf instala `firefox -> librewolf`).
    Retorna `None` quando o runtime ainda não existe.
    """
    root = runtime_dir or external.runtime_dir()

    ini = root / "application.ini"
    if ini.is_file():
        remoting = _read_ini_value(ini, "App", "RemotingName")
        if remoting:
            return remoting, str(ini)

    for executable in ("firefox", "firefox-bin"):
        candidate = root / executable
        if not (candidate.exists() or candidate.is_symlink()):
            continue
        try:
            resolved = candidate.resolve()
        except OSError:  # pragma: no cover — symlink quebrado/inacessível
            continue
        return resolved.name, str(candidate)
    return None


def read_startup_wmclass(path: Path) -> str | None:
    """Lê `StartupWMClass` apenas do grupo `[Desktop Entry]` (ou None)."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None

    in_desktop = False
    value: str | None = None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            in_desktop = stripped[1:-1].strip() == "Desktop Entry"
            continue
        if not in_desktop or not stripped or stripped.startswith("#"):
            continue
        key, sep, raw = line.partition("=")
        if sep and key.strip().lower() == "startupwmclass":
            value = raw.strip()
    return value


def find_wmclass_collisions(
    wm_class: str,
    *,
    apps_dir: Path | None = None,
    system_dirs: list[Path] | None = None,
) -> list[WmClassCollision]:
    """Launchers resolvidos que capturam `wm_class` no Plasma 6.8.

    A resolução segue a precedência XDG: o primeiro arquivo com o mesmo nome
    vence (usuário antes de sistema). Um override de usuário já sem
    `StartupWMClass` portanto neutraliza o `.desktop` do sistema.
    """
    user_dir = apps_dir or APPS_DIR
    sys_dirs = system_apps_dirs() if system_dirs is None else system_dirs

    resolved: dict[str, Path] = {}
    for directory in (user_dir, *sys_dirs):
        for path in _desktop_files(directory):
            resolved.setdefault(path.name, path)

    collisions: list[WmClassCollision] = []
    for desktop_id, path in sorted(resolved.items()):
        value = read_startup_wmclass(path)
        if not _wmclass_matches(value, wm_class):
            continue
        scope = "user" if path.parent == user_dir else "system"
        status = "protected" if desktop_id.startswith(DESKTOP_PREFIX) else "active"
        shadow_path = path if scope == "user" else user_dir / desktop_id
        collisions.append(
            WmClassCollision(
                desktop_id=desktop_id,
                path=path,
                scope=scope,
                startup_wm_class=value or "",
                status=status,
                shadow_path=shadow_path,
            )
        )
    return collisions


def diagnose_kde_grouping(
    *,
    runtime_dir: Path | None = None,
    apps_dir: Path | None = None,
    system_dirs: list[Path] | None = None,
) -> KdeGroupingReport:
    """Diagnóstico read-only da colisão que agrupa PWAs no ícone do browser."""
    user_dir = apps_dir or APPS_DIR
    sys_dirs = system_apps_dirs() if system_dirs is None else system_dirs
    identity = runtime_identity(runtime_dir)
    runtime_name = identity[0] if identity else None
    runtime_source = identity[1] if identity else None

    collisions: list[WmClassCollision] = []
    already_shadowed: list[str] = []
    if runtime_name:
        collisions = find_wmclass_collisions(
            runtime_name, apps_dir=user_dir, system_dirs=sys_dirs
        )
        already_shadowed = _already_shadowed(runtime_name, user_dir, sys_dirs)

    return KdeGroupingReport(
        desktop_env=detect_de(),
        runtime_name=runtime_name,
        runtime_source=runtime_source,
        collisions=collisions,
        already_shadowed=already_shadowed,
    )


def fix_kde_grouping(
    *,
    dry_run: bool = False,
    rebuild: bool = True,
    runtime_dir: Path | None = None,
    apps_dir: Path | None = None,
    system_dirs: list[Path] | None = None,
) -> KdeFixResult:
    """Cria overrides de usuário sem `StartupWMClass` (KDE Plasma 6.8).

    Arquivos do sistema nunca são alterados: o override é escrito em
    `APPS_DIR` com o mesmo nome, que tem precedência XDG. Se a colisão já
    estiver no arquivo do usuário, ele é reescrito com backup `.pwm.bak`.
    """
    report = diagnose_kde_grouping(
        runtime_dir=runtime_dir, apps_dir=apps_dir, system_dirs=system_dirs
    )
    if report.runtime_name is None:
        root = runtime_dir or external.runtime_dir()
        raise KdeGroupingError(
            "runtime do firefoxpwa não encontrado "
            f"({root}/application.ini); "
            "rode 'firefoxpwa runtime install' primeiro"
        )

    result = KdeFixResult(dry_run=dry_run)
    for collision in report.collisions:
        if collision.status != "active":
            result.skipped.append(collision)
            continue

        target = collision.shadow_path
        if not dry_run:
            external.assert_writable(target)
            target.parent.mkdir(parents=True, exist_ok=True)

        backup = target.with_name(target.name + KDE_BACKUP_SUFFIX)
        if target.exists() and not backup.exists() and not dry_run:
            shutil.copy2(target, backup)
            result.backups.append(backup)

        if not dry_run:
            text = _read_text(collision.path)
            _atomic_write(
                target,
                _render_shadow(text, collision.path),
                _launcher_mode(collision.path),
            )
        result.changed.append(target)

    if not dry_run and result.changed:
        result.cache_command = rebuild_desktop_caches(
            rebuild, apps_dir=apps_dir or APPS_DIR
        )
    return result


def restore_kde_grouping(
    *,
    dry_run: bool = False,
    rebuild: bool = True,
    apps_dir: Path | None = None,
) -> KdeFixResult:
    """Desfaz os overrides criados por `fix_kde_grouping` (idempotente).

    Overrides gerados são removidos; overrides que reescreveram um arquivo
    pré-existente são restaurados do backup `.pwm.bak`.
    """
    user_dir = apps_dir or APPS_DIR
    result = KdeFixResult(dry_run=dry_run)

    if not user_dir.is_dir():
        return result

    for path in _desktop_files(user_dir):
        text = _read_text(path)
        if not _has_fix_marker(text):
            continue
        if not dry_run:
            external.assert_writable(path)
        backup = path.with_name(path.name + KDE_BACKUP_SUFFIX)
        if backup.exists():
            if not dry_run:
                backup.replace(path)
                result.backups.append(backup)
        elif not dry_run:
            path.unlink()
        result.changed.append(path)

    if not dry_run and result.changed:
        result.cache_command = rebuild_desktop_caches(
            rebuild, apps_dir=user_dir
        )
    return result


def rebuild_desktop_caches(
    rebuild: bool = True, *, apps_dir: Path | None = None
) -> str | None:
    """Atualiza o cache de menu; retorna o `kbuildsycoca*` usado (ou None)."""
    if not rebuild:
        return None

    try:
        run(
            ["update-desktop-database", str(apps_dir or APPS_DIR)],
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (TimeoutExpired, FileNotFoundError):
        pass

    for command in KDE_CACHE_COMMANDS:
        try:
            run(
                [command, "--noincremental"],
                capture_output=True,
                timeout=30,
                check=False,
            )
            return command
        except FileNotFoundError:
            continue
        except TimeoutExpired:
            return command
    return None


# ------------------------------------------------------------------ helpers


def _desktop_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(p for p in directory.glob("*.desktop") if p.is_file())


def _wmclass_matches(value: str | None, wm_class: str) -> bool:
    if not value:
        return False
    wanted = wm_class.casefold()
    return any(
        part.strip().casefold() == wanted
        for part in value.split(";")
        if part.strip()
    )


def _already_shadowed(
    wm_class: str, user_dir: Path, system_dirs: list[Path]
) -> list[str]:
    """Nomes em que o override do usuário já neutraliza o launcher do sistema."""
    user_entries = {p.name: p for p in _desktop_files(user_dir)}
    shadowed: set[str] = set()
    for directory in system_dirs:
        for path in _desktop_files(directory):
            override = user_entries.get(path.name)
            if override is None:
                continue
            if _wmclass_matches(
                read_startup_wmclass(path), wm_class
            ) and not _wmclass_matches(
                read_startup_wmclass(override), wm_class
            ):
                shadowed.add(path.name)
    return sorted(shadowed)


def _read_ini_value(path: Path, section: str, key: str) -> str | None:
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str  # type: ignore[assignment]
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            parser.read_file(handle)
    except (configparser.Error, OSError):
        return None
    if not parser.has_section(section):
        return None
    for name, value in parser.items(section):
        if name.strip().casefold() == key.casefold():
            return value.strip()
    return None


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _has_fix_marker(text: str) -> bool:
    return any(line.startswith(KDE_FIX_MARKER) for line in text.splitlines())


def _strip_startup_wmclass(text: str) -> str:
    """Remove `StartupWMClass=` somente do grupo `[Desktop Entry]`."""
    lines: list[str] = []
    in_desktop = False
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            in_desktop = stripped[1:-1].strip() == "Desktop Entry"
        if in_desktop and re.match(
            r"^\s*StartupWMClass\s*=", line, re.IGNORECASE
        ):
            continue
        lines.append(line)
    return "".join(lines)


def _render_shadow(text: str, source: Path) -> str:
    body = "".join(
        line
        for line in _strip_startup_wmclass(text).splitlines(keepends=True)
        if not line.startswith(KDE_FIX_PREFIX)
    )
    header = (
        f"{KDE_FIX_MARKER}: StartupWMClass removido pelo PWA Manager\n"
        f"{KDE_FIX_PREFIX}source: {source}\n"
    )
    return header + body


def _launcher_mode(source: Path) -> int:
    try:
        return source.stat().st_mode & 0o777
    except OSError:  # pragma: no cover — source desapareceu entre scan e fix
        return 0o644


def _atomic_write(path: Path, text: str, mode: int) -> None:
    tmp = path.with_name(path.name + ".pwm.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.chmod(tmp, mode)
    tmp.replace(path)
