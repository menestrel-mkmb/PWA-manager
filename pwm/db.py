import json
import os
import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from pwm.config import DB_PATH, ensure_directories
from pwm.logging_config import get_logger

log = get_logger("db")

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


# ------------------------------------------------------------------
# Integridade e backup (Fase 5)
# ------------------------------------------------------------------

def verify_integrity() -> dict:
    """PRAGMA quick_check + foreign_key_check + versão de schema."""
    ensure_directories()
    report: dict = {"ok": False, "path": str(DB_PATH)}
    if not DB_PATH.exists() or DB_PATH.stat().st_size == 0:
        report.update({"quick_check": "missing", "fk_violations": -1})
        return report

    try:
        with get_connection() as conn:
            quick = conn.execute("PRAGMA quick_check").fetchone()[0]
            fk = 0
            if quick == "ok":
                fk = len(conn.execute("PRAGMA foreign_key_check").fetchall())
            version = _get_schema_version(conn)
    except sqlite3.DatabaseError as e:
        log.error("DB ilegível: %s", e)
        return {"ok": False, "quick_check": f"error: {e}",
                "fk_violations": -1, "path": str(DB_PATH)}

    report.update({
        "quick_check": quick,
        "fk_violations": fk,
        "schema_version": version,
    })
    report["ok"] = (
        quick == "ok"
        and fk == 0
        and 1 <= version <= SCHEMA_VERSION
    )
    if report["ok"]:
        log.info("DB integrity: OK (schema v%d)", version)
    else:
        log.error("DB integrity FALHOU: %s", report)
    return report


def backup_db(dest: Path | None = None) -> Path:
    """Cópia consistente do DB (sqlite backup API) para backups/."""
    import datetime as _dt

    ensure_directories()
    from pwm.config import BACKUP_DIR

    BACKUP_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    ts = _dt.datetime.now(_dt.UTC).strftime("%Y%m%d_%H%M%S")
    dest = dest or (BACKUP_DIR / f"persona_manager.{ts}.db")

    src = sqlite3.connect(str(DB_PATH))
    dst = sqlite3.connect(str(dest))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()

    os.chmod(dest, 0o600)  # metadados em claro: acesso restrito ao dono
    return dest
