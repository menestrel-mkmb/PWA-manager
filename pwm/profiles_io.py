"""Acesso aos profiles reais do Firefox PWA (Fase 6, decisão D2).

Diferente de `data/profiles/` (cópia gerenciada do manager), aqui ficam os
dados reais em `~/.local/share/firefoxpwa/profiles/<profile_id>/`. É este
diretório que precisa ser criptografado para o threat model fazer sentido.

Fase 8 (F8-D1): detecção de "em uso" confiável. O firefoxpwa deixa
`.parentlock` (vazio) + `lock` (symlink quebrado `-> 127.0.1.1:+<porto>`) em
TODO profile já aberto — existência de marcador NÃO indica uso. Fontes:
  1. processo ativo com `--profile <dir>` (scan de /proc) — definitivo;
  2. `flock` em `.parentlock` — mecanismo nativo do Firefox (se não
     conseguimos o lock exclusivo, está aberto);
  3. `lsof` somente se solicitado (opt-in, sem `+D` recursivo).
"""
import fcntl
import os
import time
from pathlib import Path

from pwm import config, external
from pwm.logging_config import get_logger
from pwm.paths import safe_component

log = get_logger("profiles_io")


# Constante de módulo: monkeypatchável nos testes (sandbox).
# Raiz única (`PWM_EXTERNAL_HOME`) + override fino (`PWM_REAL_PROFILES_DIR`)
# resolvidos em pwm.external — ES-3/E3.
REAL_PROFILES_DIR = external.real_profiles_dir()


def profile_path(profile_id: str) -> Path:
    return REAL_PROFILES_DIR / safe_component(profile_id, field="profile id")


ARCHIVE_SUFFIX = ".lock.aes"

# Conjunto sensível do Profile (lock parcial): sessão/credenciais, armazenamento
# web e estado de extensões. Histórico/bookmarks/prefs/caches ficam em claro.
SENSITIVE_FILES = (
    "extensions.json",
    "addons.json",
    "addonStartup.json.lz4",
    "extension-preferences.json",
    "extension-settings.json",
)
SENSITIVE_GLOBS = (
    "cookies.sqlite*",
    "key4.db",
    "key3.db",
    "logins.db*",
    "logins.json*",
    "logins-backup.json*",
    "storage.sqlite*",
    "storage-sync-v2.sqlite*",
    "webappsstore.sqlite*",
    "sessionstore.jsonlz4*",
    "formhistory.sqlite*",
)
SENSITIVE_DIRS = (
    "storage",
    "extensions",
    "browser-extension-data",
    "extension-store",
    "extension-store-menus",
    "extension-store-userscripts",
    "sessionstore-backups",
)


def archive_path(profile_id: str) -> Path:
    """Pacote selado dos dados sensíveis do profile real.

    Fica em `data/real-profiles/<id>.lock.aes` (junto ao cofre, dentro do
    inventário de backup); o diretório do profile permanece em claro com o
    restante dos arquivos.
    """
    pid = safe_component(profile_id, field="profile id")
    return config.REAL_ARCHIVE_DIR / f"{pid}{ARCHIVE_SUFFIX}"


def archive_paths(directory: Path | None = None) -> list[Path]:
    """Pacotes selados reais (`.lock.aes`), ordenados por nome."""
    root = directory or config.REAL_ARCHIVE_DIR
    if not root.exists():
        return []
    return sorted(root.glob(f"*{ARCHIVE_SUFFIX}"))


def archive_ids(directory: Path | None = None) -> list[str]:
    path = Path(directory) if directory is not None else config.REAL_ARCHIVE_DIR
    if not path.exists():
        return []
    return [
        p.name[: -len(ARCHIVE_SUFFIX)] for p in sorted(path.glob(f"*{ARCHIVE_SUFFIX}"))
    ]


def sensitive_entries(profile_dir: Path) -> list[Path]:
    """Entradas sensíveis de primeiro nível existentes no diretório."""
    if not profile_dir.is_dir():
        return []
    found: dict[str, Path] = {}
    for name in SENSITIVE_FILES:
        p = profile_dir / name
        if p.exists() or p.is_symlink():
            found[name] = p
    for pattern in SENSITIVE_GLOBS:
        for p in profile_dir.glob(pattern):
            found[p.name] = p
    for name in SENSITIVE_DIRS:
        p = profile_dir / name
        if p.exists() or p.is_symlink():
            found[name] = p
    return [found[k] for k in sorted(found)]


def sensitive_file_paths(profile_dir: Path) -> list[Path]:
    """Arquivos/symlinks sob as entradas sensíveis (o que vai para o tar)."""
    out: list[Path] = []
    for entry in sensitive_entries(profile_dir):
        if entry.is_symlink() or entry.is_file():
            out.append(entry)
            continue
        if entry.is_dir():
            for f in sorted(entry.rglob("*")):
                if f.is_symlink() or f.is_file():
                    out.append(f)
    return out


def has_sensitive_data(profile_dir: Path) -> bool:
    return bool(sensitive_entries(profile_dir))


