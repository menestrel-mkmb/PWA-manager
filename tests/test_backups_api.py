"""API de backups de quarentena e CLI standalone de restauração."""
import base64
import json
import threading
from contextlib import contextmanager
from pathlib import Path

from db_helpers import init_db
from typer.testing import CliRunner

from pwm import config, crypto, quarantine
from pwm.cli import app as cli_app
from pwm.oplock import profile_ops

KEY = b"\x02" * 32
KEY_B64 = base64.b64encode(KEY).decode()
runner = CliRunner()


async def _auth(client):
    await client.post("/api/auth/login", json={"password": "testpw"})
    r = await client.post("/api/auth/unlock", json={"aes_key_b64": KEY_B64})
    assert r.status_code == 204


@contextmanager
def _held_profile_lock():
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


def _vault(salt=b"\x09" * 16, iterations=1000):
    config.VAULT_PATH.write_text(json.dumps({
        "salt_b64": base64.b64encode(salt).decode(),
        "iterations": iterations, "hash": "SHA-256", "key_size": 32,
    }))
    return salt, iterations


async def test_backups_api_list_restore_delete_and_delete_old(client, api_env):
    init_db()
    await _auth(client)
    src = api_env / "profiles" / "lost.aes"
    src.write_bytes(b"payload")
    cap = quarantine.create_capsule(
        KEY, anomaly_type="orphan_archive", action="archive",
        entity_id="lost", entity_name="Lost", path_sources=[{
            "kind": "file", "root": "profiles", "path": "lost.aes", "source": src,
        }],
    )
    src.unlink()
    (api_env / "backups" / "lock-conflicts").mkdir()
    (api_env / "backups" / "lock-conflicts" / "x").write_bytes(b"legacy")

    lst = await client.get("/api/backups")
    assert lst.status_code == 200
    body = lst.json()
    assert body["items"][0]["status"] == "available"
    assert body["total_bytes"] > 0
    assert [x["name"] for x in body["legacy"]] == ["lock-conflicts"]

    old = await client.post("/api/backups/delete-old", json={"dry_run": True})
    assert old.status_code == 200 and old.json()["count"] == 0

    restored = await client.post(f"/api/backups/{cap['id']}/restore")
    assert restored.status_code == 200
    assert restored.json()["status"] == "restored"
    assert src.read_bytes() == b"payload"

    deleted = await client.post(f"/api/backups/{cap['id']}/delete")
    assert deleted.status_code == 200
    assert (await client.get("/api/backups")).json()["items"] == []
    assert (await client.post("/api/backups/nope/delete")).status_code == 404


async def test_backups_restore_maps_missing_and_corrupt_errors(client, api_env):
    init_db()
    await _auth(client)
    src = api_env / "profiles" / "a.aes"
    src.write_bytes(b"x")
    cap = quarantine.create_capsule(
        KEY, anomaly_type="orphan_archive", action="archive",
        entity_id="a", path_sources=[{
            "kind": "file", "root": "profiles", "path": "a.aes", "source": src,
        }],
    )
    Path(cap["path"]).write_bytes(b"tampered")
    resp = await client.post(f"/api/backups/{cap['id']}/restore")
    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "backups.corrupt"
    Path(cap["path"]).unlink()
    resp2 = await client.post(f"/api/backups/{cap['id']}/restore")
    assert resp2.status_code == 404


async def test_backups_restore_returns_409_when_profile_ops_busy(
    client, api_env, monkeypatch
):
    init_db()
    await _auth(client)
    src = api_env / "profiles" / "busy.aes"
    src.write_bytes(b"payload")
    cap = quarantine.create_capsule(
        KEY, anomaly_type="orphan_archive", action="archive",
        entity_id="busy", path_sources=[{
            "kind": "file", "root": "profiles", "path": "busy.aes",
            "source": src,
        }],
    )
    src.write_bytes(b"current")
    monkeypatch.setattr(quarantine, "INTERACTIVE_OPS_TIMEOUT", 0.05)

    with _held_profile_lock():
        resp = await client.post(f"/api/backups/{cap['id']}/restore")

    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "backups.busy"
    assert src.read_bytes() == b"current"


def test_cli_backup_restore_standalone(app_env, monkeypatch):
    init_db()
    salt, iterations = _vault()
    key = crypto.derive_key(b"master-pw", salt, iterations=iterations)
    src = app_env / "profiles" / "f.aes"
    src.write_bytes(b"content")
    cap = quarantine.create_capsule(
        key, anomaly_type="orphan_archive", action="archive",
        entity_id="f", path_sources=[{
            "kind": "file", "root": "profiles", "path": "f.aes", "source": src,
        }],
    )
    out = app_env.parent / "cli-out"
    result = runner.invoke(
        cli_app,
        ["backup", "restore", cap["path"], "--out", str(out)],
        input="master-pw\n",
    )
    assert result.exit_code == 0, result.output
    assert (out / "manifest.json").exists()
    assert cap["id"] in (out / "manifest.json").read_text()
    assert "Cápsula" in result.output
