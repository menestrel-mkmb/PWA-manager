"""Serialização das operações sobre profiles (Fase 11, decisão F11-D1).

O adapter dispara `apply_state`/`lock_all` a partir de várias fontes
concorrentes — toggle de persona (`asyncio.to_thread`), SSE `/actions/apply`,
`/actions/retry`, `/actions/close` e o lock de shutdown — todas no mesmo
thread pool. Sem serialização, dois `lock_profile` do MESMO profile rodavam em
paralelo: ambos passavam na checagem `aes_path.exists()`, empacotavam a árvore
ao mesmo tempo e o último `encrypt_profile` SOBRESCREVIA o `.aes` completo com um
pacote parcial (feito durante o `rmtree` do outro). O unlock seguinte restaurava
um perfil cortado — perda silenciosa de `cookies.sqlite` e de outros dados.

Garantias:
  * `threading.RLock` serializa as threads do processo;
  * `flock(LOCK_EX)` em `data/.op.lock` serializa entre processos (CLI × adapter);
  * aninhamento é seguro: o mesmo thread reentra no RLock, o `flock` é
    adquirido/liberado SÓ na transição 0↔1 da profundidade (a chamada interna
    não solta o lock da externa).

Fase 3 do plano docs/plans/fix-abba.md — watchdog/timeout (nunca espera
infinita): `profile_ops(timeout=...)` estoura em `OpLockTimeout` (as rotas
interativas traduzem em 409 e o usuário tenta de novo) e esperas/posse
longas viram WARNING — sem isso um travamento vira espera sem falha nem
retry. `timeout=None` (default) mantém o comportamento histórico de espera
infinita para os fluxos longos (apply SSE, secure-lock).
"""
import fcntl
import inspect
import os
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from pwm import config
from pwm.logging_config import get_logger

log = get_logger("oplock")

LOCK_FILENAME = ".op.lock"

# Watchdog (Fase 3/F4): limiares em segundos; parametrizáveis nos testes.
_WAIT_WARN_S = 2.0   # espera até obter o lock > isso → WARNING
_HOLD_WARN_S = 5.0   # posse do lock > isso → WARNING (reconstrução de incidente)
_POLL_S = 0.05       # granularidade do poll do flock quando há timeout
# Timeout padrão das rotas interativas (falha → 409 → novo clique).
INTERACTIVE_OPS_TIMEOUT = 10.0

_guard = threading.RLock()
_local = threading.local()
_fd: int | None = None
_fd_path: Path | None = None


class OpLockTimeout(TimeoutError):
    """Não obteve `profile_ops` dentro do timeout — rota interativa vira 409."""

    def __init__(self, timeout: float) -> None:
        super().__init__(
            "Another profile operation is in progress (apply/lock running) - "
            f"could not enter within {timeout:.1f}s. Try again."
        )


def _caller_name() -> str:
    """Nome da função que abriu o `profile_ops` (atravessa o contextmanager)."""
    frame = inspect.currentframe()
    assert frame is not None
    frame = frame.f_back
    skip = {"profile_ops", "__enter__", "__exit__"}
    while frame is not None and frame.f_code.co_name in skip:
        frame = frame.f_back
    name = frame.f_code.co_name if frame else "?"
    del frame
    return name


def _lock_path() -> Path:
    # Acesso dinâmico: respeita monkeypatch de DATA_DIR nos testes.
    return config.DATA_DIR / LOCK_FILENAME


def _open_fd(path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    return os.open(path, os.O_RDWR | os.O_CREAT, 0o600)


@contextmanager
def profile_ops(*, timeout: float | None = None) -> Iterator[None]:
    """Seção crítica de mutação de profiles (inter-thread e inter-processo).

    `timeout`: segundos para obter o lock; estourou → `OpLockTimeout`.
    `None` (default) = espera infinita — fluxos longos (apply SSE, lock de
    logout) que não têm retry.
    """
    global _fd, _fd_path

    started = time.monotonic()
    deadline = None if timeout is None else started + timeout
    # Só usado no caminho com timeout (é o valor que messageia o 409).
    limit: float = 0.0 if timeout is None else timeout

    def _remaining() -> float:
        assert deadline is not None
        return deadline - time.monotonic()

    acquired_guard = False
    fd: int | None = None
    try:
        # 1. RLock do processo (reentrante no mesmo thread).
        if deadline is None:
            _guard.acquire()
        else:
            remaining = _remaining()
            if remaining > 0:
                ok = _guard.acquire(timeout=remaining)
            else:
                ok = _guard.acquire(blocking=False)
            if not ok:
                raise OpLockTimeout(limit)
        acquired_guard = True

        depth = int(getattr(_local, "depth", 0) or 0)
        if depth == 0:
            path = _lock_path()
            if _fd is None or _fd_path != path:
                if _fd is not None:
                    os.close(_fd)
                _fd = _open_fd(path)
                _fd_path = path
            fd = _fd

            # 2. flock inter-processos: bloqueante sem timeout; LOCK_NB em poll
            #    até o deadline com timeout (nunca espera infinita).
            if deadline is None:
                fcntl.flock(fd, fcntl.LOCK_EX)
            else:
                while True:
                    try:
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except OSError:
                        remaining = _remaining()
                        if remaining <= 0:
                            raise OpLockTimeout(limit)
                        time.sleep(min(_POLL_S, remaining))

            waited = time.monotonic() - started
            if waited > _WAIT_WARN_S:
                log.warning(
                    "Waiting for profile_ops for %.1fs (%s)", waited, _caller_name()
                )
        _local.depth = depth + 1
        held_start = time.monotonic()
        try:
            yield
        finally:
            _local.depth = depth
            if depth == 0:
                assert fd is not None
                fcntl.flock(fd, fcntl.LOCK_UN)
                held = time.monotonic() - held_start
                if held > _HOLD_WARN_S:
                    log.warning(
                        "profile_ops held for %.1fs (%s)", held, _caller_name()
                    )
    finally:
        if acquired_guard:
            _guard.release()


