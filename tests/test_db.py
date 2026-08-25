import sqlite3
import pytest

import pwm.db as db
from pwm.db import (
    SCHEMA_VERSION,
    get_connection,
    initialize_db,
    get_runtime_state,
    set_runtime_state,
)

EXPECTED_TABLES = {"personas", "sites", "persona_sites", "runtime_state", "desktop_files"}


def test_schema_complete(app_env):
    initialize_db()
    with get_connection() as conn:
        names = {r["name"] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )}
    assert names == EXPECTED_TABLES


def test_schema_version_recorded(app_env):
    initialize_db()
    with get_connection() as conn:
        assert db._get_schema_version(conn) == SCHEMA_VERSION


def test_initialize_is_idempotent(app_env):
    initialize_db()
    initialize_db()  # segunda passada não duplica tabelas nem regrede versão
    with get_connection() as conn:
        assert db._get_schema_version(conn) == SCHEMA_VERSION


def test_foreign_keys_actually_enforced(app_env):
    """Guarda do fix de PRAGMA por conexão: FK precisa valer FORA do init também."""
    initialize_db()
    with pytest.raises(sqlite3.IntegrityError):
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO persona_sites (persona_id, app_id) VALUES ('ghost', 'nope')"
            )


def test_wal_mode_active(app_env):
    initialize_db()
    with get_connection() as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_runtime_state_roundtrip_and_overwrite(app_env):
    initialize_db()
    assert get_runtime_state("missing") is None
    set_runtime_state("key", {"v": 1})
    set_runtime_state("key", {"v": 2})  # INSERT OR REPLACE deve sobrescrever
    assert get_runtime_state("key") == {"v": 2}
