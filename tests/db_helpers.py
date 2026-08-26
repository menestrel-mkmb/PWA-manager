"""Fábricas de estado compartilhadas pelos guardas da Fase 2."""
from pathlib import Path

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
