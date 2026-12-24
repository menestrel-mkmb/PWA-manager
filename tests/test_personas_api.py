"""Rotas de backup portátil de personas (docs/plans/personas-backup.md).

GET /api/personas/export e POST /api/personas/import — mesmo contrato de
auth do scripts export/import (unlock de sessão) e header de download.
"""
import base64
import json

from db_helpers import add_persona, add_site, assign, init_db

from pwm import config
from pwm.crypto import encrypt_profile
from pwm.db import get_connection

KEY = b"\x02" * 32
KEY_B64 = base64.b64encode(KEY).decode()


async def _auth(client):
    await client.post("/api/auth/login", json={"password": "testpw"})
    r = await client.post("/api/auth/unlock", json={"aes_key_b64": KEY_B64})
    assert r.status_code == 204


def _seed():
    init_db()
    add_persona("trab", "Trabalho", enabled=True, sort=1)
    add_site("site-a", "Site A")
    assign("trab", "site-a")


# ------------------------------------------------------------------ export


async def test_rename_persona_republishes_config(client):
    _seed()
    await _auth(client)
    resp = await client.post(
        "/api/personas/trab/rename", json={"name": "Renomeada"}
    )
    assert resp.status_code == 200, resp.text
    live = json.loads(config.LIVE_CONFIG_PATH.read_text())
    assert live["personas"]["trab"]["name"] == "Renomeada"
    from pwm.sync import run_sync

    assert not any(
        a["type"] == "config_drift" for a in run_sync().anomalies
    )


async def test_export_requires_auth(client):
    assert (await client.get("/api/personas/export")).status_code == 401
    assert (
        await client.post("/api/personas/import", json={"personas": [], "sites": []})
    ).status_code == 401


async def test_export_requires_unlock(client):
    _seed()
    await client.post("/api/auth/login", json={"password": "testpw"})
    resp = await client.get("/api/personas/export")
    assert resp.status_code == 403  # sem unlock, get_aes_key nega


async def test_export_returns_envelope_with_attachment(client):
    _seed()
    await _auth(client)
    resp = await client.get("/api/personas/export")
    assert resp.status_code == 200
    cd = resp.headers.get("content-disposition", "")
    assert "attachment" in cd and "pwm-personas.json" in cd
    payload = resp.json()
    assert payload["format"] == "pwm-personas" and payload["version"] == 1
    assert {p["id"] for p in payload["personas"]} == {"trab"}
    assert {s["app_id"] for s in payload["sites"]} == {"site-a"}
    assert "profiles" not in payload


async def test_export_profiles_flag_adds_links(client):
    _seed()
    await _auth(client)
    resp = await client.get("/api/personas/export?profiles=true")
    payload = resp.json()
    assert payload["profiles"] == [
        {"app_id": "site-a", "profile_id": "profile-site-a", "state": "missing"}
    ]


# ------------------------------------------------------------------ import


async def test_import_merge_creates_updates_and_flags_reconcile(client):
    _seed()
    await _auth(client)
    body = {
        "personas": [
            {"id": "trab", "name": "Trabalho Novo", "enabled": True,
             "sort_order": 1, "site_ids": ["site-a", "site-b"]},
            {"id": "nova", "name": "Nova", "site_ids": []},
        ],
        "sites": [
            {"app_id": "site-a", "name": "A2", "url": "https://a2"},
            {"app_id": "site-b", "name": "B", "url": "https://b"},
        ],
        "profiles": [],
    }
    resp = await client.post("/api/personas/import", json=body)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["status"] == "imported"
    assert data["created"] == 1 and data["updated"] == 1
    assert data["sites_created"] == 1 and data["sites_updated"] == 1
    assert data["reconcile_pending"] is True
    with get_connection() as conn:
        name = conn.execute(
            "SELECT name FROM personas WHERE id='trab'"
        ).fetchone()["name"]
    assert name == "Trabalho Novo"


async def test_import_bad_envelope_is_400(client):
    await _auth(client)
    resp = await client.post(
        "/api/personas/import",
        json={"personas": [{"name": ""}], "sites": []},
    )
    assert resp.status_code == 400
    assert "Entrada #1" in resp.json()["detail"]["message"]
    resp = await client.post(
        "/api/personas/import",
        json={"personas": [{"id": "all", "name": "X"}], "sites": []},
    )
    assert resp.status_code == 400
    assert "sintética" in resp.json()["detail"]["message"]


async def test_import_default_merge_keeps_others(client):
    _seed()
    await _auth(client)
    resp = await client.post(
        "/api/personas/import", json={"personas": [], "sites": []}
    )
    assert resp.status_code == 200
    assert resp.json()["removed"] == 0
    with get_connection() as conn:
        ids = {x["id"] for x in conn.execute("SELECT id FROM personas").fetchall()}
    assert ids == {"trab"}


async def test_import_with_profile_links_uses_session_key(client):
    init_db()
    from pwm import profiles_io
    p1 = profiles_io.archive_path("p1")
    p1.parent.mkdir(parents=True, exist_ok=True)
    encrypt_profile(b"cifrado", KEY, p1)
    await _auth(client)
    body = {
        "personas": [{"id": "trab", "name": "T", "site_ids": ["site-a"]}],
        "sites": [{"app_id": "site-a", "name": "A", "url": "https://a"}],
        "profiles": [{"app_id": "site-a", "profile_id": "p1"}],
    }
    resp = await client.post("/api/personas/import", json=body)
    assert resp.status_code == 200
    data = resp.json()
    assert data["linked"] == 1 and data["unlinked"] == 0
    with get_connection() as conn:
        pid = conn.execute(
            "SELECT profile_id FROM sites WHERE app_id='site-a'"
        ).fetchone()["profile_id"]
    assert pid == "p1"


