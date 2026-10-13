"""Serialização das operações sobre profiles (Fase 11, decisão F11-D1).

O adapter dispara `apply_state`/`lock_all` a partir de várias fontes
concorrentes — toggle de persona (`asyncio.to_thread`), SSE `/actions/apply`,
`/actions/retry`, `/actions/close` e o lock de shutdown — todas no mesmo
thread pool. Sem serialização, dois `lock_profile` do MESMO profile rodavam em
paralelo: ambos passavam na checagem `aes_path.exists()`, empacotavam a árvore
ao mesmo tempo e o último `encrypt_profile` SOBRESCRIA o `.aes` completo com um
pacote parcial (feito durante o `rmtree` do outro). O unlock seguinte restaurava
um perfil cortado — perda silenciosa de `cookies.sqlite` e de outros dados.

Garantias:
  * `threading.RLock` serializa as threads do processo;
  * `flock(LOCK_EX)` em `data/.op.lock` serializa entre processos (CLI × adapter);
  * aninhamento é seguro (o mesmo thread reentra no RLock e o mesmo fd não se
    auto-bloqueia no flock).
"""
import fcntl
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from pwm import config
from pwm.logging_config import get_logger

log = get_logger("oplock")

LOCK_FILENAME = ".op.lock"

_guard = threading.RLock()
_fd: int | None = None
_fd_path: Path | None = None


def _lock_path() -> Path:
    # Acesso dinâmico: respeita monkeypatch de DATA_DIR nos testes.
    return config.DATA_DIR / LOCK_FILENAME


def _open_fd(path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    return os.open(path, os.O_RDWR | os.O_CREAT, 0o600)


@contextmanager
def profile_ops() -> Iterator[None]:
    """Seção crítica de mutação de profiles (inter-thread e inter-processo)."""
    global _fd, _fd_path

    with _guard:
        path = _lock_path()
        if _fd is None or _fd_path != path:
            if _fd is not None:
                os.close(_fd)
            _fd = _open_fd(path)
            _fd_path = path

        fcntl.flock(_fd, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(_fd, fcntl.LOCK_UN)


def reset_for_tests() -> None:
    """Fecha o fd cacheado (sandbox de teste trocou DATA_DIR)."""
    global _fd, _fd_path
    if _fd is not None:
        try:
            os.close(_fd)
        except OSError:
            pass
    _fd = None
    _fd_path = None
