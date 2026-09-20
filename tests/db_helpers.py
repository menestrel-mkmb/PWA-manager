"""Fábricas de estado compartilhadas pelos guardas da Fase 2."""
import fcntl
import os
from pathlib import Path
from typing import Self

from pwm.db import get_connection, initialize_db


def init_db() -> None:
    initialize_db()


def add_persona(
    pid: str, name: str | None = None, enabled: bool = True, sort: int = 0
) -> None:
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO personas (id, name, enabled, sort_order) VALUES (?, ?, ?, ?)",
            (pid, name or pid.title(), int(enabled), sort),
        )


def add_site(app_id: str, name: str = "Site", url: str | None = None) -> None:
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO sites (app_id, profile_id, name, url) VALUES (?, ?, ?, ?)",
            (app_id, f"profile-{app_id}", name, url or f"https://{app_id}.example"),
        )


def assign(persona_id: str, app_id: str) -> None:
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO persona_sites (persona_id, app_id) VALUES (?, ?)",
            (persona_id, app_id),
        )


def make_profile(base_dir: Path, pid: str, content: str = 'pref("x", 1);\n') -> Path:
    d = base_dir / pid
    d.mkdir(parents=True)
    (d / "user.js").write_text(content)
    return d


class InUse:
    """Simula app aberto segurando flock REAL em `.parentlock` (Fase 8, F8-D1).

    Um `.parentlock` vazio NÃO é sinal de uso (o firefoxpwa o deixa para trás);
    uso real = flock exclusivo segurado por outro fd. Ao sair do contexto o
    flock é liberado, como o usuário fechando o app.
    """

    def __init__(self, profile_dir: Path):
        self.profile_dir = profile_dir
        self.fd: int | None = None

    def __enter__(self) -> Self:
        lock = self.profile_dir / ".parentlock"
        lock.write_text("")
        self.fd = os.open(lock, os.O_RDWR)
        fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return self

    def __exit__(self, *_exc) -> None:
        if self.fd is not None:
            fcntl.flock(self.fd, fcntl.LOCK_UN)
            os.close(self.fd)
            self.fd = None
