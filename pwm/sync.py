import json
import shutil
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from pwm.config import BACKUP_DIR, LIVE_CONFIG_PATH, PROFILES_DIR
from pwm.db import get_connection
from pwm.logging_config import get_logger
from pwm.merge import generate_config
from pwm.oplock import profile_ops
from pwm.paths import resolve_under, safe_component

log = get_logger("sync")


class AnomalyType(str, Enum):
    UNMANAGED_DECRYPTED = "unmanaged_decrypted"
    ORPHAN_ARCHIVE = "orphan_archive"
    MISSING_PROFILE = "missing_profile"
    CONFIG_DRIFT = "config_drift"
    PENDING_DECRYPT = "pending_decrypt"  # dir + .aes coexistindo (ciclo interrompido)
    DESKTOP_VISIBILITY_DRIFT = "desktop_visibility_drift"  # .desktop recriado
    REAL_PENDING_DECRYPT = "real_pending_decrypt"  # profile real: dir + .aes
    REAL_MISSING_PROFILE = "real_missing_profile"  # profile real ausente
    CATALOG_DRIFT = "catalog_drift"  # site suspenso reapareceu no catálogo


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
        if type_ in (AnomalyType.MISSING_PROFILE, AnomalyType.ORPHAN_ARCHIVE,
                     AnomalyType.REAL_MISSING_PROFILE):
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

    # 1. Coleta o estado do DB numa conexão CURTA (Fase 1 do plano fix-abba:
    #    nenhum bloco de conexão pode conter I/O de FS/externos — o guard
    #    global amplia qualquer bloqueio para todos os usuários).
    with get_connection() as conn:
        db_profiles = {r["id"] for r in conn.execute("SELECT id FROM personas")}

    # 2. Scan filesystem (fora de qualquer conexão)
    if PROFILES_DIR.exists():
        fs_archives = {f.stem for f in PROFILES_DIR.glob("*.aes")}
        fs_decrypted = {
            f.name for f in PROFILES_DIR.iterdir()
            if f.is_dir() and not f.name.startswith('.')
        }
        fs_decrypted_nonempty = {
            name for name in fs_decrypted
            if any((PROFILES_DIR / name).iterdir())
        }
    else:
        fs_archives = set()
        fs_decrypted = set()
        fs_decrypted_nonempty = set()

    # 3. Detecta anomalias FS
    both = fs_archives & fs_decrypted  # dir + .aes juntos: ciclo interrompido

    for archive in fs_archives - db_profiles - both:
        report.add_anomaly(
            AnomalyType.ORPHAN_ARCHIVE, archive,
            {"path": str(PROFILES_DIR / f"{archive}.aes")},
        )

    for decrypted in fs_decrypted_nonempty - db_profiles - both:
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

    for pid in sorted(both):
        report.add_anomaly(
            AnomalyType.PENDING_DECRYPT, pid,
            {
                "dir": str(PROFILES_DIR / pid),
                "archive": str(PROFILES_DIR / f"{pid}.aes"),
            },
        )

    # 4. Valida config vivo contra DB
    if live_cfg.exists():
        try:
            current = json.loads(live_cfg.read_text())
            expected = generate_config()
            if current != expected:
                report.add_anomaly(
                    AnomalyType.CONFIG_DRIFT, live_cfg.name,
                    {"diff_summary": "Content differs from DB"},
                )
        except json.JSONDecodeError:
            report.add_anomaly(
                AnomalyType.CONFIG_DRIFT, live_cfg.name,
                {"error": "Invalid JSON"},
            )

    # 5. Desktop: `.desktop` recriado externamente (firefoxpwa site update)
    from pwm.desktop import detect_visibility_drift

    for app_id in detect_visibility_drift():
        report.add_anomaly(
            AnomalyType.DESKTOP_VISIBILITY_DRIFT, app_id,
            {"hint": "run 'pwm resolve --type desktop_visibility_drift "
                     f"--id {app_id} --action reapply'"},
        )

    # 5b. Catálogo do firefoxpwa: entrada suspensa recriada externamente
    #     (firefoxpwa site update/install). Fase 9/F9-D8.
    from pwm import catalog
    from pwm.effective import compute_effective_state

    inactive = compute_effective_state().inactive_sites
    drifts = catalog.catalog_drift(inactive)
    if drifts:
        # F10-D8: agregado num único item (a resolução é global), evita N cards
        report.add_anomaly(
            AnomalyType.CATALOG_DRIFT, "*",
            {
                "count": len(drifts),
                "sites": drifts[:20],
                "hint": "run 'pwm resolve --type catalog_drift --id * "
                        "--action reapply'",
            },
        )

    # 6. Store real do firefoxpwa: conflito (selado + planos) ou profile sumiu
    from pwm import profiles_io
    from pwm.db import managed_profile_ids

    for pid in sorted(managed_profile_ids()):
        d = profiles_io.profile_path(pid)
        has_dir = d.is_dir()
        has_archive = profiles_io.archive_path(pid).exists()
        has_plain = has_dir and profiles_io.has_sensitive_data(d)
        if has_archive and has_plain:
            report.add_anomaly(
                AnomalyType.REAL_PENDING_DECRYPT, pid,
                {"dir": str(d), "archive": str(profiles_io.archive_path(pid))},
            )
        elif not has_dir and not has_archive:
            report.add_anomaly(
                AnomalyType.REAL_MISSING_PROFILE, pid,
                {"hint": "real profile missing: restore from a bundle (.lock.aes)"},
            )

    return report


