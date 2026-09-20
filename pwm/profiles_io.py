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


def clear_scanner_cache() -> None:
    """Zera o cache para testes/hermenêutica."""
    _scan_cache["ts"] = 0.0
    _scan_cache["dirs"] = frozenset()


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