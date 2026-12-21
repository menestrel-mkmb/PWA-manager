"""Regressões da auditoria ponytail (achado 1): lock entre processos.

`profile_ops()` é reentrante (RLock) e por isso era usado aninhado por
`apply_state`/`scripts._mutate`. A saída da chamada interna soltava o
`flock` que a externa ainda precisava segurar.
"""
import subprocess
import sys

from pwm import oplock

_PROBE = """
import fcntl, os, sys
fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600)
try:
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    print("blocked")
else:
    print("acquired")
finally:
    os.close(fd)
"""


def test_nested_profile_ops_holds_interprocess_flock(app_env):
    lock_path = app_env / ".op.lock"
    with oplock.profile_ops():
        with oplock.profile_ops():
            pass
        out = subprocess.run(
            [sys.executable, "-c", _PROBE, str(lock_path)],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    assert out.stdout.strip() == "blocked", (
        "audit #1: nested profile_ops released the inter-process flock"
    )
