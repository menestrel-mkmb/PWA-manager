"""API da aba Add-ons (docs/addon-tab.md, D-5): 401/400/404 + ciclo completo.

Rotas em `adapter/routes/addons.py`; serviços reusados do Plano A
(`pwm.addons`) com o store IDB sintético de `tests/addons_fixtures.py`.
"""
import base64

from pwm import profiles_io
from tests.addons_fixtures import (
    ADDON,
    PROFILE,
    UUID,
    _make_profile,
    _make_store,
    _rows_config,
)

TARGET = "01TARGETPROFILE0000000000000000"

KEY_B64 = base64.b64encode(b"\x02" * 32).decode()


async def _auth(client):
    await client.post("/api/auth/login", json={"password": "testpw"})
    r = await client.post("/api/auth/unlock", json={"aes_key_b64": KEY_B64})
    assert r.status_code == 204, r.text


def _make_target() -> None:
    target = profiles_io.profile_path(TARGET)
    target.mkdir(parents=True)
    (target / "prefs.js").write_text(
        f'user_pref("extensions.webextensions.uuids",'
        f' "{{\\"{ADDON}\\":\\"{UUID}\\"}}");\n'
    )
    _make_store(target, ADDON, UUID, [])


async def test_addons_requires_auth(client):
    resp = await client.get("/api/addons")
    assert resp.status_code == 401


async def test_addons_capture_invalid_profile_400(api_env, client):
    _make_profile(None, rows=_rows_config())
    await _auth(client)
    resp = await client.post(
        "/api/addons/capture",
        json={"addon_id": ADDON, "profile_id": "01NOPE00000000000"},
    )
    assert resp.status_code == 400
    assert "ausente" in resp.json()["detail"]


async def test_addons_apply_requires_source_or_envelope(api_env, client):
    _make_profile(None, rows=_rows_config())
    await _auth(client)
    resp = await client.post("/api/addons/apply", json={"addon_id": ADDON})
    assert resp.status_code == 400


async def test_addons_cycle_capture_apply_verify_rollback(api_env, client):
    _make_profile(None, rows=_rows_config())
    _make_target()
    await _auth(client)

    # capture: envelope completo
    resp = await client.post(
        "/api/addons/capture",
        json={"addon_id": ADDON, "profile_id": PROFILE},
    )
    assert resp.status_code == 200, resp.text
    env = resp.json()
    assert env["keys"]["/version"] == "1.75.0"

    # apply em lote: referência (idempotente) + alvo novo
    resp = await client.post(
        "/api/addons/apply",
        json={
            "addon_id": ADDON,
            "source_profile": PROFILE,
            "targets": [PROFILE, TARGET],
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert [a["profile_id"] for a in body["applied"]] == [PROFILE, TARGET]
    assert not body["failed"] and not body["skipped"]

    # verify: estado verified
    resp = await client.post(
        "/api/addons/verify", json={"addon_id": ADDON, "profile_id": TARGET}
    )
    assert resp.status_code == 200
    assert resp.json()["state"] == "verified"

    # rollback: restaura bytes crus do backup
    resp = await client.post(
        "/api/addons/rollback", json={"addon_id": ADDON, "profile_id": TARGET}
    )
    assert resp.status_code == 200
    assert resp.json()["state"] == "rolled-back"

    # overview reflete estados + presença-lite
    resp = await client.get("/api/addons")
    assert resp.status_code == 200
    items = resp.json()["items"]
    addon = next(a for a in items if a["addon_id"] == ADDON)
    states = {p["profile_id"]: p["state"] for p in addon["profiles"]}
    assert states[TARGET] == "rolled-back"
    assert all(p["installed"] for p in addon["profiles"] if p["profile_id"] in states)
