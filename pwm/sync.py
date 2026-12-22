import json
import shutil
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from pwm.config import BACKUP_DIR, LIVE_CONFIG_PATH, PROFILES_DIR
from pwm.db import get_connection
from pwm.merge import generate_config


class AnomalyType(str, Enum):
    UNMANAGED_DECRYPTED = "unmanaged_decrypted"
    ORPHAN_ARCHIVE = "orphan_archive"
    MISSING_PROFILE = "missing_profile"
    EXTERNAL_INSTALL = "external_install"
    CONFIG_DRIFT = "config_drift"
    PENDING_DECRYPT = "pending_decrypt"  # dir + .aes coexistindo (ciclo interrompido)
    STALE_SITE = "stale_site"  # site no DB mas não no config.json do firefoxpwa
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
        site_rows = conn.execute(
            "SELECT app_id, name, url FROM sites"
        ).fetchall()
    db_sites = {r["app_id"] for r in site_rows}
    site_info = {
        r["app_id"]: {"name": r["name"], "url": r["url"]} for r in site_rows
    }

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

    _ = db_sites  # external_installs: detecção completa na Fase 3 (adapter)

    # 3b. Detecta sites stale (no DB mas não no config.json do firefoxpwa)
    from pwm import catalog
    from pwm.firefoxpwa import find_config_path, read_sites

    fw_config_path = find_config_path()
    if fw_config_path:
        try:
            fw_site_ids = set(read_sites(fw_config_path).keys())
            # Sites suspensos pelo catalog lock saíram de propósito: não
            # são stale (Fase 9). Só é stale o que sumiu externamente.
            suspended = catalog.suspended_sites()
            candidates = db_sites - fw_site_ids - suspended
            # F12-D5: o que ainda tem launcher não desapareceu — o
            # apply_catalog reconstrói a entrada (F12-D4b) e o site segue
            # vivo. Stale é só o que não tem mais rastro nenhum.
            stale = candidates - catalog.restorable_sites(candidates)
            for site_id in sorted(stale):
                info = site_info.get(site_id)
                report.add_anomaly(
                    AnomalyType.STALE_SITE, site_id,
                    {
                        "name": info["name"] if info else site_id,
                        "url": info["url"] if info else None,
                    },
                )
        except (json.JSONDecodeError, OSError):
            pass  # config.json ilegível: não detecta stale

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

    # 6. Store real do firefoxpwa: dir + .aes coexistem ou profile sumiu
    from pwm import profiles_io
    from pwm.db import managed_profile_ids

    for pid in sorted(managed_profile_ids()):
        has_dir = profiles_io.profile_path(pid).is_dir()
        has_aes = profiles_io.archive_path(pid).exists()
        if has_dir and has_aes:
            report.add_anomaly(
                AnomalyType.REAL_PENDING_DECRYPT, pid,
                {"dir": str(profiles_io.profile_path(pid)),
                 "archive": str(profiles_io.archive_path(pid))},
            )
        elif not has_dir and not has_aes:
            report.add_anomaly(
                AnomalyType.REAL_MISSING_PROFILE, pid,
                {"hint": "real profile missing: restore from a bundle (.aes)"},
            )

    return report


# ------------------------------------------------------------------
# Resoluções (Fase 4): cada uma corrige UMA anomalia. Nunca destrutivas.
# ------------------------------------------------------------------


def resolve_orphan_archive(entity_id: str) -> Path:
    """Move .aes órfão para backups/ (arquivamento manual reversível)."""
    src = PROFILES_DIR / f"{entity_id}.aes"
    if not src.exists():
        raise FileNotFoundError(f"Archive {entity_id}.aes not found")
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
            raise FileNotFoundError(f"Persona {persona_id} not found")
        # Limpa as associações: persona órfã continua contando na tag de
        # persona_count enquanto o JOIN de nomes já não a devolve.
        conn.execute("DELETE FROM persona_sites WHERE persona_id = ?", (persona_id,))


def regenerate_config() -> Path:
    """Resolve config_drift regenerando o derivado a partir do DB.

    Fase 8 (F8-D5): passa a publicar o config VIVO junto do snapshot —
    antes escrevia só data/config.complete.json e o drift persistia.
    """
    from pwm.merge import publish_config

    return publish_config()


