"""Rotas /api/vault — wizard de troca de senha (plano change-master-password-cycle).

Cobre: registro do router (regressão do 404/B1 — o router nunca foi incluso
em adapter/main.py), guard `encrypted_profiles` (D1) e o saga backup →
verify → switch com `backup_id` obrigatório (D2/D5).
"""
import base64
import json

import pytest
from db_helpers import init_db

from pwm import profiles_io, vault

MASTER = "mestra-vault-api"
NEW_MASTER = "nova-mestra-2026"


@pytest.fixture
def vault_env(api_env, monkeypatch):
    """Cofre + sentinel sob MASTER (prova do unlock) e nenhum perfil em uso
    (o scan de /proc da máquina host não pode poluir o sandbox)."""
    init_db()
    vault.load_or_create_vault()
    key = vault.derive_vault_key(MASTER.encode())
    vault.create_sentinel(key)
    monkeypatch.setattr(profiles_io, "running_profile_dirs", lambda: frozenset())
    return key


def _b64(key: bytes) -> str:
    return base64.b64encode(key).decode()


async def _auth(client, key: bytes) -> None:
    await client.post("/api/auth/login", json={"password": "testpw"})
    r = await client.post(
        "/api/auth/unlock",
        json={"aes_key_b64": _b64(key), "confirmed": True},
    )
    assert r.status_code == 204


def _sse_events(text: str) -> dict:
    """Parse mínimo dos blocos event:/data: do SSE-over-fetch."""
    events: dict[str, dict] = {}
    for block in text.split("\n\n"):
        event, data = None, None
        for line in block.split("\n"):
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data = line[5:].strip()
        if event and data:
            events[event] = json.loads(data)
    return events


# ------------------------------------------------------- regressão 404 (B1)


async def test_status_route_registered(client, vault_env):
    """GET /api/vault/password-switch/status = 200 pós-unlock: o router está
    registrado em adapter/main.py (antes: 404 — vault nunca incluso)."""
    await _auth(client, vault_env)
    r = await client.get("/api/vault/password-switch/status")

    body = r.json()
    assert r.status_code == 200
    assert body["active"] is False
    assert body["preconditions"]["ok"] is True


# ------------------------------------------------------------ guard D1 (.aes)


async def test_status_blocks_on_encrypted_profiles(client, vault_env, api_env):
    await _auth(client, vault_env)
    (api_env / "profiles" / "p1.aes").write_bytes(b"fake")

    r = await client.get("/api/vault/password-switch/status")

    pre = r.json()["preconditions"]
    assert pre["ok"] is False
    assert pre["reason"] == "encrypted_profiles"
    assert ".aes" in pre["hint"]


async def test_switch_blocked_by_encrypted_profiles(client, vault_env, api_env):
    await _auth(client, vault_env)
    (api_env / "profiles" / "p1.aes").write_bytes(b"fake")

    r = await client.post(
        "/api/vault/password-switch",
        json={"new_aes_key_b64": _b64(b"\x09" * 32), "backup_id": None},
    )

    assert r.status_code == 409
    assert r.json()["detail"]["reason"] == "encrypted_profiles"


# --------------------------------------------------- saga: backup_id (D2/D5)


async def test_switch_requires_backup_id(client, vault_env):
    await _auth(client, vault_env)

    r = await client.post(
        "/api/vault/password-switch",
        json={"new_aes_key_b64": _b64(b"\x09" * 32)},
    )

    assert r.status_code == 409
    assert r.json()["detail"]["reason"] == "backup_required"


async def test_switch_unknown_backup_id(client, vault_env):
    await _auth(client, vault_env)

    r = await client.post(
        "/api/vault/password-switch",
        json={
            "new_aes_key_b64": _b64(b"\x09" * 32),
            "backup_id": "pre-switch-nao-existe",
        },
    )

    assert r.status_code == 409
    assert r.json()["detail"]["reason"] == "backup_unknown"


async def test_saga_backup_verify_switch(client, vault_env, api_env):
    new_key = vault.derive_vault_key(NEW_MASTER.encode())
    await _auth(client, vault_env)

    # step 1: backup de personas+scripts
    r = await client.post("/api/vault/password-switch/backup")
    assert r.status_code == 200
    backup = r.json()
    assert backup["backup_id"].startswith("pre-switch-")
    backup_dir = api_env / "backups" / backup["backup_id"]
    assert (backup_dir / "personas.json").is_file()
    assert (backup_dir / "scripts.json").is_file()

    # step 2: verificação (sha256 + contagens)
    r = await client.post(
        "/api/vault/password-switch/verify-backup",
        json={"backup_id": backup["backup_id"]},
    )
    assert r.status_code == 200
    assert r.json()["backup_id"] == backup["backup_id"]

    # step 3: troca — SSE complete com o backup no relatório
    r = await client.post(
        "/api/vault/password-switch",
        json={"new_aes_key_b64": _b64(new_key), "backup_id": backup["backup_id"]},
    )
    assert r.status_code == 200
    events = _sse_events(r.text)
    assert "complete" in events
    complete = events["complete"]
    assert complete["complete"] is True
    assert complete["reauth_required"] is True
    assert complete["backup"]["backup_id"] == backup["backup_id"]

    # fases do switch: sentinela re-selada sob a chave NOVA; sessão wiped
    assert vault.verify_sentinel(new_key)
    assert not vault.verify_sentinel(vault_env)
    r = await client.get("/api/vault/password-switch/status")
    assert r.status_code in (401, 403), "sessão invalidada no sucesso"


async def test_verify_backup_unknown_and_corrupt(client, vault_env, api_env):
    await _auth(client, vault_env)
    r = await client.post(
        "/api/vault/password-switch/verify-backup",
        json={"backup_id": "pre-switch-nada"},
    )
    assert r.status_code == 404
    assert r.json()["detail"]["reason"] == "backup_unknown"

    backup = (
        await client.post("/api/vault/password-switch/backup")
    ).json()
    (api_env / "backups" / backup["backup_id"] / "personas.json").write_text("{quebra")
    r = await client.post(
        "/api/vault/password-switch/verify-backup",
        json={"backup_id": backup["backup_id"]},
    )
    assert r.status_code == 409
    assert r.json()["detail"]["reason"] == "backup_corrupt"
