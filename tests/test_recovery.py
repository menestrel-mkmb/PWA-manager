import json
import shutil
import stat
from pathlib import Path

import pytest
from db_helpers import init_db

from pwm import config, recovery
from pwm.recovery import run_full_scan


def test_empty_state_is_virgin(app_env):
    # Estado virgem (web-first-run A1): sem DB/cofre/sentinela/.aes não há
    # veredicto de integridade — db_ok=None, não False.
    m = run_full_scan()
    assert m["integrity"]["db_ok"] is None
    assert all(v == [] for v in m["anomalies"].values())
    assert m["requires_auth"] is False        # estado vazio não é anomalia


def test_virgin_strict_does_not_abort(app_env):
    run_full_scan(strict=True)                # SystemExit = falha do teste


def test_virgin_with_orphan_vault_still_does_not_abort(app_env):
    """Janela pós-initialize/pré-unlock: vault.json sem DB/sentinela/.aes."""
    (app_env / "vault.json").write_text(
        json.dumps({"salt_b64": "AAAA", "iterations": 600000})
    )
    m = run_full_scan(strict=True)
    assert m["integrity"]["db_ok"] is None


def test_strict_aborts_when_sentinel_without_db(app_env):
    """Cofre desbloqueado antes perdeu o DB: sentinela sem DB = perda real."""
    (app_env / "key-sentinel.aes").write_bytes(b"\x00" * 64)
    with pytest.raises(SystemExit):
        run_full_scan(strict=True)


def test_strict_aborts_when_aes_without_db(app_env):
    (app_env / "profiles" / "orphan.aes").write_bytes(b"\x00" * 64)
    with pytest.raises(SystemExit):
        run_full_scan(strict=True)



def test_orphans_and_unmanaged_detected(app_env):
    (app_env / "profiles" / "orphan.aes").write_bytes(b"\x00" * 64)
    (app_env / "profiles" / "stray-dir").mkdir()
    (app_env / "profiles" / "stray-dir" / "user.js").write_text("x")
    m = run_full_scan()
    assert "orphan" in m["anomalies"]["orphan_archives"]
    assert "stray-dir" in m["anomalies"]["unmanaged_decrypted"]
    assert m["requires_auth"] is True


def test_empty_orphan_dir_is_not_anomaly(app_env):
    init_db()
    (app_env / "profiles" / "ghost").mkdir()
    m = run_full_scan()
    assert m["anomalies"]["unmanaged_decrypted"] == []
    assert m["requires_auth"] is False


def test_scan_survives_missing_profiles_dir(app_env):
    shutil.rmtree(app_env / "profiles")
    m = run_full_scan()
    assert m["anomalies"]["orphan_archives"] == []


def test_manifest_written_to_redirected_path(app_env):
    m = run_full_scan()
    saved = json.loads(recovery.manifest_path().read_text())
    assert saved["timestamp"] == m["timestamp"]


def test_manifest_lives_under_data_dir_with_0600(app_env):
    """Achado 10: manifesto vai para DATA_DIR (0600), nunca /tmp previsível."""
    path = recovery.manifest_path()
    assert Path(path).resolve().is_relative_to(config.DATA_DIR.resolve()), (
        f"audit #10: manifest path is not under DATA_DIR: {path}"
    )
    run_full_scan()
    assert stat.S_IMODE(Path(path).stat().st_mode) == 0o600
