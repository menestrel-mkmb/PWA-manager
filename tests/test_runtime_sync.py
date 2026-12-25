"""Reconciliação runtime ↔ DB: eventos recentes e reinstalação."""
import base64
import json
from pathlib import Path

from db_helpers import add_persona, add_site, assign, init_db

from pwm import profiles_io
from pwm.db import get_connection
from pwm.runtime_sync import (
    dismiss_event,
    load_events,
    reinstall_event,
    sync_runtime_sites,
)

KEY_B64 = base64.b64encode(b"\x02" * 32).decode()


def _fw(tmp_path, monkeypatch, sites: dict) -> Path:
    path = tmp_path / "firefoxpwa.json"
    path.write_text(json.dumps({"sites": sites}), encoding="utf-8")
    monkeypatch.setenv("PWM_FIREFOX_CONFIG", str(path))
    return path


def _entry(name="Site", url="https://site.example", profile="P1"):
    return {
        "config": {"name": name, "document_url": url, "icon_url": ""},
        "manifest": {"name": name, "start_url": url},
        "profile": profile,
    }


def _seed_removed_event(app_env, tmp_path, monkeypatch):
    init_db()
    add_persona("p", name="P", enabled=True)
    add_site("sumiu", name="Sumiu", url="https://sumiu.example")
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id='P1' WHERE app_id='sumiu'")
    assign("p", "sumiu")
    cfg = _fw(tmp_path, monkeypatch, {})
    sync_runtime_sites(cfg)
    return next(e for e in load_events() if e["kind"] == "removed")


def test_dismiss_event_keeps_profile_and_sealed_archive(app_env, tmp_path, monkeypatch):
    ev = _seed_removed_event(app_env, tmp_path, monkeypatch)
    d = profiles_io.profile_path("P1")
    d.mkdir(parents=True)
    archive = profiles_io.archive_path("P1")
    archive.parent.mkdir(parents=True, exist_ok=True)
    archive.write_bytes(b"selado")

    assert dismiss_event(ev["id"]) == {"dismissed": ev["id"]}

    assert not any(e["id"] == ev["id"] for e in load_events())
    assert d.is_dir() and archive.exists()


def test_runtime_sync_change_marks_reconcile_pending(app_env, tmp_path, monkeypatch):
    from pwm.effective import (
        apply_generation,
        reconcile_pending,
        set_reconcile_pending,
    )

    init_db()
    cfg = _fw(tmp_path, monkeypatch, {
        "newapp": _entry(name="New", url="https://new.example", profile="P-NEW"),
    })
    set_reconcile_pending(False)
    before = apply_generation()

    result = sync_runtime_sites(cfg)

    assert result["changed"] is True
    assert reconcile_pending() is True
    assert apply_generation() > before


def test_reinstall_event_same_profile_restores_personas(app_env, tmp_path, monkeypatch):
    ev = _seed_removed_event(app_env, tmp_path, monkeypatch)
    cfg = tmp_path / "firefoxpwa.json"

    def fake_install(event: dict) -> str:
        cfg.write_text(
            json.dumps({"sites": {
                "NOVOID": _entry(
                    name=event["name"], url=event["url"],
                    profile=event["profile_id"],
                )
            }}),
            encoding="utf-8",
        )
        return "NOVOID"

    monkeypatch.setattr(
        "pwm.runtime_sync._run_site_install", fake_install
    )
    out = reinstall_event(ev["id"])

    assert out == {
        "status": "reinstalled",
        "app_id": "NOVOID",
        "profile_id": "P1",
        "personas": ["p"],
    }
    with get_connection() as conn:
        site = conn.execute(
            "SELECT name, profile_id FROM sites WHERE app_id='NOVOID'"
        ).fetchone()
        links = conn.execute(
            "SELECT persona_id FROM persona_sites WHERE app_id='NOVOID'"
        ).fetchall()
    assert site["name"] == "Sumiu" and site["profile_id"] == "P1"
    assert [r["persona_id"] for r in links] == ["p"]
    events = load_events()
    stored = next(e for e in events if e["id"] == ev["id"])
    assert stored["resolved"] is True
    assert stored["reinstalled_app_id"] == "NOVOID"
    assert any(
        e["kind"] == "added" and e["app_id"] == "NOVOID" for e in events
    ), "evento added do PWA reinstalado foi perdido"


async def test_events_api_list_dismiss_and_reinstall_errors(client, api_env):
    init_db()
    add_persona("p", name="P", enabled=True)
    add_site("sumiu", name="Sumiu")
    assign("p", "sumiu")
    await client.post("/api/auth/login", json={"password": "testpw"})
    await client.post("/api/auth/unlock", json={"aes_key_b64": KEY_B64})

    resp = await client.get("/api/sites/events")
    assert resp.status_code == 200
    assert isinstance(resp.json()["items"], list)
    assert (await client.post("/api/sites/events/nope/dismiss")).status_code == 404
    assert (await client.post("/api/sites/events/nope/reinstall")).status_code == 404
