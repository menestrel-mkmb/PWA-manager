"""Lock de manutenção e marker de recuperação (vault-n-backup-v4).

O lock de manutenção é um `flock` em `DATA_DIR/.maintenance.lock` com
metadados JSON. O `flock` é a exclusão real: cai junto com o processo, não
precisa de heartbeat para liberar. O JSON é metadado/observabilidade e serve
ao start para detectar lock de runtime antigo.

O marker (`DATA_DIR/.maintenance-state.json`) é separado: ele sobrevive ao
crash e diz à UI/CLI se a manutenção está `active`, `interrupted`, `failed`,
`completed`, `cancelled`, `restored` ou `discarded`. O start limpa o lock,
não o marker; um marker `active` com lock livre vira `interrupted`.

Regras (docs/plans/vault-n-backup-v4.md):
  * acquire timeout = 10 s; lease = 10 min; heartbeat = 2 min; max = 15 min;
  * nunca roubar lock vivo;
  * `active`/`interrupted`/`failed` bloqueiam todas as mutações;
  * leitura/status, unlock e as operações de recuperação são permitidas;
  * o thread que segura o lock entra em modo interno e não é bloqueado pelo
    guard (o switch chama funções de perfil/DB que mutam).
"""
from __future__ import annotations

import fcntl
import json
import os
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Self

from pwm import config
from pwm.errors import PwmError
from pwm.logging_config import get_logger

log = get_logger("maintenance")

LOCK_FILENAME = ".maintenance.lock"
MARKER_FILENAME = ".maintenance-state.json"
CANCEL_FILENAME = ".maintenance-cancel"

ACQUIRE_TIMEOUT = 10.0
LEASE_SECONDS = 600.0
HEARTBEAT_SECONDS = 120.0
MAX_HOLD_SECONDS = 900.0

BLOCKING_STATES = frozenset({"active", "interrupted", "failed"})
RECOVERY_STATES = frozenset({"interrupted", "failed"})

# runtime_id: nasce uma vez por processo (serviço ou CLI). O lock guarda o
# id do dono; um start novo vê um id diferente e, se o flock estiver livre,
# sabe que o lock é de uma execução antiga.
RUNTIME_ID = uuid.uuid4().hex

_INTERNAL = threading.local()


class MaintenanceError(PwmError):
    """Falha genérica do lock/marker."""

    code = "maintenance.error"


class MaintenanceLocked(MaintenanceError):
    """Outro processo/thread está com o lock de manutenção."""

    code = "maintenance.locked"

    def __init__(self, metadata: dict | None = None) -> None:
        self.metadata = metadata or {}
        state = self.metadata.get("state") or "active"
        phase = self.metadata.get("phase") or "?"
        super().__init__(
            f"Maintenance in progress ({state}, phase {phase}); "
            "wait or restart the service.",
            code=type(self).code,
            params={"state": state, "phase": phase},
        )


class MaintenanceBlocked(MaintenanceError):
    """Uma mutação foi recusada pelo marker/lock de manutenção."""

    code = "maintenance.blocked"

    def __init__(self, state: str, hint: str, metadata: dict | None = None) -> None:
        self.state = state
        self.hint = hint
        self.metadata = metadata or {}
        super().__init__(
            hint,
            code=type(self).code,
            params={"state": state},
        )


class MaintenanceLost(MaintenanceError):
    """O lock foi perdido/excedeu o tempo máximo; a operação deve abortar."""

    code = "maintenance.lost"


class MaintenanceCancelled(MaintenanceError):
    """Cancelamento cooperativo pedido antes do rekey."""

    code = "maintenance.cancelled"


def _now() -> str:
    return datetime.now(UTC).isoformat()


def lock_path() -> Path:
    return config.DATA_DIR / LOCK_FILENAME


def marker_path() -> Path:
    return config.DATA_DIR / MARKER_FILENAME


def cancel_path() -> Path:
    return config.DATA_DIR / CANCEL_FILENAME


