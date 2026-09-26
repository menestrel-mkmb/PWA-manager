"""Guardas do catalog lock reversível (Fase 9, F9-D1/D2/D8).

O manager edita o `config.json` do firefoxpwa com backup integral + escrita
atômica, removendo sites inativos (e profiles esvaziados, nunca o Default) e
revertendo byte-a-byte.
"""
import json
import os
from pathlib import Path

from db_helpers import add_persona, add_site, assign, init_db

from pwm import catalog


def _write_catalog(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=2))
    os.chmod(path, 0o600)


def _sample() -> dict:
    return {
        "sites": {
            "APP1": {"ulid": "APP1", "profile": "P1", "config": {"name": "App 1"}},
            "APP2": {"ulid": "APP2", "profile": "P2", "config": {"name": "App 2"}},
        },
        "profiles": {
            catalog.DEFAULT_PROFILE_ID: {
                "ulid": catalog.DEFAULT_PROFILE_ID, "name": "Default", "sites": [],
            },
            "P1": {"ulid": "P1", "name": "App 1", "sites": ["APP1"]},
            "P2": {"ulid": "P2", "name": "App 2", "sites": ["APP2"]},
        },
        "config": {"always_patch": False},
    }


def _cfg(tmp_path: Path, monkeypatch) -> Path:
    cfg = tmp_path / "fw.json"
    _write_catalog(cfg, _sample())
    monkeypatch.setenv("PWM_FIREFOX_CONFIG", str(cfg))
    return cfg


def test_apply_catalog_suspends_site_and_removes_empty_profile(
    app_env, monkeypatch, tmp_path
):
    cfg = _cfg(tmp_path, monkeypatch)

    result = catalog.apply_catalog({"APP1"})

    data = json.loads(cfg.read_text())
    assert "APP1" not in data["sites"]
    assert "APP2" in data["sites"]
    assert "P1" not in data["profiles"]
    assert "P2" in data["profiles"]
    assert result["suspended"] == ["APP1"]
    assert result["profiles_removed"] == ["P1"]
    assert result["changed"] is True


def test_apply_catalog_never_touches_default(app_env, monkeypatch, tmp_path):
    cfg = tmp_path / "fw.json"
    data = _sample()
    data["sites"]["APP1"]["profile"] = catalog.DEFAULT_PROFILE_ID
    data["profiles"][catalog.DEFAULT_PROFILE_ID]["sites"] = ["APP1"]
    _write_catalog(cfg, data)
    monkeypatch.setenv("PWM_FIREFOX_CONFIG", str(cfg))

    catalog.apply_catalog({"APP1"})

    out = json.loads(cfg.read_text())
    assert catalog.DEFAULT_PROFILE_ID in out["profiles"]
    assert out["profiles"][catalog.DEFAULT_PROFILE_ID]["sites"] == []


def test_apply_catalog_restores_active_site(app_env, monkeypatch, tmp_path):
    cfg = _cfg(tmp_path, monkeypatch)
    original = json.loads(cfg.read_text())

    catalog.apply_catalog({"APP1"})
    catalog.apply_catalog(set())  # reativação

    assert json.loads(cfg.read_text()) == original


def test_apply_catalog_is_idempotent(app_env, monkeypatch, tmp_path):
    cfg = _cfg(tmp_path, monkeypatch)

    catalog.apply_catalog({"APP1"})
    mtime = cfg.stat().st_mtime_ns
    result = catalog.apply_catalog({"APP1"})

    assert result["changed"] is False
    assert cfg.stat().st_mtime_ns == mtime


def test_restore_catalog_is_idempotent(app_env, monkeypatch, tmp_path):
    cfg = _cfg(tmp_path, monkeypatch)
    original = json.loads(cfg.read_text())

    catalog.apply_catalog({"APP1"})

    assert catalog.restore_catalog() is True
    assert json.loads(cfg.read_text()) == original
    assert catalog.restore_catalog() is True
    assert json.loads(cfg.read_text()) == original


def test_backup_created_once(app_env, monkeypatch, tmp_path):
    _cfg(tmp_path, monkeypatch)

    bak = catalog.backup_catalog()
    assert bak is not None and bak.exists()
    bak.write_text("SENTINEL")

    catalog.backup_catalog()

    assert bak.read_text() == "SENTINEL"


def test_catalog_drift_detects_recreated_site(app_env, monkeypatch, tmp_path):
    cfg = _cfg(tmp_path, monkeypatch)

    catalog.apply_catalog({"APP1"})
    assert catalog.catalog_drift({"APP1"}) == []

    data = json.loads(cfg.read_text())
    data["sites"]["APP1"] = {
        "ulid": "APP1", "profile": "P1", "config": {"name": "App 1"},
    }
    _write_catalog(cfg, data)

    assert catalog.catalog_drift({"APP1"}) == ["APP1"]


