"""Auto-resolução, relatório pós-unlock e enriquecimento do manifesto."""
import base64
import json

from db_helpers import InUse, add_persona, add_site, assign, init_db

from pwm import config, profiles_io, quarantine, recovery_auto, recovery_state
from pwm.db import get_connection
from pwm.sync import run_sync

KEY = b"\x03" * 32
KEY_B64 = base64.b64encode(KEY).decode()


def _vault():
    path = config.VAULT_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    salt = b"\x05" * 16
    path.write_text(json.dumps({
        "salt_b64": base64.b64encode(salt).decode(),
        "iterations": 1000, "hash": "SHA-256", "key_size": 32,
    }))
    return salt


def test_auto_resolve_handles_unique_anomalies_and_reports(app_env):
    init_db()
    _vault()
    # config drift
    live = config.LIVE_CONFIG_PATH
    live.write_text('{"old": true}\n')
    # orphan archive
    orphan = app_env / "profiles" / "orphan.aes"
    orphan.write_bytes(b"x")
    # managed pending_decrypt
    add_persona("pd", name="Persona PD", enabled=False)
    d = app_env / "profiles" / "pd"
    d.mkdir()
    (d / "user.js").write_text("x")
    (app_env / "profiles" / "pd.aes").write_bytes(b"archive")
    # real pending_decrypt
    add_site("app1", name="YouTube")
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id='P1' WHERE app_id='app1'")
    prof = profiles_io.profile_path("P1")
    prof.mkdir()
    (prof / "cookies.sqlite").write_bytes(b"cookie")
    (prof / "user.js").write_text("keep")
    profiles_io.archive_path("P1").parent.mkdir(parents=True, exist_ok=True)
    profiles_io.archive_path("P1").write_bytes(b"PWM2\x01" + b"\x00" * 48)

    created = recovery_auto.auto_resolve(KEY)
    types = {i["type"] for i in created}
    assert types >= {
        "config_drift", "orphan_archive", "pending_decrypt",
        "real_pending_decrypt",
    }
    # live config regenerated, orphan gone, dirs quarantined, .aes kept
    assert json.loads(live.read_text()) == {"personas": {}, "sites": {}}
    assert not orphan.exists()
    assert not d.exists()
    assert (app_env / "profiles" / "pd.aes").exists()
    assert not (prof / "cookies.sqlite").exists()
    assert (prof / "user.js").exists()
    assert profiles_io.archive_path("P1").exists()

    payload = recovery_auto.report_payload()
    assert payload["report_pending"] is True
    assert all(i["entity_name"] for i in payload["auto_resolved"])
    qids = [i["quarantine_id"] for i in payload["auto_resolved"] if i["quarantine_id"]]
    assert len(qids) == 4
    assert all(i["quarantine_status"] == "available" for i in payload["auto_resolved"])

    # second run: nothing left to auto-resolve
    assert recovery_auto.auto_resolve(KEY) == []
    # ack
    assert recovery_state.acknowledge_report() == len(created)
    assert recovery_auto.report_payload()["report_pending"] is False
    assert len(recovery_state.load_report_items()) == len(created)


def test_auto_resolve_keeps_manual_anomalies_and_enriches_names(app_env):
    init_db()
    _vault()
    add_persona("legacy", name="Antiga")
    add_site("site-1", name="YouTube", url="https://youtube.com")
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id='P1' WHERE app_id='site-1'")
    # unmanaged non-empty dir (manual)
    stray = app_env / "profiles" / "stray"
    stray.mkdir()
    (stray / "user.js").write_text("x")
    # missing_profile (manual): persona without dir/.aes
    add_persona("ghost", name="Fantasma")
    # real_missing_profile (manual)
    profile_sites = profiles_io.profile_path("P1")
    assert not profile_sites.exists()

    report = run_sync()
    created = recovery_auto.auto_resolve(KEY)
    assert created == []
    report2 = run_sync()
    enriched = recovery_auto.enrich_anomalies(report2)
    by_type = {a["type"]: a for a in enriched}
    assert by_type["unmanaged_decrypted"]["subject"]["name"] == "stray"
    missing = [
        a for a in enriched
        if a["type"] == "missing_profile" and a["entity_id"] == "ghost"
    ]
    assert missing and missing[0]["subject"]["name"] == "Fantasma"
    assert by_type["real_missing_profile"]["subject"]["name"] == "YouTube"
    assert by_type["real_missing_profile"]["subject"]["sites"][0]["url"] == "https://youtube.com"
    assert "stale_site" not in {a["type"] for a in report.anomalies}


def test_auto_resolve_failure_is_recorded_and_not_mutated(app_env):
    init_db()
    _vault()
    add_site("app1", name="YouTube")
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id='P1' WHERE app_id='app1'")
    prof = profiles_io.profile_path("P1")
    prof.mkdir()
    (prof / "cookies.sqlite").write_bytes(b"cookie")
    profiles_io.archive_path("P1").parent.mkdir(parents=True, exist_ok=True)
    profiles_io.archive_path("P1").write_bytes(b"PWM2\x01" + b"\x00" * 48)

    with InUse(prof):
        created = recovery_auto.auto_resolve(KEY)
    assert created == []
    assert (prof / "cookies.sqlite").exists()
    report = recovery_auto.enrich_anomalies(run_sync())
    anomaly = next(a for a in report if a["type"] == "real_pending_decrypt")
    assert "in use" in anomaly["auto_failure"].lower()
    assert quarantine.list_capsules()["items"] == []


