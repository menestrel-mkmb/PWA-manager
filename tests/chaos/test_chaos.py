"""Testes de caos — falhas reais simuladas em subprocessos isolados.

Isolamento por ENV (PWM_*): cada teste nasce num filesystem próprio.
Nunca toca o data/ real do repositório (armadilha nº 1 do doc).
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def _run(env, args, input=None, timeout=120):
    return subprocess.run(
        [sys.executable, "-m", "pwm.cli", *args],
        capture_output=True, text=True, env=env, cwd=str(REPO), check=False,
        input=input, timeout=timeout,
    )


@pytest.fixture
def chaos(tmp_path):
    data = tmp_path / "data"
    live = tmp_path / "live-config.json"
    real_profiles = tmp_path / "real-profiles"

    env = os.environ.copy()
    env.update({
        "PWM_DATA_DIR": str(data),
        "PWM_LIVE_CONFIG": str(live),
        "PWM_REAL_PROFILES_DIR": str(real_profiles),
        "PWM_REAL_ARCHIVE_DIR": str(data / "real-profiles"),
        "PWM_LOG_LEVEL": "ERROR",
        "PYTHONPATH": str(REPO),
    })
    r = _run(env, ["init"], input="chaospw\nchaospw\n")
    assert r.returncode == 0, r.stderr

    return {
        "env": env,
        "data": data,
        "profiles": data / "profiles",
        "real_profiles": real_profiles,
        "backups": data / "backups",
        "db": data / "persona_manager.db",
        "live": live,
    }


def test_power_loss_pending_decrypt_detected(chaos):
    """kill -9 no meio do ciclo: dir parcial + .aes coexistem."""
    profiles = chaos["profiles"]

    code = (
        "from pwm.crypto import encrypt_profile;"
        "from pwm.config import PROFILES_DIR;"
        "encrypt_profile(b'data', b'pw', PROFILES_DIR / 'demo.aes')"
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True,
                       text=True, env=chaos["env"], cwd=str(REPO),
                       timeout=60, check=False)
    assert r.returncode == 0, r.stderr

    partial = profiles / "demo"
    partial.mkdir()
    (partial / "user.js").write_bytes(b"parcial")

    result = _run(chaos["env"], ["recovery", "--full-scan"])
    assert result.returncode == 0, result.stderr
    manifest = json.loads(result.stdout)

    assert manifest["anomalies"]["pending_decrypt"] == ["demo"]
    assert manifest["requires_auth"] is True

    # Há caminho explícito de resolução => strict NÃO aborta o boot
    assert _run(chaos["env"], ["recovery", "--full-scan", "--strict"]).returncode == 0


def test_corrupt_header_reported_not_crashed(chaos):
    (chaos["profiles"] / "corrupt.aes").write_bytes(b"\xff" * 64)

    result = _run(chaos["env"], ["recovery", "--full-scan"])

    assert result.returncode == 0
    manifest = json.loads(result.stdout)
    assert manifest["anomalies"]["orphan_archives"] == ["corrupt"]


def test_unmanaged_detected_lowercase(chaos):
    ext = chaos["profiles"] / "external-app"
    ext.mkdir()
    (ext / "user.js").write_text('pref("test", true);')

    result = _run(chaos["env"], ["sync"])

    assert "unmanaged_decrypted" in result.stdout
    assert "external-app" in result.stdout


def test_strict_aborts_on_corrupt_db_but_plain_warns(chaos):
    chaos["db"].write_bytes(b"nao-e-sqlite" * 16)

    assert _run(chaos["env"], ["recovery", "--full-scan", "--strict"]).returncode != 0
    assert _run(chaos["env"], ["recovery", "--full-scan"]).returncode == 0

    verify = _run(chaos["env"], ["db", "verify-integrity"])
    assert verify.returncode != 0


def test_config_drift_warns_and_continues_even_strict(chaos):
    chaos["live"].write_text('{"quebrado": true')  # JSON inválido

    result = _run(chaos["env"], ["recovery", "--full-scan", "--strict"])

    assert result.returncode == 0  # tem snapshot explícito => warn e segue
    manifest = json.loads(result.stdout)
    assert manifest["integrity"]["config_ok"] is False
    assert manifest["anomalies"]["config_drift"]


def test_db_backup_and_rebuild_from_snapshot(chaos):
    snapshot = chaos["data"] / "config.complete.json"
    snapshot.write_text(json.dumps({
        "personas": {
            "dev-persona": {
                "name": "Dev",
                "sites": {"app.x": {"name": "App X", "url": "https://x"}},
            },
        },
        "sites": {},
    }))

    backup = _run(chaos["env"], ["db", "backup"])
    assert backup.returncode == 0
    backups = list(chaos["backups"].glob("persona_manager.*.db"))
    assert len(backups) == 1

    rebuild = _run(chaos["env"], ["db", "rebuild-from-snapshot", str(snapshot)])
    assert rebuild.returncode == 0, rebuild.stderr
    assert "1 personas" in rebuild.stdout

    verify = _run(chaos["env"], ["db", "verify-integrity"])
    assert verify.returncode == 0

    # sync não reclama dos metadados importados (sites presentes no DB)
    sync_out = _run(chaos["env"], ["sync"]).stdout
    assert "orphan_archive" not in sync_out or "app.x" not in sync_out


def test_resolve_offline_pending_complete(chaos):
    """Fluxo offline completo: pending -> resolve -> estado limpo."""
    import sqlite3

    profiles = chaos["profiles"]

    # 1. .aes válido + dir parcial coexistindo + persona gerenciada no DB
    code = (
        "from pwm.crypto import encrypt_profile;"
        "from pwm.config import PROFILES_DIR;"
        "encrypt_profile(b'data', b'pw', PROFILES_DIR / 'stuck.aes')"
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True,
                       env=chaos["env"], cwd=str(REPO), timeout=60, check=False)
    assert r.returncode == 0, r.stderr

    d = profiles / "stuck"
    d.mkdir()
    (d / "user.js").write_bytes(b"parcial")

    conn = sqlite3.connect(chaos["db"])
    conn.execute(
        "INSERT INTO personas (id, name, enabled) VALUES ('stuck', 'Stuck', 1)"
    )
    conn.execute(
        "INSERT INTO sites (app_id, profile_id, name, url) VALUES ('s1', 'stuck', 'StuckSite', 'https://x.example')"
    )
    conn.commit()
    conn.close()

    # Profile real correspondente existe (senão o scan acusaria real_missing)
    (chaos["real_profiles"] / "stuck").mkdir(parents=True, exist_ok=True)


    # 2. Resolução offline do ciclo interrompido
    r = _run(chaos["env"], [
        "resolve", "--type", "pending_decrypt",
        "--id", "stuck", "--action", "complete",
    ], input="nova-senha\n")
    assert r.returncode == 0, r.stderr

    # 3. Scan: nenhum 'stuck' pode restar sinalizado
    manifest = json.loads(_run(chaos["env"], ["recovery", "--full-scan"]).stdout)

    flagged = {
        entity
        for values in manifest["anomalies"].values()
        for entity in (values if isinstance(values, list) else [])
        if isinstance(entity, str)
    }
    assert "stuck" not in flagged
    assert not d.exists()                     # dir consumido pelo ciclo
    assert (profiles / "stuck.aes").exists()  # .aes atualizado