# ------------------------------------------------------------------
# Resoluções (Fase 4): cada uma corrige UMA anomalia. Nunca destrutivas.
# ------------------------------------------------------------------


def resolve_orphan_archive(
    entity_id: str,
    vault_key: bytes | None = None,
    *,
    ops_timeout: float | None = None,
) -> Path:
    """Quarentena o .aes órfão (ou legado: move para backups/)."""
    entity_id = safe_component(entity_id, field="entity id")
    src = resolve_under(PROFILES_DIR, f"{entity_id}.aes", field="entity id")
    with profile_ops(timeout=ops_timeout):
        if not src.exists():
            raise FileNotFoundError(f"Archive {entity_id}.aes not found")
        if vault_key is not None:
            from pwm import quarantine

            cap = quarantine.create_capsule(
                vault_key,
                anomaly_type="orphan_archive",
                action="archive",
                entity_id=entity_id,
                entity_name=entity_id,
                origin="manual",
                impact="quarantined",
                path_sources=[{
                    "kind": "file",
                    "root": "profiles",
                    "path": f"{entity_id}.aes",
                    "source": src,
                }],
            )
            src.unlink()
            return Path(cap["path"])
        BACKUP_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
        dest = resolve_under(BACKUP_DIR, f"{entity_id}.aes", field="entity id")
        shutil.move(str(src), str(dest))
        return dest


def resolve_unmanaged_import(profile_id: str) -> str:
    """Importa perfil descriptografado como persona gerenciada.

    Cria persona com o mesmo id (desabilitada) — sync para de flaggear.
    """
    profile_id = safe_component(profile_id, field="persona id")
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO personas (id, name, enabled, sort_order)"
            " VALUES (?, ?, 0,"
            " COALESCE((SELECT MAX(sort_order) + 1 FROM personas), 0))",
            (profile_id, profile_id.replace("-", " ").title()),
        )
    return profile_id