def _read_json(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        if path.stat().st_size == 0:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        log.warning("unreadable maintenance file (%s): %s", path, e)
        return None
    return data if isinstance(data, dict) else None


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def _lock_blob(data: dict) -> bytes:
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _write_lock_fd(fd: int, data: dict) -> None:
    """Escreve metadados NO MESMO inode do flock.

    Não usar replace/rename aqui: trocar o inode faria o flock continuar no
    arquivo antigo e `lock_is_held()` abriria o novo sem lock.
    """
    blob = _lock_blob(data)
    os.ftruncate(fd, 0)
    os.lseek(fd, 0, os.SEEK_SET)
    os.write(fd, blob)
    os.fsync(fd)


def read_marker() -> dict | None:
    return _read_json(marker_path())


def write_marker(state: str, **fields: Any) -> dict:
    current = read_marker() or {}
    current.update(fields)
    current["state"] = state
    current["updated_at"] = _now()
    current.setdefault("runtime_id", RUNTIME_ID)
    _write_json(marker_path(), current)
    return current


def touch_marker(**fields: Any) -> None:
    """Atualiza o marker existente sem criar um novo (fases do switch)."""
    marker = read_marker()
    if not marker:
        return
    write_marker(str(marker.get("state") or "active"), **fields)


def clear_marker() -> None:
    try:
        marker_path().unlink(missing_ok=True)
        cancel_path().unlink(missing_ok=True)
    except OSError as e:
        log.warning("could not remove the marker: %s", e)


def read_lock() -> dict | None:
    return _read_json(lock_path())


def _boot_id() -> str:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return ""


def _open_lock_fd() -> int:
    path = lock_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    return os.open(path, os.O_RDWR | os.O_CREAT, 0o600)


def lock_is_held() -> bool:
    """True se um processo/thread tem o flock agora.

    Abre um fd novo e tenta LOCK_EX|LOCK_NB. Em Linux, flock é por open file
    description: um segundo fd do mesmo processo também conflita, então o
    holder precisa usar o bypass interno (`internal()`).
    """
    if not lock_path().exists():
        return False
    try:
        fd = _open_lock_fd()
    except OSError:
        return False
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


def _internal_depth() -> int:
    return int(getattr(_INTERNAL, "depth", 0) or 0)


@contextmanager
def internal() -> Iterator[None]:
    """Bypass do guard para o thread que executa a manutenção."""
    _INTERNAL.depth = _internal_depth() + 1
    try:
        yield
    finally:
        _INTERNAL.depth = _internal_depth() - 1


def guard_mutation(*, allow_recovery: bool = False) -> None:
    """Levanta MaintenanceBlocked se uma mutação não pode acontecer agora."""
    if _internal_depth() > 0:
        return
    marker = read_marker()
    state = (marker or {}).get("state")
    if state in BLOCKING_STATES:
        if allow_recovery and state in RECOVERY_STATES:
            return
        hint = {
            "active": "Password maintenance in progress; wait for it to complete.",
            "interrupted": (
                "Maintenance interrupted; resume or cancel before mutating."
            ),
            "failed": (
                "Maintenance failed; restore or discard the failure before "
                "any mutation."
            ),
        }.get(str(state), "Maintenance pending; resolve it before mutating.")
        raise MaintenanceBlocked(str(state), hint, marker)
    if lock_is_held():
        raise MaintenanceLocked(read_lock())


def mutation_blocked() -> bool:
    """True quando `guard_mutation()` recusaria uma mutação agora."""
    try:
        guard_mutation()
    except (MaintenanceBlocked, MaintenanceLocked):
        return True
    return False


def ensure_no_pending_marker() -> None:
    marker = read_marker()
    if marker and marker.get("state") in BLOCKING_STATES:
        raise MaintenanceBlocked(
            str(marker.get("state")),
            "Maintenance pending; resolve it before starting another.",
            marker,
        )


def reconcile_startup() -> dict | None:
    """Start do serviço: marker active + lock livre = interrupted.

    Não apaga o marker; a UI/CLI decidem retomar/restaurar/descartar.
    """
    marker = read_marker()
    if marker and marker.get("state") == "active" and not lock_is_held():
        marker = write_marker(
            "interrupted",
            interrupted_at=_now(),
            hint=(
                "The service restarted during maintenance. Resume or cancel "
                "before any mutation."
            ),
        )
        log.warning("interrupted maintenance detected on startup")
    return marker


def request_cancel(operation_id: str) -> bool:
    """Pede cancelamento cooperativo; o switch honra antes do rekey.

    Arquivo próprio (nunca reescreve o lock do heartbeat); o `operation_id`
    amarra o pedido à operação dona do lock.
    """
    meta = read_lock()
    if not meta or meta.get("operation_id") != operation_id:
        return False
    if not lock_is_held():
        return False
    _write_json(
        cancel_path(),
        {"operation_id": operation_id, "cancel_requested_at": _now()},
    )
    return True


def _cancel_requested(operation_id: str) -> bool:
    data = _read_json(cancel_path())
    return bool(data and data.get("operation_id") == operation_id)


def status() -> dict:
    marker = read_marker()
    meta = read_lock()
    held = lock_is_held()
    if marker and marker.get("state") == "active" and not held:
        # Marker ativo sem flock vivo: o processo morreu entre a escrita e o
        # release. O start normalmente reconcilia; o status também corrige.
        marker = write_marker(
            "interrupted",
            interrupted_at=_now(),
            hint=(
                "The service restarted during maintenance. Resume or cancel "
                "before any mutation."
            ),
        )
    state = (marker or {}).get("state") or ("active" if held else "idle")
    return {
        "state": state,
        "active": held,
        "phase": (marker or {}).get("phase") or (meta or {}).get("phase"),
        "operation_id": (marker or {}).get("operation_id")
        or (meta or {}).get("operation_id"),
        "backup_id": (marker or {}).get("backup_id"),
        "rekey_done": bool((marker or {}).get("rekey_done")),
        "admin_changed": bool((marker or {}).get("admin_changed")),
        "expires_at": (meta or {}).get("expires_at"),
        "owner": (meta or {}).get("owner"),
        "hint": (marker or {}).get("hint"),
    }


class MaintenanceLock:
    """Handle do lock; use como context manager ou `acquire()`/`release()`."""

    def __init__(self, fd: int, metadata: dict) -> None:
        self._fd = fd
        self._metadata = dict(metadata)
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._lost = False
        self._thread: threading.Thread | None = None
        self._acquired = time.monotonic()

    @property
    def metadata(self) -> dict:
        with self._lock:
            return dict(self._metadata)

    @property
    def operation_id(self) -> str:
        return str(self.metadata.get("operation_id") or "")

    @property
    def backup_id(self) -> str | None:
        return self.metadata.get("backup_id")

    def update(self, **fields: Any) -> dict:
        with self._lock:
            self._metadata.update(fields)
            self._metadata["heartbeat_at"] = _now()
            self._metadata["expires_at"] = _iso_after(LEASE_SECONDS)
            _write_lock_fd(self._fd, self._metadata)
            return dict(self._metadata)

    def check(self, phase: str | None = None) -> None:
        """Aborta se o lock foi perdido, estourou ou foi cancelado."""
        with self._lock:
            if self._lost or time.monotonic() - self._acquired > MAX_HOLD_SECONDS:
                raise MaintenanceLost(
                    "Maintenance exceeded the maximum time; the lock was released."
                )
            if _cancel_requested(self.operation_id) and phase in (
                None, "prepared", "decrypt"
            ):
                raise MaintenanceCancelled("Maintenance cancelled.")
            # Depois do rekey, cancelar é inseguro: ignora o pedido e
            # conclui/recovery.

    def request_cancel(self) -> bool:
        with self._lock:
            if self._lost:
                return False
            _write_json(
                cancel_path(),
                {
                    "operation_id": self.operation_id,
                    "cancel_requested_at": _now(),
                },
            )
            return True

    def _heartbeat(self) -> None:
        while not self._stop.wait(HEARTBEAT_SECONDS):
            with self._lock:
                if self._stop.is_set():
                    return
                if time.monotonic() - self._acquired > MAX_HOLD_SECONDS:
                    self._lost = True
                    self._metadata["state"] = "expired"
                    _write_lock_fd(self._fd, self._metadata)
                    log.warning("maintenance lock expired (max hold)")
                    return
                self._metadata["heartbeat_at"] = _now()
                self._metadata["expires_at"] = _iso_after(LEASE_SECONDS)
                try:
                    _write_lock_fd(self._fd, self._metadata)
                except OSError as e:
                    log.warning("lock heartbeat failed: %s", e)

    def _start_heartbeat(self) -> None:
        self._thread = threading.Thread(
            target=self._heartbeat, name="pwm-maintenance-heartbeat", daemon=True
        )
        self._thread.start()

    def release(self, *, state: str | None = None) -> None:
        self._stop.set()
        try:
            cancel_path().unlink(missing_ok=True)
        except OSError:
            pass
        with self._lock:
            if state:
                self._metadata["state"] = state
                self._metadata["released_at"] = _now()
                try:
                    _write_lock_fd(self._fd, self._metadata)
                except OSError as e:
                    log.debug("could not write the lock release: %s", e)
        try:
            fcntl.flock(self._fd, fcntl.LOCK_UN)
        finally:
            os.close(self._fd)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.release()


def _iso_after(seconds: float) -> str:
    from datetime import timedelta

    return (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat()


def acquire(
    *,
    operation: str = "password_switch",
    operation_id: str,
    backup_id: str | None = None,
    owner: str = "adapter",
    timeout: float = ACQUIRE_TIMEOUT,
) -> MaintenanceLock:
    """Adquire o flock com timeout e grava os metadados da manutenção."""
    deadline = time.monotonic() + max(0.0, timeout)
    fd = _open_lock_fd()
    acquired = False
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            acquired = True
            break
        except OSError:
            if time.monotonic() >= deadline:
                os.close(fd)
                raise MaintenanceLocked(read_lock()) from None
            time.sleep(0.05)
    if not acquired:  # pragma: no cover - defensivo
        os.close(fd)
        raise MaintenanceLocked(read_lock())
    cancel_path().unlink(missing_ok=True)
    old = read_lock() or {}
    try:
        generation = int(old.get("generation", 0)) + 1
    except (TypeError, ValueError):
        generation = 1
    metadata = {
        "runtime_id": RUNTIME_ID,
        "operation_id": operation_id,
        "generation": generation,
        "owner": owner,
        "pid": os.getpid(),
        "boot_id": _boot_id(),
        "operation": operation,
        "phase": "prepared",
        "state": "active",
        "acquired_at": _now(),
        "heartbeat_at": _now(),
        "expires_at": _iso_after(LEASE_SECONDS),
        "backup_id": backup_id,
    }
    _write_lock_fd(fd, metadata)
    lock = MaintenanceLock(fd, metadata)
    lock._start_heartbeat()
    log.info(
        "maintenance lock acquired (op=%s, gen=%s)", operation_id, generation
    )
    return lock
