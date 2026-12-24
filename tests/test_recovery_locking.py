"""Manual recovery resolvers serialize on profile_ops and honor timeout."""
import base64
import threading
import time
from contextlib import contextmanager

import pytest
from db_helpers import add_persona, init_db

from pwm import config, oplock, quarantine
from pwm.oplock import OpLockTimeout, profile_ops
from pwm.sync import (
    resolve_orphan_archive,
    resolve_pending_complete,
)

KEY = b"\x02" * 32
KEY_B64 = base64.b64encode(KEY).decode()


@contextmanager
def _held_lock():
    entered = threading.Event()
    release = threading.Event()

    def holder():
        with profile_ops():
            entered.set()
            release.wait(5)

    thread = threading.Thread(target=holder, daemon=True)
    thread.start()
    assert entered.wait(1)
    try:
        yield
    finally:
        release.set()
        thread.join(2)


async def _auth(client):
    await client.post("/api/auth/login", json={"password": "testpw"})
    r = await client.post("/api/auth/unlock", json={"aes_key_b64": KEY_B64})
    assert r.status_code == 204


def test_resolve_pending_complete_honors_ops_timeout(app_env):
    init_db()
    profile_dir = config.PROFILES_DIR / "pend"
    profile_dir.mkdir()
    (profile_dir / "user.js").write_text("x")
    archive = config.PROFILES_DIR / "pend.aes"
    archive.write_bytes(b"archive")

    with _held_lock():
        started = time.monotonic()
        with pytest.raises(OpLockTimeout):
            resolve_pending_complete("pend", KEY, ops_timeout=0.05)
        assert time.monotonic() - started < 1.0

    assert profile_dir.is_dir()
    assert archive.exists()
    assert quarantine.list_capsules()["items"] == []


def test_resolve_orphan_archive_honors_ops_timeout(app_env):
    init_db()
    src = config.PROFILES_DIR / "orphan.aes"
    src.write_bytes(b"archive")

    with _held_lock(), pytest.raises(OpLockTimeout):
        resolve_orphan_archive("orphan", KEY, ops_timeout=0.05)

    assert src.exists()
    assert quarantine.list_capsules()["items"] == []


async def test_api_resolve_returns_409_when_profile_ops_busy(
    client, api_env, monkeypatch
):
    init_db()
    add_persona("ghost")
    (config.PROFILES_DIR / "novo").mkdir()
    await _auth(client)
    monkeypatch.setattr(oplock, "INTERACTIVE_OPS_TIMEOUT", 0.05)

    with _held_lock():
        resp = await client.post("/api/recovery/resolve", json={
            "type": "missing_profile",
            "entity_id": "ghost",
            "action": "relink",
            "target": "novo",
        })

    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "recovery.oplock_timeout"
    assert (config.PROFILES_DIR / "novo").is_dir()
    assert not (config.PROFILES_DIR / "ghost").exists()
