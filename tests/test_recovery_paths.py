"""Recovery paths reject traversal and symlink escapes before mutating."""
import base64
import os

import pytest
from db_helpers import add_persona, init_db

from pwm import config
from pwm.paths import InvalidPathError
from pwm.session import archive_profile
from pwm.sync import (
    resolve_missing_relink,
    resolve_missing_restore_archive,
    resolve_orphan_archive,
    resolve_pending_discard,
)

KEY = b"\x02" * 32
KEY_B64 = base64.b64encode(KEY).decode()


async def _auth(client):
    await client.post("/api/auth/login", json={"password": "testpw"})
    r = await client.post("/api/auth/unlock", json={"aes_key_b64": KEY_B64})
    assert r.status_code == 204


def _outside(app_env):
    outside = app_env.parent / "outside"
    outside.mkdir(exist_ok=True)
    (outside / "keep.txt").write_text("keep")
    return outside


def test_domain_resolvers_reject_traversal_and_symlink(app_env):
    init_db()
    add_persona("ghost")
    outside = _outside(app_env)
    link = config.PROFILES_DIR / "link"
    os.symlink(outside, link)

    with pytest.raises(InvalidPathError):
        resolve_missing_relink("ghost", "../outside")
    with pytest.raises(InvalidPathError):
        resolve_missing_relink("ghost", str(outside))
    with pytest.raises(InvalidPathError):
        resolve_missing_relink("ghost", "link")
    with pytest.raises(InvalidPathError):
        resolve_missing_relink("../outside", "ghost")
    with pytest.raises(InvalidPathError):
        resolve_missing_restore_archive("../outside")
    with pytest.raises(InvalidPathError):
        resolve_orphan_archive("..")
    with pytest.raises(InvalidPathError):
        resolve_orphan_archive("../outside/x")
    with pytest.raises(InvalidPathError):
        resolve_pending_discard("../outside")
    with pytest.raises(InvalidPathError):
        archive_profile("../outside", KEY)

    assert (outside / "keep.txt").read_text() == "keep"
    assert link.is_symlink()


async def test_api_recovery_rejects_traversal(client, api_env):
    init_db()
    add_persona("ghost")
    outside = _outside(api_env)
    await _auth(client)

    payloads = [
        {
            "type": "missing_profile", "entity_id": "ghost",
            "action": "relink", "target": "../outside",
        },
        {
            "type": "unmanaged_decrypted", "entity_id": "../outside",
            "action": "archive",
        },
        {
            "type": "missing_profile", "entity_id": "../outside",
            "action": "restore_archive",
        },
        {
            "type": "orphan_archive", "entity_id": "../outside/x",
            "action": "archive",
        },
        {
            "type": "pending_decrypt", "entity_id": "../outside",
            "action": "discard",
        },
    ]
    for payload in payloads:
        resp = await client.post("/api/recovery/resolve", json=payload)
        assert resp.status_code == 400, (payload, resp.text)
        assert resp.json()["detail"]["code"] == "recovery.invalid_target"

    assert (outside / "keep.txt").read_text() == "keep"
    assert not (api_env / "profiles" / "ghost").exists()


def test_profile_paths_reject_traversal(app_env):
    from pwm import profiles_io

    with pytest.raises(InvalidPathError):
        profiles_io.profile_path("../outside")
    with pytest.raises(InvalidPathError):
        profiles_io.archive_path("../outside")


async def test_actions_restore_rejects_traversal(client, api_env):
    init_db()
    await _auth(client)
    resp = await client.post(
        "/api/actions/restore", json={"profile_ids": ["../outside"]}
    )
    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"]["code"] == "actions.invalid_profile_id"