def resolve_missing_forget(
    persona_id: str, vault_key: bytes | None = None, *, origin: str = "manual"
) -> None:
    """Esquece persona cujos arquivos sumiram (remove intenção do DB)."""
    if vault_key is not None:
        from pwm import quarantine

        with get_connection() as conn:
            persona = conn.execute(
                "SELECT * FROM personas WHERE id = ?", (persona_id,)
            ).fetchone()
            links = conn.execute(
                "SELECT * FROM persona_sites WHERE persona_id = ?", (persona_id,)
            ).fetchall()
        if persona is None:
            raise FileNotFoundError(f"Persona {persona_id} not found")
        quarantine.create_capsule(
            vault_key,
            anomaly_type="missing_profile",
            action="forget",
            entity_id=persona_id,
            entity_name=str(persona["name"]),
            origin=origin,
            impact="quarantined",
            metadata={
                "personas": [dict(persona)],
                "persona_sites": [dict(r) for r in links],
            },
        )
    with get_connection() as conn:
        cur = conn.execute("DELETE FROM personas WHERE id = ?", (persona_id,))
        if cur.rowcount == 0:
            raise FileNotFoundError(f"Persona {persona_id} not found")
        # Limpa as associações: persona órfã continua contando na tag de
        # persona_count enquanto o JOIN de nomes já não a devolve.
        conn.execute("DELETE FROM persona_sites WHERE persona_id = ?", (persona_id,))
    from pwm.effective import set_reconcile_pending
    from pwm.merge import publish_config

    set_reconcile_pending(True)
    publish_config()


def regenerate_config(
    vault_key: bytes | None = None, *, origin: str = "manual"
) -> Path:
    """Resolve config_drift regenerando o derivado a partir do DB.

    Fase 8 (F8-D5): passa a publicar o config VIVO junto do snapshot —
    antes escrevia só data/config.complete.json e o drift persistia.
    """
    if vault_key is not None:
        from pwm import quarantine

        quarantine.capture_live_config(
            vault_key,
            anomaly_type="config_drift",
            action="regenerate",
            entity_id=LIVE_CONFIG_PATH.name,
            entity_name=LIVE_CONFIG_PATH.name,
            origin=origin,
        )
    from pwm.merge import publish_config

    return publish_config()


def restore_snapshot(
    vault_key: bytes | None = None, *, origin: str = "manual"
) -> Path:
    """Resolve config_drift confiando no último snapshot gerado.

    Copia config.complete.json (ou last_valid, em falta do primeiro)
    por cima do config vivo — byte-a-byte, sem tocar no DB.
    """
    from pwm import external

    if vault_key is not None:
        from pwm import quarantine

        quarantine.capture_live_config(
            vault_key,
            anomaly_type="config_drift",
            action="restore_snapshot",
            entity_id=LIVE_CONFIG_PATH.name,
            entity_name=LIVE_CONFIG_PATH.name,
            origin=origin,
        )
    from pwm.config import DATA_DIR

    external.assert_writable(LIVE_CONFIG_PATH)  # ES-6
    for candidate in (
        DATA_DIR / "config.complete.json",
        DATA_DIR / "config.last_valid.json",
    ):
        if candidate.exists():
            LIVE_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(candidate, LIVE_CONFIG_PATH)
            return candidate
    raise FileNotFoundError(
        "No snapshot found (config.complete.json / config.last_valid.json)"
    )


def resolve_missing_relink(
    persona_id: str,
    found_name: str,
    *,
    ops_timeout: float | None = None,
) -> Path:
    """Usuário renomeou/movou a pasta: aponta de volta ao id esperado."""
    src = resolve_under(PROFILES_DIR, found_name, field="target")
    dest = resolve_under(PROFILES_DIR, persona_id, field="persona id")
    with profile_ops(timeout=ops_timeout):
        if not src.is_dir():
            raise FileNotFoundError(f"Directory {src} not found")
        if dest.exists():
            raise FileExistsError(f"Destination {dest} already exists")
        src.rename(dest)
        return dest


def resolve_missing_restore_archive(
    persona_id: str,
    *,
    ops_timeout: float | None = None,
) -> Path:
    """O .aes da persona está em backups/: traz de volta para profiles/."""
    from pwm.config import BACKUP_DIR

    persona_id = safe_component(persona_id, field="persona id")
    src = resolve_under(BACKUP_DIR, f"{persona_id}.aes", field="persona id")
    dest = resolve_under(PROFILES_DIR, f"{persona_id}.aes", field="persona id")
    with profile_ops(timeout=ops_timeout):
        if not src.exists():
            raise FileNotFoundError(f"Backup {src} not found")
        shutil.move(str(src), str(dest))
        return dest


