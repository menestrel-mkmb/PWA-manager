"""Fase 6 do plano docs/plans/fix-abba.md — guard global do ciclo de conexão,
watchdog/timeout do `profile_ops`, event loop sem I/O síncrono, logs de fase e
prova de chave em streaming.

Alarme de tempo em tudo que pode pendurar: um deadlock falha o teste por
`join`/`wait` em vez de travar o pytest (o ABBA pré-fix pendurava para sempre).
"""
import asyncio
import logging
import sqlite3
import threading
import time

import pytest
from db_helpers import init_db

from pwm import db, oplock, session, vault
from pwm.crypto import encrypt_profile
from pwm.db import get_connection


async def _auth_async(client) -> None:
    import base64

    await client.post("/api/auth/login", json={"password": "testpw"})
    key_b64 = base64.b64encode(b"\x02" * 32).decode()
    r = await client.post("/api/auth/unlock", json={"aes_key_b64": key_b64})
    assert r.status_code == 204


def _cipher_db() -> bytes:
    """DB migrado para SQLCipher com a chave de páginas na RAM (pós-unlock)."""
    init_db()
    vault.load_or_create_vault()
    key = vault.derive_vault_key(b"mestra")
    db.set_database_key(db.derive_db_key(key))
    db.migrate_db_to_cipher(key)
    return key


# ------------------------------------------------------------------ Fase 1
# Guard global do ciclo de conexão (serializa open/close do SQLCipher).


def test_get_connection_serializes_threads(app_env):
    """Thread B só entra depois que A sai do `with get_connection()`."""
    init_db()
    inside = threading.Event()
    release = threading.Event()
    waiter_entered = threading.Event()

    def holder():
        with get_connection():
            inside.set()
            release.wait(timeout=10)

    def waiter():
        inside.wait(timeout=10)
        with get_connection():
            waiter_entered.set()

    ta = threading.Thread(target=holder)
    tb = threading.Thread(target=waiter)
    ta.start()
    tb.start()
    try:
        assert inside.wait(timeout=5), "holder não entrou"
        assert not waiter_entered.wait(timeout=0.3), (
            "thread B entrou com A ainda dentro: guard não serializou"
        )
    finally:
        release.set()
    ta.join(timeout=5)
    tb.join(timeout=5)
    assert not ta.is_alive(), "holder pendurou (join estourou)"
    assert not tb.is_alive(), "waiter pendurou (join estourou)"
    assert waiter_entered.is_set()


def test_stress_open_close_cipher(app_env):
    """8 threads × 20 ciclos open/close no DB cipher — alarma de 30 s.

    Pré-fix esta é a corrida que reproduzia o ABBA do VFS do SQLCipher.
    """
    _cipher_db()
    n_threads, cycles = 8, 20
    barrier = threading.Barrier(n_threads)
    errors: list[BaseException] = []

    def worker():
        try:
            barrier.wait(timeout=10)
            for _ in range(cycles):
                with get_connection() as conn:
                    assert conn.execute("SELECT 1").fetchone()[0] == 1
        except BaseException as e:  # noqa: BLE001 — coleta para o assert final
            errors.append(e)

    threads = [threading.Thread(target=worker) for _ in range(n_threads)]
    for t in threads:
        t.start()
    deadline = time.monotonic() + 30
    for t in threads:
        t.join(timeout=max(0.01, deadline - time.monotonic()))
    assert not errors, f"falhas na corrida open/close: {errors}"
    assert all(not t.is_alive() for t in threads), (
        "alarme de 30 s: stress pendurou (ABBA de volta?)"
    )


def test_connection_closed_on_exit(app_env):
    """Invariante: nada de conexão persistente em RAM entre operações."""
    init_db()
    with get_connection() as conn:
        conn.execute("SELECT 1").fetchone()
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")
    with get_connection() as conn2:  # nova chamada reabre normalmente
        assert conn2.execute("SELECT 1").fetchone()[0] == 1


def test_profile_ops_before_connection_is_the_safe_order(app_env):
    """Ordem documentada `profile_ops -> get_connection` não pode pendurar.

    A ordem inversa é proibida por convenção (ver comentário do `_conn_guard`
    em pwm/db.py): o aninhamento legítimo é o lock de perfis por fora.
    """
    init_db()
    done = threading.Event()

    def run():
        with oplock.profile_ops(), get_connection() as conn:
            conn.execute("SELECT 1").fetchone()
        done.set()

    t = threading.Thread(target=run, daemon=True)
    t.start()
    assert done.wait(timeout=5), "ordem `profile_ops -> get_connection` pendurou"