def restore_snapshot() -> Path:
    """Resolve config_drift confiando no último snapshot gerado.

    Copia config.complete.json (ou last_valid, em falta do primeiro)
    por cima do config vivo — byte-a-byte, sem tocar no DB.
    """
    from pwm import external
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


def resolve_missing_relink(persona_id: str, found_name: str) -> Path:
    """Usuário renomeou/movou a pasta: aponta de volta ao id esperado."""
    src = PROFILES_DIR / found_name
    dest = PROFILES_DIR / persona_id
    if not src.is_dir():
        raise FileNotFoundError(f"Directory {src} not found")
    if dest.exists():
        raise FileExistsError(f"Destination {dest} already exists")
    src.rename(dest)
    return dest


def resolve_missing_restore_archive(persona_id: str) -> Path:
    """O .aes da persona está em backups/: traz de volta para profiles/."""
    from pwm.config import BACKUP_DIR

    src = BACKUP_DIR / f"{persona_id}.aes"
    if not src.exists():
        raise FileNotFoundError(f"Backup {src} not found")
    dest = PROFILES_DIR / f"{persona_id}.aes"
    shutil.move(str(src), str(dest))
    return dest


def resolve_pending_complete(
    profile_id: str,
    master_password: bytes,
    *,
    ops_timeout: float | None = None,
) -> Path:
    """Conclui ciclo interrompido: re-criptografa o dir sobre o .aes antigo.

    `ops_timeout`: watchdog das rotas interativas (Fase 3 do plano fix-abba).
    """
    from pwm.session import archive_profile  # import tardio: evita ciclo

    result = archive_profile(profile_id, master_password, ops_timeout=ops_timeout)
    if result is None:
        raise FileNotFoundError(f"Profile {profile_id} missing")
    return result


def resolve_pending_discard(profile_id: str) -> Path:
    """Descarta o dir parcial e mantém o .aes já válido."""
    import shutil as _shutil

    d = PROFILES_DIR / profile_id
    if not d.is_dir():
        raise FileNotFoundError(f"Dir {d} not found")
    _shutil.rmtree(d)
    return PROFILES_DIR / f"{profile_id}.aes"


def resolve_stale_forget(site_id: str) -> None:
    """Remove site stale do DB (removido do firefoxpwa externamente)."""
    with get_connection() as conn:
        conn.execute("DELETE FROM persona_sites WHERE app_id = ?", (site_id,))
        cur = conn.execute("DELETE FROM sites WHERE app_id = ?", (site_id,))
        if cur.rowcount == 0:
            raise FileNotFoundError(f"Site {site_id} not found in the DB")


def resolve_real_pending_complete(profile_id: str) -> Path:
    """Conclui um ciclo interrompido: mantém o dir e remove o `.aes`."""
    from pwm import profiles_io

    aes = profiles_io.archive_path(profile_id)
    if not aes.exists():
        raise FileNotFoundError(f"File {aes} not found")
    aes.unlink()
    return profiles_io.profile_path(profile_id)


def resolve_real_pending_discard(profile_id: str) -> Path:
    """Descarta o dir parcial e mantém o `.aes` (fonte confiável).

    Fase 9 (F9-D4): recusa se o profile estiver em uso — nunca faz rmtree de
    um diretório que o Firefox está usando.
    """
    from pwm import external, profiles_io

    external.assert_writable(profiles_io.REAL_PROFILES_DIR)  # ES-3
    d = profiles_io.profile_path(profile_id)
    if not d.is_dir():
        raise FileNotFoundError(f"Directory {d} not found")
    if profiles_io.is_profile_in_use(profile_id):
        raise PermissionError(
            f"Profile {profile_id} in use: close the app before discarding"
        )
    import shutil as _shutil

    _shutil.rmtree(d)
    return profiles_io.archive_path(profile_id)


def resolve_real_missing_forget(profile_id: str) -> int:
    """Profile real ausente (sem dir e sem .aes): remove referências do DB.

    Fase 8: sem resolução, a anomalia `real_missing_profile` prendia a UI na
    RecoveryView (todo `finalize` re-detectar e exigia novo sync). Remove os
    sites que apontavam para o profile e a persona auto-criada (se ficar
    vazia). Retorna quantos sites foram removidos.
    """
    from pwm.merge import publish_config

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
