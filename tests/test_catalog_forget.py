"""Esquecer profile ausente limpa catálogo atual + backup (sem loop)."""
import json
from pathlib import Path

import pytest
from db_helpers import add_persona, add_site, assign, init_db

from pwm import catalog, profiles_io, quarantine
from pwm.catalog import CatalogUnreadableError, forget_profile_sites
from pwm.db import get_connection
from pwm.runtime_sync import sync_runtime_sites
from pwm.sync import resolve_real_missing_forget, run_sync

KEY = b"\x04" * 32
MISS = "01MISSINGPROFILE000000000000"
GOOD = "01HEALTHYPROFILE000000000000"


def _site(name: str, profile: str) -> dict:
    url = f"https://{name.lower()}.example"
    return {
        "ulid": name,
        "profile": profile,
        "config": {"name": name, "document_url": url, "icon_url": ""},
        "manifest": {"name": name, "start_url": url},
    }


def _sample(include_missing: bool = True) -> dict:
    sites = {
        "KEEP": _site("Keep", GOOD),
    }
    profiles = {
        catalog.DEFAULT_PROFILE_ID: {
            "ulid": catalog.DEFAULT_PROFILE_ID, "name": "Default",
            "description": "Default", "sites": [],
        },
        GOOD: {"ulid": GOOD, "name": "Good", "description": None, "sites": ["KEEP"]},
    }
    if include_missing:
        sites["LOST"] = _site("Lost", MISS)
        sites["LOST2"] = _site("Lost2", MISS)
        profiles[MISS] = {
            "ulid": MISS, "name": "Missing", "description": None,
            "sites": ["LOST", "LOST2"],
        }
    return {"sites": sites, "profiles": profiles, "config": {"always_patch": False}}


