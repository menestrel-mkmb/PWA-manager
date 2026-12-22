"""Perfis reais do runtime: listagem e extração dedicada (sem cópia de dados)."""
import base64
import json
from pathlib import Path

import pytest
from db_helpers import add_persona, add_site, assign, init_db

from pwm import catalog, profiles_io
from pwm.db import get_connection
from pwm.runtime_profiles import (
    RuntimeProfileError,
    extract_site_profile,
    list_profiles,
)

KEY_B64 = base64.b64encode(b"\x02" * 32).decode()
P0 = catalog.DEFAULT_PROFILE_ID
P1 = "01SOLOPROFILE00000000000000"
P2 = "01EMPTYPROFILE0000000000000"
NEW = "01NEWDEDICATED000000000000"
BACKUP_SUBDIR = "runtime-profiles"


def _entry(name: str, url: str, profile: str) -> dict:
    return {
        "ulid": name.lower(),
        "profile": profile,
        "config": {
            "name": name,
            "document_url": url,
            "icon_url": f"{url}/icon.png",
        },
        "manifest": {"name": name, "start_url": url},
    }


def _config() -> dict:
    return {
        "profiles": {
            P0: {
                "ulid": P0,
                "name": "Default",
                "description": "Default profile for all web apps",
                "sites": ["app-a", "app-b"],
            },
            P1: {"ulid": P1, "name": "Solo", "description": None, "sites": ["app-c"]},
            P2: {"ulid": P2, "name": "Vazio", "description": None, "sites": []},
        },
        "sites": {
            "app-a": _entry("Alpha", "https://a.example", P0),
            "app-b": _entry("Beta", "https://b.example", P0),
            "app-c": _entry("Gamma", "https://c.example", P1),
        },
    }


def _fw_config(tmp_path: Path, monkeypatch, data: dict | None = None) -> Path:
    path = tmp_path / "firefoxpwa" / "config.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data if data is not None else _config()), encoding="utf-8")
    monkeypatch.setenv("PWM_FIREFOX_CONFIG", str(path))
    return path


@pytest.fixture(autouse=True)
def _no_real_in_use(monkeypatch):
    monkeypatch.setattr(profiles_io, "is_profile_in_use", lambda profile_id: False)


def test_list_profiles_counts_and_badges(app_env, tmp_path, monkeypatch):
    _fw_config(tmp_path, monkeypatch)

    profiles = list_profiles()

    assert [p["profile_id"] for p in profiles] == [P0, P1, P2]
    default, solo, empty = profiles
    assert default["name"] == "Default" and default["is_default"] is True
    assert default["shared"] is True and default["site_count"] == 2
    assert [s["app_id"] for s in default["sites"]] == ["app-a", "app-b"]
    assert default["sites"][0] == {
        "app_id": "app-a", "name": "Alpha", "url": "https://a.example",
    }
    assert solo["name"] == "Solo" and solo["is_default"] is False
    assert solo["shared"] is False and solo["site_count"] == 1
    assert solo["sites"][0]["app_id"] == "app-c"
    assert empty["site_count"] == 0 and empty["sites"] == []


def _seed_db_site(site_id: str = "app-a", profile_id: str = P0) -> None:
    init_db()
    add_persona("p", name="Pessoal", enabled=True)
    add_site(site_id, name="Alpha", url="https://a.example")
    assign("p", site_id)
    with get_connection() as conn:
        conn.execute(
            "UPDATE sites SET profile_id = ? WHERE app_id = ?", (profile_id, site_id)
        )


def _install_fake_create(monkeypatch, new_id: str = NEW, *, empty_dir=True):
    calls: list[tuple[str, Path]] = []

    def fake_create(name: str, path: Path) -> str:
        calls.append((name, path))
        data = json.loads(path.read_text(encoding="utf-8"))
        data["profiles"][new_id] = {
            "ulid": new_id,
            "name": name,
            "description": None,
            "sites": [],
        }
        path.write_text(json.dumps(data), encoding="utf-8")
        if empty_dir:
            profiles_io.profile_path(new_id).mkdir(parents=True, exist_ok=True)
        return new_id

    monkeypatch.setattr("pwm.runtime_profiles._run_profile_create", fake_create)
    return calls