def _quarantine_pending_dir(
    profile_id: str,
    vault_key: bytes,
    *,
    origin: str,
    ops_timeout: float | None = None,
) -> Path:
    from pwm import quarantine

    profile_id = safe_component(profile_id, field="profile id")
    d = resolve_under(PROFILES_DIR, profile_id, field="profile id")
    aes = resolve_under(PROFILES_DIR, f"{profile_id}.aes", field="profile id")
    with profile_ops(timeout=ops_timeout):
        if not aes.exists():
            raise FileNotFoundError(f"Archive {aes} not found")
        if not d.is_dir():
            raise FileNotFoundError(f"Dir {d} not found")
        name = profile_id
        try:
            with get_connection() as conn:
                row = conn.execute(
                    "SELECT name FROM personas WHERE id = ?", (profile_id,)
                ).fetchone()
                if row:
                    name = str(row["name"])
        except Exception as e:  # noqa: BLE001
            log.debug("pending dir quarantine: persona lookup failed: %s", e)
        quarantine.create_capsule(
            vault_key,
            anomaly_type="pending_decrypt",
            action="quarantine_dir",
            entity_id=profile_id,
            entity_name=name,
            origin=origin,
            impact="quarantined",
            path_sources=[{
                "kind": "dir",
                "root": "profiles",
                "path": profile_id,
                "source": d,
            }],
        )
        import shutil as _shutil

        _shutil.rmtree(d)
        return aes


def resolve_pending_complete(
    profile_id: str,
    master_password: bytes,
    *,
    ops_timeout: float | None = None,
) -> Path:
    """Ciclo interrompido: mantém o `.aes` (cópia completa) e quarentena o dir."""
    return _quarantine_pending_dir(
        profile_id, master_password, origin="manual", ops_timeout=ops_timeout
    )


def resolve_pending_discard(
    profile_id: str,
    vault_key: bytes | None = None,
    *,
    ops_timeout: float | None = None,
) -> Path:
    """Descarta a pasta parcial e mantém o .aes já válido."""
    if vault_key is not None:
        return _quarantine_pending_dir(
            profile_id, vault_key, origin="manual", ops_timeout=ops_timeout
        )
    import shutil as _shutil

    profile_id = safe_component(profile_id, field="profile id")
    d = resolve_under(PROFILES_DIR, profile_id, field="profile id")
    with profile_ops(timeout=ops_timeout):
        if not d.is_dir():
            raise FileNotFoundError(f"Dir {d} not found")
        _shutil.rmtree(d)
        return resolve_under(
            PROFILES_DIR, f"{profile_id}.aes", field="profile id"
        )


def resolve_real_pending_complete(
    profile_id: str,
    vault_key: bytes | None = None,
    *,
    ops_timeout: float | None = None,
) -> Path:
    """Conflito selado × dados planos: mantém o pacote e quarentena o plano."""
    from pwm.session import quarantine_plain_sensitive

    return quarantine_plain_sensitive(
        profile_id, vault_key, origin="manual", ops_timeout=ops_timeout
    )


def resolve_real_pending_discard(
    profile_id: str,
    vault_key: bytes | None = None,
    *,
    ops_timeout: float | None = None,
) -> Path:
    """Descarta os dados sensíveis planos (vão para quarentena), mantém o pacote."""
    from pwm.session import quarantine_plain_sensitive

    return quarantine_plain_sensitive(
        profile_id, vault_key, origin="manual", ops_timeout=ops_timeout
    )


