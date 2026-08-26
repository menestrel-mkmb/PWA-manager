import json
import shutil
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from pwm.config import BACKUP_DIR, LIVE_CONFIG_PATH, PROFILES_DIR
from pwm.db import get_connection
from pwm.merge import generate_config, write_config


class AnomalyType(str, Enum):
    UNMANAGED_DECRYPTED = "unmanaged_decrypted"
    ORPHAN_ARCHIVE = "orphan_archive"
    MISSING_PROFILE = "missing_profile"
    EXTERNAL_INSTALL = "external_install"
    CONFIG_DRIFT = "config_drift"


@dataclass
class SyncReport:
    anomalies: list[dict[str, Any]] = field(default_factory=list)
    db_consistent: bool = True
    fs_consistent: bool = True
    config_valid: bool = True

    def add_anomaly(self, type_: AnomalyType, entity_id: str, details: dict[str, Any]):
        self.anomalies.append({
            "type": type_.value,
            "entity_id": entity_id,
            "details": details,
        })
        if type_ in (AnomalyType.MISSING_PROFILE, AnomalyType.ORPHAN_ARCHIVE):
            self.fs_consistent = False
        if type_ == AnomalyType.CONFIG_DRIFT:
            self.config_valid = False

    @property
    def requires_resolution(self) -> bool:
        return len(self.anomalies) > 0


def run_sync(live_config_path: Path | None = None) -> SyncReport:
    """Reconciliação completa. NUNCA modifica estado, apenas reporta."""
    report = SyncReport()
    live_cfg = live_config_path or LIVE_CONFIG_PATH

    with get_connection() as conn:
        # 1. Coleta estado do DB
        db_profiles = {r["id"] for r in conn.execute("SELECT id FROM personas")}
        db_sites = {r["app_id"] for r in conn.execute("SELECT app_id FROM sites")}

        # 2. Scan filesystem
        if PROFILES_DIR.exists():
            fs_archives = {f.stem for f in PROFILES_DIR.glob("*.aes")}
            fs_decrypted = {
                f.name for f in PROFILES_DIR.iterdir()
                if f.is_dir() and not f.name.startswith('.')
            }
        else:
            fs_archives = set()
            fs_decrypted = set()

        # 3. Detecta anomalias FS
        for archive in fs_archives - db_profiles:
            report.add_anomaly(
                AnomalyType.ORPHAN_ARCHIVE, archive,
                {"path": str(PROFILES_DIR / f"{archive}.aes")},
            )

        for decrypted in fs_decrypted - db_profiles:
            report.add_anomaly(
                AnomalyType.UNMANAGED_DECRYPTED, decrypted,
                {"path": str(PROFILES_DIR / decrypted)},
            )

        for profile in db_profiles - (fs_archives | fs_decrypted):
            report.add_anomaly(
                AnomalyType.MISSING_PROFILE, profile,
                {"expected_paths": [
                    str(PROFILES_DIR / f"{profile}.aes"),
                    str(PROFILES_DIR / profile),
                ]},
            )

        _ = db_sites  # external_installs: detecção completa na Fase 3 (adapter)

    # 4. Valida config vivo contra DB
    if live_cfg.exists():
        try:
            current = json.loads(live_cfg.read_text())
            expected = generate_config()
            if current != expected:
                report.add_anomaly(
                    AnomalyType.CONFIG_DRIFT, live_cfg.name,
                    {"diff_summary": "Conteúdo diverge do DB"},
                )
        except json.JSONDecodeError:
            report.add_anomaly(
                AnomalyType.CONFIG_DRIFT, live_cfg.name,
                {"error": "JSON inválido"},
            )

    return report


# ------------------------------------------------------------------
# Resoluções (Fase 4): cada uma corrige UMA anomalia. Nunca destrutivas.
# ------------------------------------------------------------------


def resolve_orphan_archive(entity_id: str) -> Path:
    """Move .aes órfão para backups/ (arquivamento manual reversível)."""
    src = PROFILES_DIR / f"{entity_id}.aes"
    if not src.exists():
        raise FileNotFoundError(f"Archive {entity_id}.aes não encontrado")
    BACKUP_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    dest = BACKUP_DIR / f"{entity_id}.aes"
    shutil.move(str(src), str(dest))
    return dest


def resolve_unmanaged_import(profile_id: str) -> str:
    """Importa perfil descriptografado como persona gerenciada.

    Cria persona com o mesmo id (desabilitada) — sync para de flaggear.
    """
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO personas (id, name, enabled, sort_order)"
            " VALUES (?, ?, 0,"
            " COALESCE((SELECT MAX(sort_order) + 1 FROM personas), 0))",
            (profile_id, profile_id.replace("-", " ").title()),
        )
    return profile_id


def resolve_missing_forget(persona_id: str) -> None:
    """Esquece persona cujos arquivos sumiram (remove intenção do DB)."""
    with get_connection() as conn:
        cur = conn.execute("DELETE FROM personas WHERE id = ?", (persona_id,))
        if cur.rowcount == 0:
            raise FileNotFoundError(f"Persona {persona_id} não encontrada")


def regenerate_config() -> Path:
    """Resolve config_drift regenerando o derivado a partir do DB."""
    from pwm.config import DATA_DIR

    out = DATA_DIR / "config.complete.json"
    write_config(out, DATA_DIR / "config.last_valid.json")
    return out
