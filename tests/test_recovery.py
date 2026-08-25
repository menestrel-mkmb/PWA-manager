import json
import shutil

import pwm.recovery as recovery
from pwm.recovery import run_full_scan


def test_empty_state_is_clean(app_env):
    m = run_full_scan()
    assert m["integrity"]["db_ok"] is False   # DB ainda não foi inicializado
    assert all(v == [] for v in m["anomalies"].values())
    assert m["requires_auth"] is False        # estado vazio não é anomalia


def test_orphans_and_unmanaged_detected(app_env):
    (app_env / "profiles" / "orphan.aes").write_bytes(b"\x00" * 64)
    (app_env / "profiles" / "stray-dir").mkdir()
    m = run_full_scan()
    assert "orphan" in m["anomalies"]["orphan_archives"]
    assert "stray-dir" in m["anomalies"]["unmanaged_decrypted"]
    assert m["requires_auth"] is True


def test_scan_survives_missing_profiles_dir(app_env):
    shutil.rmtree(app_env / "profiles")
    m = run_full_scan()
    assert m["anomalies"]["orphan_archives"] == []


def test_manifest_written_to_redirected_path(app_env):
    m = run_full_scan()
    saved = json.loads(recovery.MANIFEST_PATH.read_text())
    assert saved["timestamp"] == m["timestamp"]
