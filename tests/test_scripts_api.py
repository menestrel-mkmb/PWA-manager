"""Rotas da aba Scripts: CRUD, status por site e mutação em lote em user.js.

Cobre as decisões D1 (perfis reais + linha fixa do template), D2
(indisponíveis pulados com razão) e D4 (arquivo é a fonte da verdade:
status lido do disco, mutação idempotente).
"""
import base64

import pytest
from db_helpers import InUse, add_site, init_db, make_profile

from pwm import profiles_io
from pwm.db import get_connection

KEY_B64 = base64.b64encode(b"\x02" * 32).decode()

CACHE_PREF = {"key": "browser.cache.disk.capacity", "value": 51200}


async def _auth(client):
    await client.post("/api/auth/login", json={"password": "testpw"})
    r = await client.post("/api/auth/unlock", json={"aes_key_b64": KEY_B64})
    assert r.status_code == 204


async def _create_script(client, title="Cache 50 MB", prefs=None):
    resp = await client.post(
        "/api/scripts",
        json={
            "title": title,
            "description": "desc",
            "prefs": prefs or [CACHE_PREF],
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


# ------------------------------------------------------------------ auth


async def test_scripts_require_auth(client):
    assert (await client.get("/api/scripts")).status_code == 401
    resp = await client.post(
        "/api/scripts", json={"title": "x", "prefs": [{"key": "a", "value": 1}]}
    )
    assert resp.status_code == 401


# ------------------------------------------------------------------ CRUD


async def test_list_includes_seeds(client):
    init_db()
    await _auth(client)

    resp = await client.get("/api/scripts")

    assert resp.status_code == 200
    ids = {s["id"] for s in resp.json()}
    assert ids == {"seed-permissoes", "seed-cache-50mb"}
    for s in resp.json():
        assert s["title"] and isinstance(s["prefs"], list)


async def test_list_sorted_az_by_title(client):
    """A→Z por título, independente da ordem de criação
    (docs/refactor-async-life-cycles.md, §1.2)."""
    init_db()
    await _auth(client)
    await _create_script(client, title="Zebra script")
    await _create_script(client, title="apple script")
    await _create_script(client, title="Mango script")

    titles = [s["title"] for s in (await client.get("/api/scripts")).json()]

    assert titles == sorted(titles, key=str.casefold)
    assert (
        titles.index("apple script")
        < titles.index("Mango script")
        < titles.index("Zebra script")
    )


async def test_create_validation_errors(client):
    init_db()
    await _auth(client)

    cases = [
        ({"title": "", "prefs": [{"key": "a", "value": 1}]}, "Título"),
        ({"title": "t", "prefs": []}, "ao menos uma pref"),
        ({"title": "t", "prefs": [{"key": "", "value": 1}]}, "chave"),
        (
            {
                "title": "t",
                "prefs": [{"key": "a", "value": 1}, {"key": "a", "value": 2}],
            },
            "duplicada",
        ),
        ({"title": "t", "prefs": [{"key": "a", "value": 1.5}]}, "inteiro"),
        ({"title": "t", "prefs": [{"key": "a", "value": None}]}, "inteiro"),
    ]
    for payload, expected in cases:
        resp = await client.post("/api/scripts", json=payload)
        assert resp.status_code == 400, payload
        assert expected in resp.json()["detail"]["message"]


async def test_create_update_delete_roundtrip(client):
    init_db()
    await _auth(client)
    sid = await _create_script(client)

    resp = await client.put(
        f"/api/scripts/{sid}",
        json={
            "title": "Renomeado",
            "description": "nova desc",
            "prefs": [{"key": "k", "value": True}],
        },
    )
    assert resp.status_code == 200
    assert resp.json()["title"] == "Renomeado"
    assert resp.json()["prefs"] == [{"key": "k", "value": True}]

    assert (await client.delete(f"/api/scripts/{sid}")).status_code == 200
    assert (await client.get(f"/api/scripts/{sid}/status")).status_code == 404
    assert (await client.delete(f"/api/scripts/{sid}")).status_code == 404


# ------------------------------------------------------------------ status


async def test_status_per_site_and_template(client, api_env, monkeypatch):
    init_db()
    await _auth(client)
    sid = await _create_script(client)

    real = profiles_io.REAL_PROFILES_DIR
    make_profile(real, "profile-ok", 'user_pref("browser.cache.disk.capacity", 51200);\n')
    make_profile(real, "profile-missing", 'user_pref("keep", 1);\n')
    make_profile(real, "profile-div", 'user_pref("browser.cache.disk.capacity", 999);\n')
    in_use_dir = make_profile(real, "profile-inuse", 'user_pref("keep", 1);\n')
    enc = profiles_io.archive_path("profile-encrypted")
    enc.parent.mkdir(parents=True, exist_ok=True)
    enc.write_bytes(b"x")

    for app_id in ("ok", "missing", "div", "encrypted", "gone", "inuse"):
        add_site(app_id, name=f"Site {app_id}")

    template = api_env.parent / "tmpl"
    template.mkdir()
    monkeypatch.setenv("PWM_TEMPLATE_DIR", str(template))

    body = (await client.get(f"/api/scripts/{sid}/status")).json()
    by_id = {i["app_id"]: i for i in body["items"]}

    assert by_id["ok"]["status"] == "applied"
    assert by_id["missing"]["status"] == "missing"
    assert by_id["div"]["status"] == "divergent"
    assert by_id["encrypted"]["status"] == "unavailable"
    assert by_id["encrypted"]["reason"] == "encrypted"
    assert by_id["gone"]["status"] == "unavailable"
    assert by_id["gone"]["reason"] == "profile missing"
    # fora do lock o perfil aparece normal; em uso é detectado via flock
    assert by_id["inuse"]["status"] == "missing"
    assert by_id["inuse"]["in_use"] is False
    assert body["template"]["status"] == "missing"

    with InUse(in_use_dir):
        body = (await client.get(f"/api/scripts/{sid}/status")).json()
        by_id = {i["app_id"]: i for i in body["items"]}
        # perfil em uso NÃO fica indisponível (docs/refactor-async-life-cycles.md, §2.3)
        assert by_id["inuse"]["status"] == "missing"
        assert by_id["inuse"]["in_use"] is True
        assert by_id["inuse"]["reason"] == ""
        assert by_id["ok"]["status"] == "applied"

    # sem template: razão explícita na linha fixa
    monkeypatch.delenv("PWM_TEMPLATE_DIR")
    monkeypatch.setattr("pwm.external.template_dir", lambda: None)
    body = (await client.get(f"/api/scripts/{sid}/status")).json()
    assert body["template"] == {"status": "unavailable", "reason": "no template"}


# ------------------------------------------------------------------ mutação


async def test_apply_batch_skips_unavailable_and_is_idempotent(
    client, api_env, monkeypatch
):
    init_db()
    await _auth(client)
    sid = await _create_script(client)

    real = profiles_io.REAL_PROFILES_DIR
    make_profile(real, "profile-ok", 'user_pref("keep", 1);\n')
    make_profile(real, "profile-inuse", 'user_pref("keep", 1);\n')
    enc = profiles_io.archive_path("profile-enc")
    enc.parent.mkdir(parents=True, exist_ok=True)
    enc.write_bytes(b"x")
    for app_id in ("ok", "inuse", "enc"):
        add_site(app_id, name=f"Site {app_id}")
    with get_connection() as conn:
        conn.execute(
            "UPDATE sites SET profile_id = 'profile-enc' WHERE app_id = 'enc'"
        )

    template = api_env.parent / "tmpl"
    template.mkdir()
    monkeypatch.setenv("PWM_TEMPLATE_DIR", str(template))

    with InUse(real / "profile-inuse"):
        resp = await client.post(
            f"/api/scripts/{sid}/apply",
            json={
                "targets": ["ok", "inuse", "enc", "ghost"],
                "include_template": True,
            },
        )
    body = resp.json()

    assert resp.status_code == 200
    # perfil em uso é gravado normalmente (docs/refactor-async-life-cycles.md, §2.3)
    assert body["applied"] == ["ok", "inuse"]
    reasons = {s["id"]: s["reason"] for s in body["skipped"]}
    assert reasons == {
        "enc": "encrypted",
        "ghost": "unknown site",
    }
    assert body["template"]["status"] == "ok"

    applied_file = real / "profile-ok" / "user.js"
    content = applied_file.read_text()
    assert 'user_pref("browser.cache.disk.capacity", 51200);' in content
    assert 'user_pref("keep", 1);' in content  # linhas antigas ficam
    # alvo em uso recebeu a gravação mesmo com o PWA aberto
    in_use_content = (real / "profile-inuse" / "user.js").read_text()
    assert 'user_pref("browser.cache.disk.capacity", 51200);' in in_use_content
    assert 'user_pref("keep", 1);' in in_use_content
    assert 'user_pref("browser.cache.disk.capacity", 51200);' in (
        template / "user.js"
    ).read_text()
    first_bytes = applied_file.read_bytes()

    # idempotência: segunda rodada não toca nos bytes
    resp = await client.post(
        f"/api/scripts/{sid}/apply",
        json={"targets": ["ok"], "include_template": True},
    )
    assert resp.json()["applied"] == ["ok"]
    assert applied_file.read_bytes() == first_bytes


async def test_remove_batch_is_idempotent(client, api_env, monkeypatch):
    init_db()
    await _auth(client)
    sid = await _create_script(client)

    real = profiles_io.REAL_PROFILES_DIR
    make_profile(
        real,
        "profile-dup",
        'user_pref("browser.cache.disk.capacity", 51200);\n'
        'user_pref("keep", 1);\n'
        'user_pref("browser.cache.disk.capacity", 999);\n',
    )
    add_site("dup", name="Site dup")

    template = api_env.parent / "tmpl"
    template.mkdir()
    (template / "user.js").write_text(
        'user_pref("browser.cache.disk.capacity", 51200);\n'
    )
    monkeypatch.setenv("PWM_TEMPLATE_DIR", str(template))

    resp = await client.post(
        f"/api/scripts/{sid}/remove",
        json={"targets": ["dup"], "include_template": True},
    )
    body = resp.json()
    assert body["applied"] == ["dup"]
    assert body["template"]["status"] == "ok"

    content = (real / "profile-dup" / "user.js").read_text()
    assert "browser.cache.disk.capacity" not in content
    assert 'user_pref("keep", 1);' in content
    assert "browser.cache.disk.capacity" not in (template / "user.js").read_text()

    # remover de novo = no-op (mesmo resultado, sem erro)
    resp = await client.post(
        f"/api/scripts/{sid}/remove", json={"targets": ["dup"]}
    )
    assert resp.json()["applied"] == ["dup"]


async def test_batch_requires_targets(client):
    init_db()
    await _auth(client)
    sid = await _create_script(client)

    for action in ("apply", "remove"):
        resp = await client.post(
            f"/api/scripts/{sid}/{action}", json={"targets": []}
        )
        assert resp.status_code == 400


async def test_status_ignores_site_without_profile(client):
    """Guarda: profile_id vazio não pode apontar para a raiz do store."""
    init_db()
    await _auth(client)
    sid = await _create_script(client)
    add_site("noprov", name="Sem profile")
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id = '' WHERE app_id = 'noprov'")

    body = (await client.get(f"/api/scripts/{sid}/status")).json()
    item = body["items"][0]
    assert item["status"] == "unavailable"
    assert item["reason"] == "no profile"

    resp = await client.post(
        f"/api/scripts/{sid}/apply", json={"targets": ["noprov"]}
    )
    assert resp.json()["applied"] == []
    assert resp.json()["skipped"] == [{"id": "noprov", "reason": "no profile"}]


# ------------------------------------------------------- export/import (v1.1)


async def test_export_requires_auth_and_returns_payload(client):
    assert (await client.get("/api/scripts/export")).status_code == 401
    assert (
        await client.post("/api/scripts/import", json={"scripts": []})
    ).status_code == 401

    init_db()
    await _auth(client)
    resp = await client.get("/api/scripts/export")

    assert resp.status_code == 200
    assert "attachment" in resp.headers.get("content-disposition", "")
    assert "pwm-scripts.json" in resp.headers.get("content-disposition", "")
    payload = resp.json()
    assert payload["format"] == "pwm-scripts"
    assert payload["version"] == 1
    # E7: export inclui os seeds (roundtrip fiel)
    assert {s["id"] for s in payload["scripts"]} == {
        "seed-permissoes", "seed-cache-50mb",
    }


async def test_import_merge_upserts_without_touching_others(client):
    init_db()
    await _auth(client)
    created = await _create_script(client, "Meu script")
    payload = (await client.get("/api/scripts/export")).json()
    for s in payload["scripts"]:
        if s["id"] == "seed-cache-50mb":
            s["title"] = "Cache (editado)"
    payload["scripts"].append(
        {
            "id": "novoid",
            "title": "Novo",
            "description": "",
            "prefs": [{"key": "a.b", "value": 1}],
            "sort_order": 9,
        }
    )

    resp = await client.post(
        "/api/scripts/import", json={"scripts": payload["scripts"]}
    )

    assert resp.status_code == 200, resp.text
    # 2 seeds + "Meu script" atualizados, "novoid" criado
    assert resp.json() == {"created": 1, "updated": 3, "removed": 0}
    scripts = {s["id"]: s for s in (await client.get("/api/scripts")).json()}
    assert scripts["seed-cache-50mb"]["title"] == "Cache (editado)"
    assert scripts["novoid"]["prefs"] == [{"key": "a.b", "value": 1}]
    # merge não toca nos demais
    assert scripts[created]["title"] == "Meu script"
    assert scripts["seed-permissoes"]["title"].startswith("Block")


async def test_import_merge_is_idempotent(client):
    init_db()
    await _auth(client)
    payload = (await client.get("/api/scripts/export")).json()

    first = await client.post(
        "/api/scripts/import", json={"scripts": payload["scripts"]}
    )
    second = await client.post(
        "/api/scripts/import", json={"scripts": payload["scripts"]}
    )

    assert first.json() == {"created": 0, "updated": 2, "removed": 0}
    assert second.json() == {"created": 0, "updated": 2, "removed": 0}


async def test_import_replace_removes_missing(client):
    init_db()
    await _auth(client)
    keep = await _create_script(client, "Manter")
    payload = (await client.get("/api/scripts/export")).json()
    only = [s for s in payload["scripts"] if s["id"] == keep]

    resp = await client.post(
        "/api/scripts/import", json={"scripts": only, "replace": True}
    )

    assert resp.status_code == 200
    assert resp.json() == {"created": 0, "updated": 1, "removed": 2}
    ids = {s["id"] for s in (await client.get("/api/scripts")).json()}
    assert ids == {keep}


async def test_import_validation_errors(client):
    init_db()
    await _auth(client)
    dup = {
        "id": "dup",
        "title": "t",
        "prefs": [{"key": "k", "value": 1}],
    }
    cases = [
        [{"title": "", "prefs": [{"key": "a", "value": 1}]}],
        [{"title": "t", "prefs": []}],
        [{"title": "t", "prefs": [{"key": "a", "value": 1.5}]}],
        [{"title": "t", "prefs": [{"key": "", "value": 1}]}],
        [dict(dup), dict(dup)],
    ]
    for scripts in cases:
        resp = await client.post("/api/scripts/import", json={"scripts": scripts})
        assert resp.status_code == 400, f"{scripts!r} -> {resp.text}"
    # entrada não-objeto é rejeitada pelo modelo antes (422)
    resp = await client.post("/api/scripts/import", json={"scripts": ["não sou objeto"]})
    assert resp.status_code == 422

    # nada foi gravado
    ids = {s["id"] for s in (await client.get("/api/scripts")).json()}
    assert ids == {"seed-permissoes", "seed-cache-50mb"}


def test_import_scripts_service_rejects_unknown_envelope(app_env):
    from pwm.scripts import ScriptError, import_scripts

    init_db()
    with pytest.raises(ScriptError, match="Unknown format"):
        import_scripts({"format": "x", "version": 1, "scripts": []})
    with pytest.raises(ScriptError, match="Unsupported version"):
        import_scripts({"format": "pwm-scripts", "version": 9, "scripts": []})
    with pytest.raises(ScriptError, match="scripts' list"):
        import_scripts({"format": "pwm-scripts", "version": 1})


async def test_scripts_allowed_on_sealed_profile(client, api_env, monkeypatch):
    """Lock parcial: user.js fica em claro; scripts continuam disponíveis."""
    from pwm.session import lock_profile

    init_db()
    await _auth(client)
    sid = await _create_script(client)

    pid = "profile-sealed"
    d = profiles_io.profile_path(pid)
    d.mkdir(parents=True)
    (d / "cookies.sqlite").write_bytes(b"cookies-sensiveis")
    (d / "user.js").write_text('user_pref("keep", 1);\n')
    add_site("sealed", name="Site selado")
    with get_connection() as conn:
        conn.execute(
            "UPDATE sites SET profile_id = ? WHERE app_id = 'sealed'", (pid,)
        )
    assert lock_profile(pid, b"\x02" * 32).status == "locked"
    assert profiles_io.archive_path(pid).exists()
    assert not (d / "cookies.sqlite").exists()
    assert (d / "user.js").exists()

    template = api_env.parent / "tmpl"
    template.mkdir()
    monkeypatch.setenv("PWM_TEMPLATE_DIR", str(template))
    body = (await client.get(f"/api/scripts/{sid}/status")).json()
    row = next(i for i in body["items"] if i["app_id"] == "sealed")
    assert row["status"] == "missing"
    resp = await client.post(
        f"/api/scripts/{sid}/apply", json={"targets": ["sealed"]}
    )
    assert resp.status_code == 200
    assert resp.json()["applied"] == ["sealed"]
    assert 'user_pref("browser.cache.disk.capacity", 51200);' in (
        d / "user.js"
    ).read_text()