def _write(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _setup_catalogs(monkeypatch, tmp_path):
    cfg = tmp_path / "firefoxpwa" / "config.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    _write(cfg, _sample())
    bak = catalog.backup_path(cfg)
    assert bak is not None
    bak_data = _sample()
    # entrada extra só no backup, também do profile ausente
    bak_data["sites"]["GHOST"] = _site("Ghost", MISS)
    bak_data["profiles"][MISS]["sites"].append("GHOST")
    _write(bak, bak_data)
    monkeypatch.setenv("PWM_FIREFOX_CONFIG", str(cfg))
    return cfg, bak


def test_forget_profile_cleans_current_and_backup_preserving_rest(
    app_env, monkeypatch, tmp_path
):
    cfg, bak = _setup_catalogs(monkeypatch, tmp_path)

    result = forget_profile_sites(MISS)

    assert set(result["removed_sites"]) == {"LOST", "LOST2", "GHOST"}
    assert result["removed_profile"] is True
    snapshot = Path(result["snapshot"])
    assert snapshot.is_dir()
    assert (snapshot / "config.json").exists()
    assert (snapshot / "config.json.pwm.bak").exists()
    assert json.loads((snapshot / "config.json").read_text()) == _sample()

    for path in (cfg, bak):
        data = json.loads(path.read_text())
        assert "KEEP" in data["sites"]
        assert "LOST" not in data["sites"]
        assert "LOST2" not in data["sites"]
        assert "GHOST" not in data["sites"]
        assert GOOD in data["profiles"]
        assert MISS not in data["profiles"]
        assert data["profiles"][GOOD]["sites"] == ["KEEP"]
        assert data["config"] == {"always_patch": False}

    # nada ressuscita pelo backup/apply_catalog
    catalog.apply_catalog(set())
    data = json.loads(cfg.read_text())
    assert "LOST" not in data["sites"] and MISS not in data["profiles"]


def test_forget_default_profile_never_removes_default_entry(
    app_env, monkeypatch, tmp_path
):
    cfg = tmp_path / "fw.json"
    sites = {"DEFAULTAPP": _site("DefaultApp", catalog.DEFAULT_PROFILE_ID)}
    data = {
        "sites": sites,
        "profiles": {
            catalog.DEFAULT_PROFILE_ID: {
                "ulid": catalog.DEFAULT_PROFILE_ID, "name": "Default",
                "description": None, "sites": ["DEFAULTAPP"],
            },
        },
    }
    _write(cfg, data)
    monkeypatch.setenv("PWM_FIREFOX_CONFIG", str(cfg))

    result = forget_profile_sites(catalog.DEFAULT_PROFILE_ID)

    assert "DEFAULTAPP" not in json.loads(cfg.read_text())["sites"]
    after = json.loads(cfg.read_text())
    assert catalog.DEFAULT_PROFILE_ID in after["profiles"]
    assert result["removed_profile"] is False


def test_resolve_real_missing_forget_cleans_catalog_db_and_does_not_reimport(
    app_env, monkeypatch, tmp_path
):
    cfg, bak = _setup_catalogs(monkeypatch, tmp_path)
    init_db()
    profiles_io.profile_path(GOOD).mkdir(parents=True)
    add_persona(MISS, name="Missing Persona")
    add_site("LOST", name="Lost")
    add_site("KEEP", name="Keep")
    assign(MISS, "LOST")
    with get_connection() as conn:
        conn.execute(
            "UPDATE sites SET profile_id = ? WHERE app_id = 'LOST'", (MISS,)
        )
        conn.execute(
            "UPDATE sites SET profile_id = ? WHERE app_id = 'KEEP'", (GOOD,)
        )
    # o profile real não existe (dir nem .lock.aes) -> anomalia real
    assert any(
        a["type"] == "real_missing_profile" and a["entity_id"] == MISS
        for a in run_sync().anomalies
    )

    removed = resolve_real_missing_forget(MISS, KEY)

    assert removed == 1
    with get_connection() as conn:
        assert conn.execute(
            "SELECT 1 FROM sites WHERE profile_id = ?", (MISS,)
        ).fetchone() is None
        assert conn.execute(
            "SELECT 1 FROM personas WHERE id = ?", (MISS,)
        ).fetchone() is None
    for path in (cfg, bak):
        data = json.loads(path.read_text())
        assert "LOST" not in data["sites"]
        assert MISS not in data["profiles"]
    # cápsula de metadados criada (branch com novo ciclo de recuperação)
    caps = quarantine.list_capsules()["items"]
    assert caps and caps[-1]["anomaly_type"] == "real_missing_profile"
    # sync do runtime não reimporta; scan não volta a acusar
    res = sync_runtime_sites(cfg)
    assert res["imported"] == 0 and res["removed"] == 0
    catalog.apply_catalog(set())
    assert not any(
        a["type"] == "real_missing_profile" for a in run_sync().anomalies
    )


@pytest.mark.parametrize("break_which", ["current", "backup"])
def test_resolve_real_missing_forget_unreadable_catalog_aborts_cleanly(
    app_env, monkeypatch, tmp_path, break_which
):
    cfg, bak = _setup_catalogs(monkeypatch, tmp_path)
    init_db()
    add_site("LOST", name="Lost")
    with get_connection() as conn:
        conn.execute(
            "UPDATE sites SET profile_id = ? WHERE app_id = 'LOST'", (MISS,)
        )
    target = cfg if break_which == "current" else bak
    target.write_text("{quebrado", encoding="utf-8")
    before = {cfg: cfg.read_bytes(), bak: bak.read_bytes()}

    with pytest.raises(CatalogUnreadableError):
        resolve_real_missing_forget(MISS, KEY)

    assert {cfg: cfg.read_bytes(), bak: bak.read_bytes()} == before
    with get_connection() as conn:
        assert conn.execute(
            "SELECT 1 FROM sites WHERE app_id = 'LOST'"
        ).fetchone() is not None
    # falha antes da cápsula: nenhuma cápsula órfã
    assert quarantine.list_capsules()["items"] == []


def test_resolve_real_missing_forget_without_catalog_still_works(app_env):
    init_db()
    add_site("LOST", name="Lost")
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id = ? WHERE app_id = 'LOST'", (MISS,))
    assert resolve_real_missing_forget(MISS) == 1
    with get_connection() as conn:
        assert conn.execute("SELECT 1 FROM sites WHERE app_id = 'LOST'").fetchone() is None


async def test_api_real_missing_forget_catalog_unreadable_returns_409(
    client, api_env, monkeypatch, tmp_path
):
    import base64

    cfg = tmp_path / "fw-bad.json"
    cfg.write_text("{quebrado", encoding="utf-8")
    monkeypatch.setenv("PWM_FIREFOX_CONFIG", str(cfg))
    init_db()
    add_site("LOST", name="Lost")
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id = ? WHERE app_id = 'LOST'", (MISS,))
    key_b64 = base64.b64encode(KEY).decode()
    await client.post("/api/auth/login", json={"password": "testpw"})
    r = await client.post("/api/auth/unlock", json={"aes_key_b64": key_b64})
    assert r.status_code == 204

    resp = await client.post("/api/recovery/resolve", json={
        "type": "real_missing_profile", "entity_id": MISS, "action": "forget",
    })
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "recovery.catalog_unreadable"
    with get_connection() as conn:
        assert conn.execute(
            "SELECT 1 FROM sites WHERE app_id = 'LOST'"
        ).fetchone() is not None