# ------------------------------------------------------------------ Fase 2
# Event loop nunca executa FS/DB síncrono.


async def test_event_loop_responsive_during_sync(client, api_env, monkeypatch):
    """Com `run_sync` dormindo, outro endpoint responde DURANTE o sleep."""
    init_db()
    await _auth_async(client)

    started = threading.Event()

    def slow_sync(live_config_path=None):
        started.set()
        time.sleep(1.5)
        from pwm.sync import SyncReport

        return SyncReport()

    monkeypatch.setattr("adapter.routes.recovery.run_sync", slow_sync)
    monkeypatch.setattr("adapter.routes.system.run_sync", slow_sync)

    slow = asyncio.create_task(client.get("/api/recovery/manifest"))
    assert await asyncio.to_thread(started.wait, 5), "run_sync lento não iniciou"

    t0 = time.monotonic()
    resp = await client.get("/api/status")
    elapsed = time.monotonic() - t0

    assert resp.status_code == 200
    assert elapsed < 1.0, (
        f"event loop bloqueado: /status levou {elapsed:.2f}s com run_sync inline"
    )
    assert (await slow).status_code == 200


# ------------------------------------------------------------------ Fase 3
# Watchdog: timeout vira 409; esperas longas viram WARNING.


def test_profile_ops_timeout_raises_oplock_timeout(app_env):
    init_db()
    held = threading.Event()

    def holder():
        with oplock.profile_ops():
            held.set()
            time.sleep(0.3)

    t = threading.Thread(target=holder)
    t.start()
    assert held.wait(timeout=5)
    try:
        with pytest.raises(oplock.OpLockTimeout), oplock.profile_ops(timeout=0.1):
            pass
    finally:
        t.join(timeout=5)
    assert not t.is_alive()


def test_profile_ops_without_timeout_waits(app_env):
    """`None` (apply SSE, secure-lock) mantém a espera cooperativa infinita."""
    init_db()
    held = threading.Event()

    def holder():
        with oplock.profile_ops():
            held.set()
            time.sleep(0.25)

    t = threading.Thread(target=holder)
    t.start()
    assert held.wait(timeout=5)
    entered = threading.Event()
    t0 = time.monotonic()
    with oplock.profile_ops():
        entered.set()
    assert entered.is_set()
    assert time.monotonic() - t0 >= 0.1, "não esperou o lock ser liberado"
    t.join(timeout=5)


async def test_interactive_resolve_returns_409_on_lock_timeout(
    client, api_env, monkeypatch
):
    """Rota interativa: `profile_ops` ocupado > timeout → 409 (novo clique)."""
    init_db()
    (api_env / "profiles" / "stray").mkdir()
    await _auth_async(client)

    monkeypatch.setattr(oplock, "INTERACTIVE_OPS_TIMEOUT", 0.2)

    held = threading.Event()
    release = threading.Event()

    def holder():
        with oplock.profile_ops():
            held.set()
            release.wait(timeout=10)

    t = threading.Thread(target=holder, daemon=True)
    t.start()
    try:
        assert held.wait(timeout=5)
        resp = await client.post(
            "/api/recovery/resolve",
            json={
                "type": "unmanaged_decrypted",
                "entity_id": "stray",
                "action": "archive",
            },
        )
    finally:
        release.set()
        t.join(timeout=5)

    assert resp.status_code == 409
    assert "tente novamente" in resp.json()["detail"]["message"].lower()


async def test_interactive_restore_returns_409_on_lock_timeout(
    client, api_env, monkeypatch
):
    """O batch de restore propaga `OpLockTimeout` (não engole em `failed`)."""
    init_db()
    await _auth_async(client)

    from pwm import profiles_io

    # `.aes` do namespace real presente: o fluxo chega ao `profile_ops`
    # antes de qualquer decifragem.
    archive = profiles_io.archive_path("P1")
    archive.parent.mkdir(parents=True, exist_ok=True)
    archive.write_bytes(b"\x00" * 64)

    monkeypatch.setattr(oplock, "INTERACTIVE_OPS_TIMEOUT", 0.2)

    held = threading.Event()
    release = threading.Event()

    def holder():
        with oplock.profile_ops():
            held.set()
            release.wait(timeout=10)

    t = threading.Thread(target=holder, daemon=True)
    t.start()
    try:
        assert held.wait(timeout=5)
        resp = await client.post(
            "/api/actions/restore", json={"profile_ids": ["P1"]}
        )
    finally:
        release.set()
        t.join(timeout=5)

    assert resp.status_code == 409
    assert "tente novamente" in resp.json()["detail"]["message"].lower()