def test_extract_moves_same_app_id_without_copying_data(
    app_env, tmp_path, monkeypatch
):
    path = _fw_config(tmp_path, monkeypatch)
    _seed_db_site("app-a", P0)
    old_dir = profiles_io.profile_path(P0)
    old_dir.mkdir(parents=True)
    (old_dir / "cookies.sqlite").write_bytes(b"old-session")
    calls = _install_fake_create(monkeypatch)

    out = extract_site_profile("app-a", name="Alpha Dedicado")

    assert calls == [("Alpha Dedicado", path)]
    assert out["status"] == "extracted"
    assert out["app_id"] == "app-a"
    assert out["profile_id"] == NEW
    assert out["source_profile_id"] == P0
    assert out["source_shared"] is True
    assert out["db_updated"] is True

    cfg = json.loads(path.read_text(encoding="utf-8"))
    assert cfg["sites"]["app-a"]["profile"] == NEW
    assert cfg["sites"]["app-a"]["config"]["name"] == "Alpha"  # mesmo PWA
    assert cfg["sites"]["app-b"]["profile"] == P0  # vizinho do perfil compartilhado
    assert cfg["profiles"][P0]["sites"] == ["app-b"]
    assert cfg["profiles"][P0]["name"] == "Default"
    assert cfg["profiles"][NEW]["sites"] == ["app-a"]

    # Nenhum dado do perfil antigo foi copiado para o perfil novo.
    assert (profiles_io.profile_path(NEW)).is_dir()
    assert not (profiles_io.profile_path(NEW) / "cookies.sqlite").exists()
    assert (old_dir / "cookies.sqlite").read_bytes() == b"old-session"

    with get_connection() as conn:
        assert conn.execute(
            "SELECT profile_id FROM sites WHERE app_id = 'app-a'"
        ).fetchone()["profile_id"] == NEW
        links = conn.execute(
            "SELECT persona_id FROM persona_sites WHERE app_id = 'app-a'"
        ).fetchall()
    assert [r["persona_id"] for r in links] == ["p"]

    backup = Path(out["backup"])
    assert backup.exists()
    assert backup.parent == app_env / "backups" / BACKUP_SUBDIR
    old = json.loads(backup.read_text(encoding="utf-8"))
    assert old["sites"]["app-a"]["profile"] == P0
    assert (path.parent / "config.json.pwm.bak").exists()


def test_extract_defaults_name_to_site_name(app_env, tmp_path, monkeypatch):
    init_db()
    _fw_config(tmp_path, monkeypatch)
    calls = _install_fake_create(monkeypatch)

    out = extract_site_profile("app-a")

    assert out["name"] == "Alpha"
    assert calls[0][0] == "Alpha"


def test_extract_refuses_profile_in_use(app_env, tmp_path, monkeypatch):
    path = _fw_config(tmp_path, monkeypatch)
    before = path.read_text(encoding="utf-8")
    monkeypatch.setattr(
        profiles_io, "is_profile_in_use", lambda pid: pid == P0
    )

    with pytest.raises(RuntimeProfileError) as exc:
        extract_site_profile("app-a")

    assert exc.value.code == "runtime_profiles.in_use"
    assert exc.value.status == 409
    assert path.read_text(encoding="utf-8") == before
    assert not (app_env / "backups" / BACKUP_SUBDIR).exists()


def test_extract_refuses_already_dedicated(app_env, tmp_path, monkeypatch):
    path = _fw_config(tmp_path, monkeypatch)
    before = path.read_text(encoding="utf-8")

    with pytest.raises(RuntimeProfileError) as exc:
        extract_site_profile("app-c")

    assert exc.value.code == "runtime_profiles.already_dedicated"
    assert path.read_text(encoding="utf-8") == before


def test_extract_unknown_site_not_found(app_env, tmp_path, monkeypatch):
    _fw_config(tmp_path, monkeypatch)

    with pytest.raises(RuntimeProfileError) as exc:
        extract_site_profile("nope")

    assert exc.value.code == "runtime_profiles.site_not_found"
    assert exc.value.status == 404


async def _auth(client):
    await client.post("/api/auth/login", json={"password": "testpw"})
    resp = await client.post("/api/auth/unlock", json={"aes_key_b64": KEY_B64})
    assert resp.status_code == 204, resp.text


async def test_runtime_profiles_api_requires_auth(client):
    assert (await client.get("/api/runtime/profiles")).status_code == 401
    assert (
        await client.post("/api/runtime/profiles/app-a/extract", json={})
    ).status_code == 401


async def test_runtime_profiles_api_list_and_extract(
    client, api_env, tmp_path, monkeypatch
):
    _fw_config(tmp_path, monkeypatch)
    _seed_db_site("app-a", P0)
    _install_fake_create(monkeypatch)
    await _auth(client)

    resp = await client.get("/api/runtime/profiles")
    assert resp.status_code == 200, resp.text
    items = resp.json()["profiles"]
    assert [p["profile_id"] for p in items] == [P0, P1, P2]
    assert items[0]["shared"] is True and items[0]["is_default"] is True

    resp = await client.post(
        "/api/runtime/profiles/app-a/extract",
        json={"name": "Alpha Dedicado"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["profile_id"] == NEW
    assert body["source_profile_id"] == P0
    assert body["source_shared"] is True

    resp = await client.post("/api/runtime/profiles/nope/extract", json={})
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "runtime_profiles.site_not_found"


async def test_runtime_profiles_api_in_use_is_409(
    client, api_env, tmp_path, monkeypatch
):
    _fw_config(tmp_path, monkeypatch)
    _seed_db_site("app-a", P0)
    monkeypatch.setattr(profiles_io, "is_profile_in_use", lambda pid: True)
    await _auth(client)

    resp = await client.post("/api/runtime/profiles/app-a/extract", json={})

    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "runtime_profiles.in_use"