def resolve_real_missing_forget(
    profile_id: str,
    vault_key: bytes | None = None,
    *,
    origin: str = "manual",
    ops_timeout: float | None = None,
) -> int:
    """Profile real ausente (sem dir e sem .aes): remove do DB e do catálogo.

    Remove os sites do catálogo do firefoxpwa (atual + `.pwm.bak`) antes de
    apagar as referências no DB; senão o warm-up seguinte reimporta tudo do
    catálogo e o card volta em loop. Remove também a persona auto-criada se
    ficar vazia. Retorna quantos sites foram removidos do DB.
    """
    from pwm import catalog
    from pwm.merge import publish_config

    profile_id = safe_component(profile_id, field="profile id")
    with profile_ops(timeout=ops_timeout):
        catalog.validate_catalog_writable()

        if vault_key is not None:
            from pwm import quarantine

            with get_connection() as conn:
                sites_rows = [
                    dict(r) for r in conn.execute(
                        "SELECT * FROM sites WHERE profile_id = ?", (profile_id,)
                    ).fetchall()
                ]
                app_ids = [r["app_id"] for r in sites_rows]
                links_rows: list[dict] = []
                personas_rows: list[dict] = []
                if app_ids:
                    placeholders = ",".join("?" * len(app_ids))
                    links_rows = [
                        dict(r) for r in conn.execute(
                            f"SELECT * FROM persona_sites WHERE app_id IN ({placeholders})",
                            app_ids,
                        ).fetchall()
                    ]
                persona_row = conn.execute(
                    "SELECT * FROM personas WHERE id = ?", (profile_id,)
                ).fetchone()
                if persona_row:
                    personas_rows.append(dict(persona_row))
            metadata: dict[str, list[dict]] = {
                "sites": sites_rows, "persona_sites": links_rows,
            }
            if personas_rows:
                metadata["personas"] = personas_rows
            if any(metadata.values()):
                name = ", ".join(str(r["name"]) for r in sites_rows) or profile_id
                quarantine.create_capsule(
                    vault_key,
                    anomaly_type="real_missing_profile",
                    action="forget",
                    entity_id=profile_id,
                    entity_name=name,
                    origin=origin,
                    impact="quarantined",
                    metadata=metadata,
                )

        catalog.forget_profile_sites(profile_id)

        with get_connection() as conn:
            app_ids = [
                r["app_id"]
                for r in conn.execute(
                    "SELECT app_id FROM sites WHERE profile_id = ?", (profile_id,)
                ).fetchall()
            ]
            for app_id in app_ids:
                conn.execute(
                    "DELETE FROM persona_sites WHERE app_id = ?", (app_id,)
                )
                conn.execute("DELETE FROM sites WHERE app_id = ?", (app_id,))
            has_sites_left = conn.execute(
                "SELECT 1 FROM persona_sites WHERE persona_id = ? LIMIT 1",
                (profile_id,),
            ).fetchone()
            if not has_sites_left:
                conn.execute("DELETE FROM personas WHERE id = ?", (profile_id,))
        publish_config()
        return len(app_ids)

def resolve_catalog_reapply() -> dict:
    """Reaplica o catalog lock (suspende de novo entradas recriadas)."""
    from pwm import catalog
    from pwm.effective import compute_effective_state

    inactive = compute_effective_state().inactive_sites
    return catalog.apply_catalog(inactive)


def rebuild_db_from_snapshot(snapshot_path: Path) -> int:
    """(Re)importa metadados de um config JSON para o DB.

    INSERT OR IGNORE: seguro sobre DB vazio ou já populado.
    Usado tanto pelo `pwm db rebuild-from-snapshot` (DB destruído)
    quanto pela resolução 'missing_profile -> import' na UI.
    """
    data = json.loads(Path(snapshot_path).read_text())
    imported = 0

    with get_connection() as conn:
        for pid, persona in data.get("personas", {}).items():
            conn.execute(
                "INSERT OR IGNORE INTO personas (id, name, enabled, sort_order)"
                " VALUES (?, ?, 0,"
                " COALESCE((SELECT MAX(sort_order) + 1 FROM personas), 0))",
                (pid, persona.get("name", pid)),
            )
            from pwm import config as _config

            (_config.PROFILES_DIR / pid).mkdir(parents=True, exist_ok=True)
            imported += 1

            for aid, site in persona.get("sites", {}).items():
                conn.execute(
                    "INSERT OR IGNORE INTO sites"
                    " (app_id, profile_id, name, url, icon_url, source)"
                    " VALUES (?, ?, ?, ?, ?, 'imported')",
                    (aid, f"profile-{pid}",
                     site.get("name", aid), site.get("url"),
                     site.get("icon")),
                )
                conn.execute(
                    "INSERT OR IGNORE INTO persona_sites (persona_id, app_id)"
                    " VALUES (?, ?)",
                    (pid, aid),
                )
    return imported