def test_wait_warnings_are_logged(app_env, monkeypatch, caplog):
    """Espera > limiar em `profile_ops`/`_conn_guard` sai em WARNING."""
    init_db()
    monkeypatch.setattr(oplock, "_WAIT_WARN_S", 0.05)
    monkeypatch.setattr(db, "_CONN_WAIT_WARN_S", 0.05)

    # profile_ops
    ops_held = threading.Event()

    def ops_holder():
        with oplock.profile_ops():
            ops_held.set()
            time.sleep(0.3)

    t = threading.Thread(target=ops_holder)
    t.start()
    assert ops_held.wait(timeout=5)
    with caplog.at_level(logging.WARNING, logger="pwm.oplock"), oplock.profile_ops():
        pass
    t.join(timeout=5)
    assert any(
        "Waiting for profile_ops" in r.getMessage() for r in caplog.records
    ), "espera longa do profile_ops não gerou WARNING"

    # _conn_guard
    conn_held = threading.Event()

    def conn_holder():
        with get_connection():
            conn_held.set()
            time.sleep(0.3)

    tc = threading.Thread(target=conn_holder)
    tc.start()
    assert conn_held.wait(timeout=5)
    with (
        caplog.at_level(logging.WARNING, logger="pwm.db"),
        get_connection() as conn,
    ):
        conn.execute("SELECT 1").fetchone()
    tc.join(timeout=5)
    assert any(
        "Waiting for _conn_guard" in r.getMessage() for r in caplog.records
    ), "espera longa do _conn_guard não gerou WARNING"


# ------------------------------------------------------------------ Fase 4
# Logs de fase (empacotando/extraindo) em INFO, com contagem e duração.


def test_phase_logs_of_profile_ops(app_env, caplog):
    init_db()
    key = b"\x05" * 32

    from pwm import profiles_io
    from pwm.config import PROFILES_DIR

    manager_dir = PROFILES_DIR / "stray"
    manager_dir.mkdir()
    (manager_dir / "user.js").write_text('pref("x", 1);\n')

    real_dir = profiles_io.REAL_PROFILES_DIR / "P1"
    real_dir.mkdir()
    (real_dir / "user.js").write_text('pref("y", 2);\n')

    with caplog.at_level(logging.INFO, logger="pwm.session"):
        assert session.archive_profile("stray", key) is not None
        session.restore_profile("stray", key)
        assert session.lock_profile("P1", key).status == "locked"
        assert session.unlock_profile("P1", key).status == "unlocked"

    messages = [r.getMessage() for r in caplog.records]

    def has(*parts: str) -> bool:
        return any(all(p in m for p in parts) for m in messages)

    assert has("Arquivando perfil stray:", "arquivos", "MB")
    assert has("Perfil stray arquivado", "MB", "s)")
    assert has("Extraindo perfil stray")
    assert has("Perfil restaurado:", "arquivos", "s)")
    assert has("Empacotando perfil P1:", "arquivos", "MB")
    assert has("Profile real criptografado: P1 (", "MB", "s)")
    assert has("Extraindo perfil P1 (", "MB")
    assert has("Profile real descriptografado: P1 (", "arquivos extraídos", "s)")


# ------------------------------------------------------------------ Fase 5
# Prova de chave em streaming (sem plaintext materializado em RAM).


def test_key_opens_any_archive_is_streaming(app_env, monkeypatch, tmp_path):
    key = b"\x09" * 32
    wrong = b"\x08" * 32
    aes_path = tmp_path / "probe.aes"
    encrypt_profile(b"payload" * 1000, key, aes_path)

    def boom(*args, **kwargs):
        raise AssertionError(
            "decrypt_profile (one-shot em RAM) não pode ser chamado na prova"
        )

    monkeypatch.setattr(vault, "decrypt_profile", boom)

    assert vault.key_opens_any_archive(key, [aes_path]) is True
    assert vault.key_opens_any_archive(wrong, [aes_path]) is False
