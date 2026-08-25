import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pwm.config import DB_PATH, PROFILES_DIR
from pwm.db import get_connection  # noqa: F401 (disponível para fases seguintes)

# Constante de módulo: permite redirecionar o destino do manifesto em testes
MANIFEST_PATH = Path("/tmp/pwm-recovery-manifest.json")


def run_full_scan() -> dict[str, Any]:
    """Scan completo pós-boot. Retorna manifesto de anomalias."""
    manifest: dict[str, Any] = {
        "timestamp": datetime.now(UTC).isoformat(),
        "requires_auth": False,
        "anomalies": {
            "unmanaged_decrypted": [],
            "orphan_archives": [],
            "missing_profiles": [],
            "external_installs": [],
            "pending_decrypt": []
        },
        "integrity": {"db_ok": False, "config_ok": False}
    }

    # 1. Verifica integridade básica
    manifest["integrity"]["db_ok"] = DB_PATH.exists() and DB_PATH.stat().st_size > 0

    # 2. Scan de profiles (mesmo vazio na fase 1)
    if PROFILES_DIR.exists():
        archives = {f.stem for f in PROFILES_DIR.glob("*.aes")}
        decrypted = {f.name for f in PROFILES_DIR.iterdir() if f.is_dir()}

        # Na fase 1, tudo é considerado unmanaged/orphan pois DB está vazio
        manifest["anomalies"]["orphan_archives"] = list(archives)
        manifest["anomalies"]["unmanaged_decrypted"] = list(decrypted)

    # 3. Se há anomalias críticas, exige auth
    has_critical = any(manifest["anomalies"].values())
    manifest["requires_auth"] = has_critical

    # Salva manifesto temporário para adapter/UI
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2))

    return manifest
