import json
import sqlite3
from collections.abc import Generator
from contextlib import contextmanager

from pwm.config import DB_PATH, ensure_directories

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS personas (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    enabled BOOLEAN DEFAULT 0,
    sort_order INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS sites (
    app_id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL,
    name TEXT NOT NULL,
    url TEXT NOT NULL,
    icon_url TEXT,
    source TEXT CHECK(source IN ('manager', 'external', 'imported')) DEFAULT 'manager',
    last_seen TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS persona_sites (
    persona_id TEXT REFERENCES personas(id) ON DELETE CASCADE,
    app_id TEXT REFERENCES sites(app_id) ON DELETE CASCADE,
    PRIMARY KEY (persona_id, app_id)
);

CREATE TABLE IF NOT EXISTS runtime_state (
    key TEXT PRIMARY KEY,
    value TEXT,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS desktop_files (
    app_id TEXT PRIMARY KEY REFERENCES sites(app_id),
    original_name TEXT NOT NULL,
    is_hidden BOOLEAN DEFAULT 0,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
"""

SCHEMA_VERSION = 1
# Migrações ordenadas: cada entrada eleva o schema à versão do seu índice (1-based).
# Evolução futura: adicionar novas entradas ao final; nunca editar as já aplicadas.
MIGRATIONS: list[str] = [SCHEMA_SQL]


@contextmanager
def get_connection() -> Generator[sqlite3.Connection, None, None]:
    """Context manager seguro para conexões SQLite."""
    ensure_directories()
    conn = sqlite3.connect(str(DB_PATH), isolation_level=None)
    conn.row_factory = sqlite3.Row
    # PRAGAs são por conexão: aplicar em toda abertura, não só no init
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    try:
        yield conn
    finally:
        conn.close()


def _get_schema_version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def initialize_db():
    """Aplica migrações pendentes em ordem. Idempotente."""
    ensure_directories()
    with get_connection() as conn:
        current = _get_schema_version(conn)
        for version, migration_sql in enumerate(MIGRATIONS, start=1):
            if version <= current:
                continue
            conn.executescript(migration_sql)
            # PRAGMA não aceita bind params; valor vem de constante interna
            conn.execute(f"PRAGMA user_version = {version}")


def get_runtime_state(key: str) -> dict | None:
    with get_connection() as conn:
        row = conn.execute("SELECT value FROM runtime_state WHERE key = ?", (key,)).fetchone()
        return json.loads(row["value"]) if row else None


def set_runtime_state(key: str, value: dict):
    with get_connection() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO runtime_state (key, value) VALUES (?, ?)",
            (key, json.dumps(value))
        )