def test_restored_capsule_suppresses_auto_resolution(app_env):
    init_db()
    _vault()
    orphan = app_env / "profiles" / "o.aes"
    orphan.write_bytes(b"x")
    created = recovery_auto.auto_resolve(KEY)
    assert created and created[0]["type"] == "orphan_archive"
    cap_id = created[0]["quarantine_id"]
    assert cap_id
    # restaura -> suprime auto
    quarantine.restore_capsule(cap_id, KEY)
    assert orphan.exists()
    assert recovery_state.is_auto_suppressed("orphan_archive", "o")
    recovery_auto.auto_resolve(KEY)
    assert orphan.exists(), "auto-resolução não pode desfazer o restore explícito"
    enriched = recovery_auto.enrich_anomalies(run_sync())
    assert any(a.get("auto_paused") for a in enriched)


async def test_manifest_api_reports_auto_resolution_after_unlock(client, api_env):
    init_db()
    _vault()
    live = config.LIVE_CONFIG_PATH
    live.write_text('{"drift": true}\n')

    await client.post("/api/auth/login", json={"password": "testpw"})
    r = await client.post("/api/auth/unlock", json={"aes_key_b64": KEY_B64})
    assert r.status_code == 204

    body = (await client.get("/api/recovery/manifest")).json()
    assert body["requires_auth"] is False
    assert body["report_pending"] is True
    assert body["auto_resolved"][0]["type"] == "config_drift"
    assert body["auto_resolved"][0]["quarantine_status"] == "available"
    assert body["backup_issues"] == []

    ack = await client.post("/api/recovery/report/ack")
    assert ack.status_code == 200
    body2 = (await client.get("/api/recovery/manifest")).json()
    assert body2["report_pending"] is False


def test_persona_import_creates_profile_dir_no_missing_profile(app_env):
    init_db()
    from pwm.personas import import_personas

    payload = {
        "format": "pwm-personas",
        "version": 1,
        "personas": [
            {"id": "imp1", "name": "Importada", "enabled": False,
             "sort_order": 1, "site_ids": []},
        ],
        "sites": [],
    }
    import_personas(payload)
    report = run_sync()
    assert not [
        a for a in report.anomalies
        if a["type"] == "missing_profile" and a["entity_id"] == "imp1"
    ]


def test_runtime_reimport_same_app_id_restores_persona_links(app_env, monkeypatch):
    init_db()
    add_persona("p", name="P", enabled=True)
    add_site("sumiu", name="Sumiu")
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id='P1' WHERE app_id='sumiu'")
    assign("p", "sumiu")
    cfg = app_env.parent / "fw.json"
    cfg.write_text(json.dumps({"sites": {}}))
    monkeypatch.setenv("PWM_FIREFOX_CONFIG", str(cfg))
    from pwm.runtime_sync import sync_runtime_sites

    sync_runtime_sites(cfg)
    # mesmo app_id volta no runtime (ex.: outro SO com DB compartilhado)
    cfg.write_text(json.dumps({"sites": {"sumiu": {
        "config": {"name": "Sumiu", "document_url": "https://sumiu.example"},
        "manifest": {"name": "Sumiu", "start_url": "https://sumiu.example"},
        "profile": "P1",
    }}}))
    result = sync_runtime_sites(cfg)
    assert result["imported"] == 1
    with get_connection() as conn:
        links = [
            r["persona_id"] for r in conn.execute(
                "SELECT persona_id FROM persona_sites WHERE app_id='sumiu'"
            ).fetchall()
        ]
    assert links == ["p"]


def test_auto_resolve_reapplies_desktop_and_catalog_without_capsule(
    app_env, monkeypatch, tmp_path
):
    from pwm.desktop import APPS_DIR, toggle_visibility

    init_db()
    _vault()
    add_persona("p", enabled=False)
    add_site("APP1", name="App 1")
    assign("p", "APP1")
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id='P1' WHERE app_id='APP1'")
    # desktop drift: launcher oculto recriado visível
    (APPS_DIR / "APP1.desktop").write_text("[Desktop Entry]\n")
    toggle_visibility("APP1", hide=True)
    (APPS_DIR / "APP1.desktop").write_text("[Desktop Entry]\n")
    # catalog drift: APP1 suspenso reaparece no config do runtime
    cfg = tmp_path / "fw.json"
    cfg.write_text(json.dumps({
        "sites": {"APP1": {"ulid": "APP1", "profile": "P1",
                           "config": {"name": "App 1"}}},
        "profiles": {"P1": {"ulid": "P1", "name": "App 1", "sites": ["APP1"]}},
    }))
    monkeypatch.setenv("PWM_FIREFOX_CONFIG", str(cfg))

    created = recovery_auto.auto_resolve(KEY)
    types = {i["type"] for i in created}
    assert {"desktop_visibility_drift", "catalog_drift"} <= types
    # reversed without quarantine capsule
    for item in created:
        if item["type"] in {"desktop_visibility_drift", "catalog_drift"}:
            assert item["quarantine_id"] is None
    assert not (APPS_DIR / "APP1.desktop").exists()
    assert "APP1" not in json.loads(cfg.read_text())["sites"]
    assert quarantine.list_capsules()["items"] == []
