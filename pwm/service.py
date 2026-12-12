"""Habilitação idempotente do serviço `systemd --user`.

`systemctl --user enable` sozinho não cobre dois cenários reais:

- unit antiga habilitada em `graphical-session.target` — alvo que Cinnamon e
  GNOME não iniciam (docs/plans/enable-on-boot.md);
- home criptografado (ecryptfs): o user manager inicia antes do mount e não lê
  `~/.config/systemd/user` até um `daemon-reload` posterior.

O comando não regrava a unit: o installer é a fonte de verdade do template.
"""

import os
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

UNIT = "pwa-manager.service"
TARGET = "default.target"
JOURNAL_HINT = "journalctl --user -u pwa-manager -n 50 --no-pager"

Runner = Callable[[list[str]], subprocess.CompletedProcess[str]]


class ServiceError(RuntimeError):
    """Falha acionável do enable/start do serviço."""


@dataclass(frozen=True)
class ServiceResult:
    enabled: str
    active: str
    wanted_by: str
    linger: str
    enabled_now: bool
    started_now: bool


def _run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, check=False)


def _stdout(proc: subprocess.CompletedProcess[str]) -> str:
    return (proc.stdout or "").strip()


def _systemctl(run: Runner, *args: str) -> subprocess.CompletedProcess[str]:
    return run(["systemctl", "--user", *args])


def _install_wanted_by(fragment: str) -> str:
    """Lê só a seção `[Install]` do fragmento instalado.

    `systemctl show -p WantedBy` mistura o `[Install]` com os symlinks de
    enablement já existentes; um symlink antigo em `default.target.wants`
    mascararia uma unit ainda configurada para `graphical-session.target`.
    """
    try:
        text = Path(fragment).read_text(encoding="utf-8")
    except OSError:
        return ""
    targets: list[str] = []
    in_install = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if line.startswith("[") and line.endswith("]"):
            in_install = line == "[Install]"
            continue
        if in_install and line.startswith("WantedBy="):
            targets.extend(line.split("=", 1)[1].split())
    return " ".join(targets)


def linger(run: Runner = _run) -> str:
    """Lê `Linger` (somente leitura; nunca habilita)."""
    if shutil.which("loginctl") is None:
        return "unknown"
    user = os.environ.get("USER")
    if not user:
        return "unknown"
    proc = run(["loginctl", "show-user", user, "-p", "Linger", "--value"])
    return _stdout(proc) or "unknown"


def ensure(run: Runner = _run) -> ServiceResult:
    """Garante enable em `default.target` e serviço ativo (idempotente).

    O `daemon-reload` vem primeiro de propósito: em home ecryptfs o manager
    pode ter iniciado antes do mount e só assim passa a enxergar a unit.
    """
    if shutil.which("systemctl") is None:
        raise ServiceError("systemctl not found: install systemd")

    reload = _systemctl(run, "daemon-reload")
    if reload.returncode != 0:
        detail = _stdout(reload) or (reload.stderr or "").strip()
        raise ServiceError(
            "systemd --user unavailable" + (f": {detail}" if detail else "")
        )

    fragment = _systemctl(run, "show", "-p", "FragmentPath", "--value", UNIT)
    if fragment.returncode != 0 or not _stdout(fragment):
        raise ServiceError(
            f"{UNIT} not installed: run scripts/install-service.sh first"
        )
    wanted_by = _install_wanted_by(_stdout(fragment))
    if TARGET not in wanted_by.split():
        raise ServiceError(
            f"{UNIT} is enabled for {wanted_by or 'no target'}, not {TARGET}; "
            "run scripts/install-service.sh to refresh the unit"
        )

    enabled_proc = _systemctl(run, "is-enabled", UNIT)
    enabled = _stdout(enabled_proc) or "unknown"
    enabled_now = enabled != "enabled"
    if enabled_now:
        enable = _systemctl(run, "enable", UNIT)
        if enable.returncode != 0:
            detail = _stdout(enable) or (enable.stderr or "").strip()
            raise ServiceError(
                f"could not enable {UNIT}" + (f": {detail}" if detail else "")
            )
        enabled = "enabled"

    active_proc = _systemctl(run, "is-active", UNIT)
    active = _stdout(active_proc) or "unknown"
    started_now = active not in {"active", "activating"}
    if started_now:
        _systemctl(run, "reset-failed", UNIT)  # best-effort: limpa start-limit
        start = _systemctl(run, "start", UNIT)
        if start.returncode != 0:
            detail = _stdout(start) or (start.stderr or "").strip()
            message = f"could not start {UNIT}"
            if detail:
                message += f": {detail}"
            raise ServiceError(f"{message}; see: {JOURNAL_HINT}")
        active = _stdout(_systemctl(run, "is-active", UNIT)) or "unknown"

    if active not in {"active", "activating"}:
        raise ServiceError(f"{UNIT} is {active} after start; see: {JOURNAL_HINT}")

    return ServiceResult(
        enabled=enabled,
        active=active,
        wanted_by=wanted_by,
        linger=linger(run),
        enabled_now=enabled_now,
        started_now=started_now,
    )


def log_to_journal(summary: str) -> None:
    """Espelha o resumo em `journalctl --user -t pwa-service` (best-effort)."""
    if shutil.which("systemd-cat") is None:
        return
    try:
        subprocess.run(
            ["systemd-cat", "-t", "pwa-service"],
            input=summary,
            text=True,
            check=False,
            capture_output=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        pass