def is_sealed(profile_id: str) -> bool:
    """Pacote existe e não há dados sensíveis planos no diretório."""
    if not archive_path(profile_id).exists():
        return False
    return not has_sensitive_data(profile_path(profile_id))


def remove_sensitive_data(profile_dir: Path) -> int:
    """Remove entradas sensíveis do diretório (arquivos e diretórios)."""
    import shutil

    removed = 0
    for entry in sensitive_entries(profile_dir):
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink(missing_ok=True)
        removed += 1
    return removed


# ------------------------------------------------------------------
# Detecção de uso (Fase 8, decisão F8-D1)
# ------------------------------------------------------------------

_SCANNER_TTL = 2.0  # segundos: cache do scan de /proc para o lock_all (87+ itens)
_scan_cache: dict = {"ts": 0.0, "dirs": frozenset()}


def _read_args(raw: bytes) -> list[str]:
    return raw.decode("utf-8", "replace").split("\x00")


def _scan_running_profile_dirs() -> frozenset[Path]:
    """Coleta os diretórios passados como `--profile <dir>` em processos vivos."""
    return frozenset(_scan_running_profiles().keys())


def _scan_running_profiles() -> dict[Path, list[int]]:
    """Mapa dir resolvido -> PIDs que o passaram como `--profile <dir>`."""
    found: dict[Path, list[int]] = {}
    try:
        procs = list(Path("/proc").glob("[0-9]*"))
    except OSError:
        return found
    for p in procs:
        try:
            raw = (p / "cmdline").read_bytes()
        except OSError:
            continue
        args = _read_args(raw)
        for i, arg in enumerate(args):
            target: str | None = None
            if arg == "--profile" and i + 1 < len(args):
                target = args[i + 1]
            elif arg.startswith("--profile="):
                target = arg.partition("=")[2]
            if target:
                d = Path(target)
                if d.is_dir():
                    found.setdefault(d.resolve(), []).append(int(p.name))
    return found


def running_profile_dirs() -> frozenset[Path]:
    """Profiles reais com processo ativo (scan de /proc, cache curto)."""
    now = time.monotonic()
    if now - _scan_cache["ts"] > _SCANNER_TTL:
        _scan_cache["dirs"] = _scan_running_profile_dirs()
        _scan_cache["ts"] = now
    return _scan_cache["dirs"]




def _lock_is_free(path: Path) -> bool:
    """True quando nenhum processo segura flock no arquivo (não está em uso)."""
    try:
        try:
            fd = os.open(path, os.O_RDWR)
        except OSError:
            fd = os.open(path, os.O_RDONLY)
    except OSError:
        return False  # sem acesso ao arquivo: assume ocupado (conservador)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False  # lock segurado por outro processo
        return True
    finally:
        os.close(fd)  # fechar libera o flock adquirido


def _in_use_via_lsof(d: Path) -> bool:
    import subprocess

    try:
        result = subprocess.run(
            ["lsof", "+D", str(d)],
            capture_output=True,
            timeout=2,
            check=False,
        )
        return bool(result.returncode == 0 and result.stdout.strip())
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return False  # lsof ausente/sem permissão: cai no resultado de cima


def is_profile_in_use(profile_id: str, use_lsof: bool = False) -> bool:
    """Detecta profile aberto pelo Firefox (Fase 8, decisão F8-D1).

    Existência de `.parentlock`/`lock` NÃO indica uso (o firefoxpwa deixa
    esses resquícios em todo profile já aberto). Fontes confiáveis:
    processo com `--profile <dir>` e flock em `.parentlock`.
    """
    d = profile_path(profile_id)
    if not d.is_dir():
        return False

    try:
        resolved = d.resolve()
    except OSError:
        resolved = d.absolute()
    if resolved in running_profile_dirs():
        return True

    parentlock = d / ".parentlock"
    if parentlock.exists() and not _lock_is_free(parentlock):
        return True

    return bool(use_lsof and _in_use_via_lsof(d))


# ------------------------------------------------------------------
# Encerrar PWA (Fase 9, F9-D6)
# ------------------------------------------------------------------


def profile_processes(profile_id: str) -> list[int]:
    """PIDs com `--profile <dir>` do profile (scan de /proc, sem cache)."""
    d = profile_path(profile_id)
    if not d.is_dir():
        return []
    try:
        resolved = d.resolve()
    except OSError:
        resolved = d.absolute()
    return sorted(_scan_running_profiles().get(resolved, []))


def terminate_profile(
    profile_id: str, force: bool = False, timeout: float = 3.0
) -> dict:
    """Encerra o PWA do profile: SIGTERM e, se `force`, SIGKILL.

    Retorna `{pids, closed, forced}`. `closed=True` quando não há mais
    processo com `--profile <dir>` após o encerramento.
    """
    import signal

    pids = profile_processes(profile_id)
    if not pids:
        return {"pids": [], "closed": True, "forced": False}

    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not profile_processes(profile_id):
            return {"pids": pids, "closed": True, "forced": False}
        time.sleep(0.1)

    if not force:
        return {"pids": pids, "closed": False, "forced": False}

    for pid in profile_processes(profile_id):
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    return {"pids": pids, "closed": not profile_processes(profile_id), "forced": True}