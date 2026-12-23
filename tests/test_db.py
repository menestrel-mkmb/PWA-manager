import sqlite3

import pytest

from pwm import db
from pwm.db import (
    SCHEMA_VERSION,
    get_connection,
    get_runtime_state,
    initialize_db,
    set_runtime_state,
)

EXPECTED_TABLES = {
    "personas", "sites", "persona_sites", "runtime_state", "desktop_files",
    "scripts",  # v2 — aba Scripts (docs/scripts-tab.md)
    "quarantine_index",  # v5 — índice das Cópias de Quarentena
}


def test_schema_complete(app_env):
    initialize_db()
    with get_connection() as conn:
        names = {r["name"] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )}
    assert names == EXPECTED_TABLES


def test_builtin_scripts_seeded_once(app_env):
    """Seeds da migração v2: prefs validas e idempotência de segunda passada."""
    import json

    initialize_db()
    initialize_db()  # idempotente: não duplica nem re-insere apagados

    with get_connection() as conn:
        rows = conn.execute("SELECT id, prefs FROM scripts").fetchall()
    assert {r["id"] for r in rows} == {"seed-permissoes", "seed-cache-50mb"}
    for r in rows:
        prefs = json.loads(r["prefs"])
        assert prefs, "script seed sem prefs"
        for p in prefs:
            assert p["key"] and isinstance(p["value"], (bool, int, str))


def test_seed_titles_are_english_and_migration_preserves_edits(app_env):
    initialize_db()
    with get_connection() as conn:
        titles = {
            r["id"]: r["title"]
            for r in conn.execute("SELECT id, title FROM scripts")
        }
        assert titles["seed-permissoes"].startswith("Block permissions")
        assert titles["seed-cache-50mb"] == "Disk cache limited to 50 MB"
        conn.execute(
            "UPDATE scripts SET title = 'My script' WHERE id = 'seed-permissoes'"
        )
        conn.execute(
            "UPDATE scripts SET title = 'Cache de disco limitado a 50 MB' "
            "WHERE id = 'seed-cache-50mb'"
        )
        conn.execute("PRAGMA user_version = 2")

    initialize_db()
    with get_connection() as conn:
        titles = {
            r["id"]: r["title"]
            for r in conn.execute("SELECT id, title FROM scripts")
        }
    assert titles["seed-permissoes"] == "My script"
    assert titles["seed-cache-50mb"] == "Disk cache limited to 50 MB"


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
    with pytest.raises(sqlite3.IntegrityError), get_connection() as conn:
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


def test_managed_identity_namespaces_are_distinct(app_env):
    """Fase 6/D3: personas e profiles reais têm namespaces distintos.

    `data/profiles/` é keyed por persona; o store real do firefoxpwa é
    keyed por sites.profile_id. As duas funções não devem se misturar.
    """
    from db_helpers import add_persona, add_site

    initialize_db()
    add_persona("pessoa1")
    add_site("app1", name="App")
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id = 'REAL_ULID' WHERE app_id = 'app1'")

    assert db.managed_persona_ids() == {"pessoa1"}
    assert db.managed_profile_ids() == {"REAL_ULID"}


def test_managed_profile_ids_ignores_empty(app_env):
    from db_helpers import add_site

    initialize_db()
    add_site("app1")
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id = '' WHERE app_id = 'app1'")

    assert db.managed_profile_ids() == set()
