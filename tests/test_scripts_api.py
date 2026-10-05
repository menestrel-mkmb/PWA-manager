"""Rotas da aba Scripts: CRUD, status por site e mutação em lote em user.js.

Cobre as decisões D1 (perfis reais + linha fixa do template), D2
(indisponíveis pulados com razão) e D4 (arquivo é a fonte da verdade:
status lido do disco, mutação idempotente).
"""
import base64

from db_helpers import InUse, add_site, init_db, make_profile

from pwm import config, profiles_io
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
        assert expected in resp.json()["detail"]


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
    config.REAL_ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    (config.REAL_ARCHIVE_DIR / "profile-encrypted.aes").write_bytes(b"x")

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
    assert by_id["encrypted"]["reason"] == "criptografado"
    assert by_id["gone"]["status"] == "unavailable"
    assert by_id["gone"]["reason"] == "perfil ausente"
    # fora do lock o perfil aparece normal; em uso é detectado via flock
    assert by_id["inuse"]["status"] == "missing"
    assert body["template"]["status"] == "missing"

    with InUse(in_use_dir):
        body = (await client.get(f"/api/scripts/{sid}/status")).json()
        by_id = {i["app_id"]: i for i in body["items"]}
        assert by_id["inuse"]["status"] == "unavailable"
        assert by_id["inuse"]["reason"] == "em uso"
        assert by_id["ok"]["status"] == "applied"

    # sem template: razão explícita na linha fixa
    monkeypatch.delenv("PWM_TEMPLATE_DIR")
    monkeypatch.setattr("pwm.external.template_dir", lambda: None)
    body = (await client.get(f"/api/scripts/{sid}/status")).json()
    assert body["template"] == {"status": "unavailable", "reason": "sem template"}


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
    config.REAL_ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    (config.REAL_ARCHIVE_DIR / "profile-enc.aes").write_bytes(b"x")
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
    assert body["applied"] == ["ok"]
    reasons = {s["id"]: s["reason"] for s in body["skipped"]}
    assert reasons == {
        "inuse": "em uso",
        "enc": "criptografado",
        "ghost": "site desconhecido",
    }
    assert body["template"]["status"] == "ok"

    applied_file = real / "profile-ok" / "user.js"
    content = applied_file.read_text()
    assert 'user_pref("browser.cache.disk.capacity", 51200);' in content
    assert 'user_pref("keep", 1);' in content  # linhas antigas ficam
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
    assert item["reason"] == "sem profile"

    resp = await client.post(
        f"/api/scripts/{sid}/apply", json={"targets": ["noprov"]}
    )
    assert resp.json()["applied"] == []
    assert resp.json()["skipped"] == [{"id": "noprov", "reason": "sem profile"}]