async def test_import_replace_via_api_removes_and_protects_all(client):
    _seed()
    add_persona("pessoal", "Pessoal", sort=2)
    await _auth(client)
    resp = await client.post(
        "/api/personas/import",
        json={
            "personas": [{"id": "trab", "name": "Trabalho",
                          "site_ids": ["site-a"]}],
            "sites": [],
            "replace": True,
        },
    )
    assert resp.status_code == 200
    assert resp.json()["removed"] == 1  # pessoal some
    with get_connection() as conn:
        ids = {x["id"] for x in conn.execute("SELECT id FROM personas").fetchall()}
    assert ids == {"trab"}


# ---------------------------------------------------- enable-all (plano §11)


async def test_enable_all_requires_auth(client):
    _seed()
    assert (await client.post("/api/personas/enable-all")).status_code == 401


async def test_enable_all_activates_and_marks_reconcile(client):
    """§11.3: POST /personas/enable-all ativa as desativadas + marca
    reconcile (espelha o toggle: publish_config + _request_reconcile);
    a aplicação via SSE `/actions/apply` segue sendo da UI."""
    _seed()
    add_persona("off", "Desligada", enabled=False, sort=2)
    await _auth(client)

    r = await client.post("/api/personas/enable-all")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "enabled_all"
    assert body["enabled"] == 1  # só a desligada mudou
    assert body["reconcile_pending"] is True

    with get_connection() as conn:
        flags = conn.execute("SELECT enabled FROM personas").fetchall()
    assert all(row["enabled"] == 1 for row in flags), "todas ativadas"


async def test_enable_all_idempotent(client):
    """§11.3: 2ª chamada não altera nada (`enabled: 0`), segue 200 e
    mantém o contrato de reconcile."""
    _seed()
    add_persona("off", "Desligada", enabled=False, sort=2)
    await _auth(client)

    first = (await client.post("/api/personas/enable-all")).json()
    assert first["enabled"] == 1

    second_r = await client.post("/api/personas/enable-all")
    assert second_r.status_code == 200
    second = second_r.json()
    assert second["enabled"] == 0
    assert second["reconcile_pending"] is True


# ------------------------------------------------- auditoria (achados 3 e 4)


async def test_create_persona_leaves_no_missing_profile_anomaly(client, api_env):
    """Achado 3: persona nova não gera missing_profile no recovery."""
    init_db()
    await _auth(client)
    r = await client.post("/api/personas", json={"name": "QA"})
    assert r.status_code == 200
    pid = r.json()["id"]

    manifest = (await client.get("/api/recovery/manifest")).json()
    assert manifest["requires_auth"] is False
    assert all(
        not (a["type"] == "missing_profile" and a["entity_id"] == pid)
        for a in manifest["anomalies"]
    )


async def test_delete_persona_marks_reconcile_pending(client, api_env):
    """Achado 4: apagar persona habilitada marca reconciliação pendente."""
    init_db()
    add_persona("p", "Pessoa", enabled=True, sort=1)
    add_site("site-a", "Site A")
    assign("p", "site-a")
    await _auth(client)

    from pwm.effective import reconcile_pending, set_reconcile_pending

    set_reconcile_pending(False)
    resp = await client.post("/api/personas/p/delete")
    assert resp.status_code == 200
    assert resp.json().get("reconcile_pending") is True
    assert reconcile_pending() is True


async def test_delete_persona_removes_empty_manager_profile_dir(client, api_env):
    """Apagar persona remove a pasta vazia do namespace do manager."""
    init_db()
    await _auth(client)
    created = await client.post("/api/personas", json={"name": "QA Delete"})
    pid = created.json()["id"]
    assert (config.PROFILES_DIR / pid).is_dir()

    resp = await client.post(f"/api/personas/{pid}/delete")

    assert resp.status_code == 200
    assert not (config.PROFILES_DIR / pid).exists()
    manifest = (await client.get("/api/recovery/manifest")).json()
    assert manifest["requires_auth"] is False
    assert not any(a["entity_id"] == pid for a in manifest["anomalies"])


async def test_delete_persona_quarantines_nonempty_dir_and_aes(client, api_env):
    """Dados legados no namespace do manager viram cápsula cifrada."""
    init_db()
    add_persona("p", "Legado")
    await _auth(client)
    pdir = config.PROFILES_DIR / "p"
    pdir.mkdir()
    (pdir / "user.js").write_text("x")
    aes = config.PROFILES_DIR / "p.aes"
    aes.write_bytes(b"legacy-aes")

    resp = await client.post("/api/personas/p/delete")

    assert resp.status_code == 200
    assert not pdir.exists() and not aes.exists()
    assert not (config.BACKUP_DIR / "deleted-personas").exists()
    from pwm import quarantine

    items = quarantine.list_capsules()["items"]
    assert len(items) == 1
    assert items[0]["anomaly_type"] == "deleted_persona"
    assert items[0]["status"] == "available"
    manifest = (await client.get("/api/recovery/manifest")).json()
    assert manifest["requires_auth"] is False
    restored = quarantine.restore_capsule(items[0]["id"], KEY)
    assert restored["status"] == "restored"
    assert (pdir / "user.js").read_text() == "x"
    assert aes.read_bytes() == b"legacy-aes"