def test_save_is_atomic_and_restricted(app_env, monkeypatch, tmp_path):
    cfg = _cfg(tmp_path, monkeypatch)

    catalog.save_catalog({"sites": {}, "profiles": {}})

    assert oct(cfg.stat().st_mode & 0o777) == "0o600"
    assert not (tmp_path / "fw.json.pwm.tmp").exists()


def test_apply_state_suspends_catalog(app_env, monkeypatch, tmp_path):
    """Integração: apply_state reflete inativos no catálogo (F9-D1)."""
    from pwm.db import get_connection
    from pwm.effective import apply_state

    cfg = _cfg(tmp_path, monkeypatch)
    init_db()
    add_persona("p", enabled=False)
    add_site("APP1", name="App 1")
    assign("p", "APP1")
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id = 'P1' WHERE app_id = 'APP1'")

    apply_state()  # sem vault_key: só visibilidade + catálogo

    data = json.loads(cfg.read_text())
    assert "APP1" not in data["sites"]
    assert "P1" not in data["profiles"]


def test_suspended_sites_not_reported_as_stale(app_env, monkeypatch, tmp_path):
    """Fase 9: site suspenso pelo lock não pode virar `stale_site`."""
    from db_helpers import add_persona, add_site, assign, init_db

    from pwm.db import get_connection
    from pwm.effective import apply_state
    from pwm.sync import run_sync

    _cfg(tmp_path, monkeypatch)
    init_db()
    add_persona("p", enabled=False)
    add_site("APP1", name="App 1")
    assign("p", "APP1")
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id = 'P1' WHERE app_id = 'APP1'")

    apply_state()  # suspende APP1 no catálogo

    assert catalog.suspended_sites() == {"APP1"}
    report = run_sync()
    assert "stale_site" not in {a["type"] for a in report.anomalies}


def test_catalog_drift_aggregated(app_env, monkeypatch, tmp_path):
    """F10-D8: catalog_drift vira um único item agregado (entity_id='*')."""
    from db_helpers import add_persona, add_site, assign, init_db

    from pwm.db import get_connection
    from pwm.sync import run_sync

    _cfg(tmp_path, monkeypatch)
    init_db()
    add_persona("p", enabled=False)
    add_site("APP1", name="App 1")
    assign("p", "APP1")
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id = 'P1' WHERE app_id = 'APP1'")

    report = run_sync()
    drifts = [a for a in report.anomalies if a["type"] == "catalog_drift"]

    assert len(drifts) == 1
    assert drifts[0]["entity_id"] == "*"
    assert drifts[0]["details"]["count"] == 1


def test_backup_is_owner_only(app_env, monkeypatch, tmp_path):
    """Fase 11 (F11-E3): o `.pwm.bak` guarda TODOS os sites (inclusive os
    suspensos), então não pode ficar legível para outros usuários."""
    cfg = _cfg(tmp_path, monkeypatch)
    os.chmod(cfg, 0o644)  # permissão comum do config.json antes da 1ª escrita

    bak = catalog.backup_catalog()

    assert bak is not None and bak.exists()
    assert bak.stat().st_mode & 0o777 == 0o600
    assert cfg.exists()


def test_existing_backup_is_hardened(app_env, monkeypatch, tmp_path):
    """Backup antigo com permissão frouxa endurece na próxima chamada."""
    _cfg(tmp_path, monkeypatch)
    bak = catalog.backup_catalog()
    os.chmod(bak, 0o644)

    catalog.backup_catalog()

    assert bak.stat().st_mode & 0o777 == 0o600


def test_backup_picks_up_sites_installed_after_first_snapshot(
    app_env, monkeypatch, tmp_path
):
    """Fase 11 (F11-D6): site instalado DEPOIS do `.pwm.bak` não pode ser
    perdido quando for suspenso e reativado (o backup é a fonte de reativação)."""
    cfg = _cfg(tmp_path, monkeypatch)
    catalog.backup_catalog()  # snapshot inicial, criado na 1ª escrita

    # Instalação externa realizada depois do snapshot
    data = json.loads(cfg.read_text())
    data["sites"]["APP3"] = {"ulid": "APP3", "profile": "P3", "config": {"name": "App 3"}}
    data["profiles"]["P3"] = {"ulid": "P3", "name": "App 3", "sites": ["APP3"]}
    cfg.write_text(json.dumps(data, indent=2))
    os.chmod(cfg, 0o600)

    catalog.apply_catalog(set())  # nada suspenso -> snapshot regenerado

    catalog.apply_catalog({"APP3"})
    assert "APP3" not in json.loads(cfg.read_text())["sites"]

    catalog.apply_catalog(set())  # reativação
    assert "APP3" in json.loads(cfg.read_text())["sites"]
