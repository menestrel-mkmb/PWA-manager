"""API da aba Add-ons (docs/addon-tab.md, D-5): 401/400/404 + ciclo completo.

Rotas em `adapter/routes/addons.py`; serviços reusados do Plano A
(`pwm.addons`) com o store IDB sintético de `tests/addons_fixtures.py`.
"""
import base64
import json

from db_helpers import add_site, init_db

from pwm import addons, profiles_io
from tests.addons_fixtures import (
    ADDON,
    PROFILE,
    UUID,
    _make_profile,
    _make_store,
    _rows_config,
)

TARGET = "01TARGETPROFILE0000000000000000"
SEED_TARGET = "01SEEDTARGET00000000000000000000000"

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
    assert "ausente" in resp.json()["detail"]["message"]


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
    assert all(p["has_store"] for p in addon["profiles"] if p["profile_id"] in states)


# -------------------------------------- install/uninstall (docs/addons-ui-v2.md)


async def test_addons_install_requires_auth(client):
    resp = await client.post(
        "/api/addons/install", json={"addon_id": ADDON, "targets": []}
    )
    assert resp.status_code == 401


async def test_addons_install_uninstall_cycle(api_env, client):
    # alvo do grupo 2: perfil no disco, sem o addon
    profiles_io.profile_path(SEED_TARGET).mkdir(parents=True)
    await _auth(client)

    resp = await client.post(
        "/api/addons/install",
        json={"addon_id": ADDON, "targets": [SEED_TARGET]},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["installed"][0]["profile_id"] == SEED_TARGET
    assert body["installed"][0]["uuid"]
    assert not body["failed"] and not body["skipped"]

    # overview: instalado + store presente
    addon = _addon_row(await client.get("/api/addons"))
    row = next(p for p in addon["profiles"] if p["profile_id"] == SEED_TARGET)
    assert row["installed"] and row["has_store"]

    # já instalado ⇒ skipped (não failed — install é re-executável)
    resp = await client.post(
        "/api/addons/install",
        json={"addon_id": ADDON, "targets": [SEED_TARGET]},
    )
    assert resp.status_code == 200
    skipped = resp.json()["skipped"]
    assert len(skipped) == 1
    assert skipped[0]["profile_id"] == SEED_TARGET
    assert "já instalado" in skipped[0]["reason"]

    # uninstall desfaz o seed (stage 0)
    resp = await client.post(
        "/api/addons/uninstall",
        json={"addon_id": ADDON, "targets": [SEED_TARGET]},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["restored"][0]["profile_id"] == SEED_TARGET
    # sem instalação e sem estado, o add-on some do catálogo (overview)
    items = (await client.get("/api/addons")).json()["items"]
    addon = next((a for a in items if a["addon_id"] == ADDON), None)
    if addon is not None:
        row = next(p for p in addon["profiles"] if p["profile_id"] == SEED_TARGET)
        assert not row["installed"] and row["state"] == "never"


def _addon_row(resp) -> dict:
    items = resp.json()["items"]
    return next(a for a in items if a["addon_id"] == ADDON)


async def test_addons_apply_install_flag_and_backup_ts(api_env, client):
    _make_profile(None, rows=_rows_config())
    profiles_io.profile_path(SEED_TARGET).mkdir(parents=True)
    await _auth(client)

    resp = await client.post(
        "/api/addons/capture",
        json={"addon_id": ADDON, "profile_id": PROFILE},
    )
    env = resp.json()

    # inject add-on com config no grupo 2: seed + import numa chamada
    resp = await client.post(
        "/api/addons/apply",
        json={
            "addon_id": ADDON,
            "envelope": env,
            "targets": [SEED_TARGET],
            "install": True,
        },
    )
    assert resp.status_code == 200, resp.text
    entry = resp.json()["applied"][0]
    assert entry["profile_id"] == SEED_TARGET
    assert entry["state"] == "verified"
    assert entry["seeded"] is True
    assert entry["backup_ts"]

    # rollback de grupo 2 = uninstall (stage 0 = "não instalado")
    resp = await client.post(
        "/api/addons/uninstall",
        json={"addon_id": ADDON, "targets": [SEED_TARGET]},
    )
    assert resp.status_code == 200


async def test_addons_apply_envelope_addon_mismatch_400(api_env, client):
    """docs/addons-ui-v2.md F1/D12: envelope de outro add-on ⇒ 400."""
    _make_profile(None, rows=_rows_config())
    await _auth(client)
    resp = await client.post(
        "/api/addons/capture",
        json={"addon_id": ADDON, "profile_id": PROFILE},
    )
    env = resp.json()
    resp = await client.post(
        "/api/addons/apply",
        json={"addon_id": "outro@x.com", "envelope": env, "targets": [PROFILE]},
    )
    assert resp.status_code == 400
    assert "Envelope é de" in resp.json()["detail"]["message"]


def _write_az_profile(pid: str, addons: dict[str, str]) -> None:
    """Perfil sintético: prefs.js com uuids + extensions.json com nomes."""
    d = profiles_io.profile_path(pid)
    d.mkdir(parents=True)
    inner = json.dumps({aid: f"uuid-{n}" for n, aid in enumerate(addons)})
    (d / "prefs.js").write_text(
        'user_pref("extensions.webextensions.uuids", ' + json.dumps(inner) + ");\n",
        encoding="utf-8",
    )
    (d / "extensions.json").write_text(
        json.dumps(
            {
                "addons": [
                    {"id": aid, "defaultLocale": {"name": name}}
                    for aid, name in addons.items()
                ]
            }
        ),
        encoding="utf-8",
    )


async def test_addons_overview_ignores_empty_profile_id(api_env, client):
    """Catálogo importado sem vínculos locais não quebra a aba Add-ons."""
    from pwm.db import get_connection

    init_db()
    add_site("sem-perfil", name="Sem perfil")
    with get_connection() as conn:
        conn.execute(
            "UPDATE sites SET profile_id='' WHERE app_id='sem-perfil'"
        )
    await _auth(client)

    resp = await client.get("/api/addons")

    assert resp.status_code == 200, resp.text
    assert resp.json()["items"] == []


async def test_addons_overview_sorted_az(api_env, client):
    """A→Z por nome do add-on e por nome de site nas linhas de perfil
    (docs/refactor-async-life-cycles.md, §1.2)."""
    init_db()
    await _auth(client)

    # ids em ordem alfabética OPPOSTA aos nomes exibidos: se a lista
    # ordenasse por UUID (comportamento antigo), a asserção abaixo falharia
    zulu_id = "aaa@x.com"
    alpha_id = "zzz@x.com"
    names = {zulu_id: "Zulu Block", alpha_id: "Alpha Guard"}
    add_site("app.zulu", name="Zulu Site")
    add_site("app.apple", name="Apple Site")
    _write_az_profile("profile-app.zulu", names)
    _write_az_profile("profile-app.apple", names)
    # perfil real sem site vinculado -> site_name None -> por último
    _write_az_profile("profile-solo", {zulu_id: "Zulu Block"})

    items = (await client.get("/api/addons")).json()["items"]

    assert [i["addon_name"] for i in items] == ["Alpha Guard", "Zulu Block"]
    rows = [p["site_name"] for p in items[1]["profiles"]]
    assert rows == ["Apple Site", "Zulu Site", None]


# ---------------------------------------------------- install D14 (docs §0)


def _make_site_for(pid: str, site_id: str) -> None:
    """Sita sintético no catálogo do firefoxpwa (p/ o launch)."""
    import os

    from pwm import external, firefoxpwa

    cfg_path = external.firefoxpwa_config_path()
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg = firefoxpwa.read_config(cfg_path)
    cfg.setdefault("sites", {})[site_id] = {
        "profile": pid,
        "config": {"start_url": "https://site.example/"},
    }
    cfg.setdefault("profiles", {})[pid] = {"ulid": pid, "sites": [site_id]}
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    os.environ["PWM_FIREFOX_CONFIG"] = str(cfg_path)


def _make_xpi_in_profile(pid: str, addon_id: str = ADDON) -> None:
    d = profiles_io.profile_path(pid)
    (d / "extensions").mkdir(parents=True, exist_ok=True)
    (d / "extensions" / f"{addon_id}.xpi").write_bytes(b"xpi")


async def test_install_dialog_two_targets_400(api_env, client):
    profiles_io.profile_path(TARGET).mkdir(parents=True, exist_ok=True)
    await _auth(client)
    resp = await client.post(
        "/api/addons/install",
        json={
            "addon_id": ADDON,
            "targets": [TARGET, "01XYZ000000000000000000000000"],
            "mode": "dialog",
        },
    )
    assert resp.status_code == 400
    assert "1 perfil por vez" in resp.json()["detail"]["message"]


async def test_install_unknown_mode_400(api_env, client):
    await _auth(client)
    resp = await client.post(
        "/api/addons/install",
        json={"addon_id": ADDON, "targets": [TARGET], "mode": "magico"},
    )
    # alvo ausente → 400 (guard) antes do modo? Não: modo é validado primeiro
    assert resp.status_code == 400
    assert "Modo desconhecido" in resp.json()["detail"]["message"]


async def test_install_dialog_launch_fila(api_env, client, monkeypatch):
    profiles_io.profile_path(TARGET).mkdir(parents=True, exist_ok=True)
    _make_xpi_in_profile(TARGET)
    _make_site_for(TARGET, "01SITE0000000000000000000000000000")
    await _auth(client)
    # nunca spawnar binário/unit transitória real no teste (Incidente §0)
    monkeypatch.setattr(
        addons, "_spawn_launch", lambda sid, url: True
    )

    resp = await client.post(
        "/api/addons/install",
        json={"addon_id": ADDON, "targets": [TARGET], "mode": "dialog"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["profile_id"] == TARGET
    # swap falha no site sintético (id inválido p/ firefoxpwa) ⇒ só launch
    assert body["via"] == "launch"
    from urllib.parse import quote as _q
    assert body["url"].split("/")[-1] == _q(ADDON, safe="") + ".xpi"
    # pendente registrado (install-status enxerga + estado awaiting)
    resp = await client.post("/api/addons/install-status", json={"addon_id": ADDON})
    assert resp.status_code == 200, resp.text
    st = resp.json()
    assert st["dialog"][0]["profile_id"] == TARGET
    assert st["dialog"][0]["installed"] is False
    # cancelamento: estado cancelled + pendente some
    resp = await client.post(
        "/api/addons/install-cancel",
        json={"addon_id": ADDON, "profile_id": TARGET},
    )
    assert resp.status_code == 200, resp.text
    st = resp.json()
    assert st["cancelled"] == [TARGET]
    resp = await client.post("/api/addons/install-status", json={"addon_id": ADDON})
    assert resp.json()["pending"]["dialog"] == {}


async def test_install_silent_and_status_cycle(api_env, client):
    profiles_io.profile_path(TARGET).mkdir(parents=True, exist_ok=True)
    _make_xpi_in_profile(TARGET)

    import json as _j

    from pwm import external

    pol = external.runtime_dir() / "distribution" / "policies.json"
    pol.parent.mkdir(parents=True, exist_ok=True)
    pol.write_text(_j.dumps({"policies": {}}), encoding="utf-8")

    await _auth(client)
    resp = await client.post(
        "/api/addons/install",
        json={"addon_id": ADDON, "targets": [TARGET], "mode": "silent"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["policy"] == "added"
    assert body["install_url"].startswith("http://127.0.0.1:")
    pol_data = _j.loads(pol.read_text())
    assert pol_data["policies"]["ExtensionSettings"][ADDON]["installation_mode"] == "normal_installed"

    # status: pendente vivo
    resp = await client.post("/api/addons/install-status", json={"addon_id": ADDON})
    assert resp.json()["silent"][0]["installed"] is False

    # prova em disco (o Gecko registra o uuid) → status conclui +
    # remove a ENTRADA (Q1 temporária), deixando o resto intacto
    d = profiles_io.profile_path(TARGET)
    (d / "prefs.js").write_text(
        'user_pref("extensions.webextensions.uuids",'
        f' "{{\\"{ADDON}\\":\\"{UUID}\\"}}");\n'
    )
    resp = await client.post("/api/addons/install-status", json={"addon_id": ADDON})
    st = resp.json()
    assert st["policy_removed"] is True
    pol_data = _j.loads(pol.read_text())
    assert pol_data["policies"]["ExtensionSettings"] == {}


async def test_policy_remove_route(api_env, client):
    """"Remover policy AMO": POST /addons/policy-remove tira só a entrada —
    pendente cancelado, perfil intocado, status vira policy_active=False."""
    import json as _j

    from pwm import external

    profiles_io.profile_path(TARGET).mkdir(parents=True, exist_ok=True)
    _make_xpi_in_profile(TARGET)
    pol = external.runtime_dir() / "distribution" / "policies.json"
    pol.parent.mkdir(parents=True, exist_ok=True)
    pol.write_text(_j.dumps({"policies": {}}), encoding="utf-8")

    await _auth(client)
    resp = await client.post(
        "/api/addons/install",
        json={"addon_id": ADDON, "targets": [TARGET], "mode": "silent"},
    )
    assert resp.status_code == 200, resp.text

    resp = await client.post(
        "/api/addons/policy-remove", json={"addon_id": ADDON}
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["policy_removed"] is True
    assert body["cancelled"] == [TARGET]
    assert body["done"] == []
    assert _j.loads(pol.read_text())["policies"]["ExtensionSettings"] == {}
    # pendente some e status reporta sem entrada ativa
    resp = await client.post("/api/addons/install-status", json={"addon_id": ADDON})
    st = resp.json()
    assert st["policy_active"] is False
    assert st["pending"]["silent"] == []


async def test_addons_xpi_route_public(api_env, client):
    """Rota pública do XPI (a policy da Gecko não passa credenciais)."""
    _make_xpi_in_profile(TARGET)
    await _auth(client)
    resp = await client.get(f"/api/addons/xpi/{ADDON}")
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("application/x-xpinstall")
    # add-on inexistente → 404 honesto
    resp = await client.get("/api/addons/xpi/nonexistent@x.com")
    assert resp.status_code == 404
    assert "XPI indisponível" in resp.json()["detail"]["message"]


async def test_addon_install_settings_backend_and_consent(api_env, client):
    """Modo/consentimento em runtime_state; silent sem consent ⇒ 400."""
    init_db()
    await _auth(client)

    resp = await client.get("/api/settings/addon-install")
    assert resp.status_code == 200
    assert resp.json() == {
        "mode": "dialog", "consent": False, "managed_policies": [],
    }

    # sem consentimento explícito não ativa o silencioso
    resp = await client.post(
        "/api/settings/addon-install", json={"mode": "silent"}
    )
    assert resp.status_code == 400
    assert "consent" in resp.json()["detail"]["message"].lower()

    # consent + silent juntos
    resp = await client.post(
        "/api/settings/addon-install",
        json={"consent": True, "mode": "silent"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["mode"] == "silent"
    assert resp.json()["consent"] is True

    # revogar consentimento rebaixa o modo
    resp = await client.post(
        "/api/settings/addon-install", json={"consent": False}
    )
    assert resp.json()["mode"] == "dialog"
    assert resp.json()["consent"] is False

    # modo desconhecido e corpo vazio
    resp = await client.post(
        "/api/settings/addon-install", json={"mode": "magico"}
    )
    assert resp.status_code == 400
    resp = await client.post("/api/settings/addon-install", json={})
    assert resp.status_code == 400
