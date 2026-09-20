import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pwm.config import DB_PATH, LIVE_CONFIG_PATH, PROFILES_DIR
from pwm.db import get_connection
from pwm.logging_config import get_logger

# Constante de módulo: permite redirecionar o destino do manifesto em testes
MANIFEST_PATH = Path("/tmp/pwm-recovery-manifest.json")

log = get_logger("recovery")


def run_full_scan(strict: bool = False) -> dict:
    """Scan completo pós-boot. Retorna manifesto de anomalias.

    strict=True → lança SystemExit(1) se a INTEGRIDADE falhar (DB ilegível).
    Anomalias 'normais' (orphan/unmanaged/missing/pending/drift) apenas
    warnam: a RecoveryView existe para resolvê-las com o usuário.
    """
    manifest: dict[str, Any] = {
        "timestamp": datetime.now(UTC).isoformat(),
        "requires_auth": False,
        "anomalies": {
            "unmanaged_decrypted": [],
            "orphan_archives": [],
            "missing_profiles": [],
            "external_installs": [],
            "pending_decrypt": [],
            "config_drift": [],
            "real_pending_decrypt": [],
            "real_missing_profiles": [],
        },
        "integrity": {"db_ok": False, "config_ok": False},
    }

    # 1. Integridade do DB (fonte de verdade): quick_check real
    db_ok = DB_PATH.exists() and DB_PATH.stat().st_size > 0
    if db_ok:
        try:
            with get_connection() as conn:
                quick = conn.execute("PRAGMA quick_check").fetchone()[0]
            db_ok = quick == "ok"
            if not db_ok:
                log.error("DB quick_check falhou: %s", quick)
        except sqlite3.DatabaseError as e:
            log.error("DB ilegível: %s", e)
            db_ok = False
    manifest["integrity"]["db_ok"] = db_ok

    # 2. Config vivo legível? (drift semântico fica para pwm sync / UI)
    live_ok = True
    if LIVE_CONFIG_PATH.exists():
        try:
            json.loads(LIVE_CONFIG_PATH.read_text())
        except (json.JSONDecodeError, OSError) as e:
            live_ok = False
            manifest["anomalies"]["config_drift"].append(
                {"entity": str(LIVE_CONFIG_PATH), "error": str(e)}
            )
            log.warning("Config vivo ilegível: %s", e)
    manifest["integrity"]["config_ok"] = live_ok

    # 3. Scan de profiles cruzado com o DB (fonte de verdade)
    #    Evolução Fase 5: antes tudo era órfão/unmanaged pois ignorava o DB;
    #    agora o manifesto reflete reconciliação real (macro §4.2)
    if PROFILES_DIR.exists():
        db_profiles: set[str] = set()
        if db_ok:
            try:
                # Namespace do store gerenciado (data/profiles/) é persona id.
                # Bug corrigido na Fase 6: usava sites.profile_id (namespace
                # dos profiles REAIS), o que gerava anomalias falsas em massa.
                from pwm.db import managed_persona_ids

                db_profiles = managed_persona_ids()
            except sqlite3.DatabaseError:
                db_profiles = set()

        archives = {f.stem for f in PROFILES_DIR.glob("*.aes")}
        decrypted = {
            f.name for f in PROFILES_DIR.iterdir()
            if f.is_dir() and not f.name.startswith('.')
        }
        both = archives & decrypted  # ciclo interrompido

        manifest["anomalies"]["orphan_archives"] = sorted(
            (archives - decrypted) - db_profiles
        )
        manifest["anomalies"]["unmanaged_decrypted"] = sorted(
            (decrypted - archives) - db_profiles
        )
        manifest["anomalies"]["missing_profiles"] = sorted(
            db_profiles - archives - decrypted
        )
        manifest["anomalies"]["pending_decrypt"] = sorted(both)

        for cat, items in manifest["anomalies"].items():
            for entity in items:
                if isinstance(entity, str):
                    log.warning("Anomalia detectada: %s → %s", cat, entity)

    # 3c. Store real do firefoxpwa (Fase 7/F5)
    if db_ok:
        from pwm import profiles_io
        from pwm.db import managed_profile_ids

        for pid in sorted(managed_profile_ids()):
            has_dir = profiles_io.profile_path(pid).is_dir()
            has_aes = profiles_io.archive_path(pid).exists()
            if has_dir and has_aes:
                manifest["anomalies"]["real_pending_decrypt"].append(pid)
                log.warning("Anomalia detectada: real_pending_decrypt → %s", pid)
            elif not has_dir and not has_aes:
                manifest["anomalies"]["real_missing_profiles"].append(pid)
                log.warning("Anomalia detectada: real_missing_profile → %s", pid)

    # 4. Se há anomalias críticas, exige auth
    has_critical = any(v for v in manifest["anomalies"].values())
    manifest["requires_auth"] = bool(has_critical)

    # Salva manifesto temporário para adapter/UI
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2))

    if strict and not db_ok:
        log.error("--strict: integridade do DB falhou; abortando start")
        raise SystemExit(1)

    return manifest
