"""Catalog lock reversível no `config.json` do firefoxpwa (Fase 9, F9-D1/D2).

O firefoxpwa mantém o próprio catálogo em
`~/.local/share/firefoxpwa/config.json` (chaves `sites` e `profiles`), que é a
fonte da lista dentro do Firefox PWA e do `firefoxpwa profile list`. O manager
nunca o escrevia; aqui passa a suspendê-lo de forma **reversível**:

  1. backup integral único (`config.json.pwm.bak`) antes da primeira escrita;
  2. derivação do catálogo desejado (inativos fora, ativos de volta);
  3. escrita atômica (tmp + replace, modo 0600);
  4. `restore_catalog()` devolve o backup byte-a-byte.

Nunca toca o profile `Default` (`000...0`).

Fase 12 (F12-D4): a suspensão é **sempre reversível** — a entrada que sai do
catálogo entra no backup antes da remoção — e entradas de sites **ativos** que
sumiram do catálogo sem terem sido desinstaladas (o launcher `.desktop`
continua lá) são reconstruídas a partir do DB.
"""
import base64
import json
import os
import secrets
import shutil
import urllib.parse
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pwm import config, external
from pwm.errors import PwmError
from pwm.logging_config import get_logger
from pwm.oplock import profile_ops

log = get_logger("catalog")

DEFAULT_PROFILE_ID = "00000000000000000000000000"
BACKUP_SUFFIX = ".pwm.bak"
TMP_SUFFIX = ".pwm.tmp"


def catalog_path() -> Path | None:
    """Caminho do config.json do firefoxpwa (delegado, read-only)."""
    from pwm.firefoxpwa import find_config_path

    return find_config_path()


def backup_path(path: Path | None = None) -> Path | None:
    path = path or catalog_path()
    return path.with_name(path.name + BACKUP_SUFFIX) if path else None


def load_catalog(path: Path | None = None) -> dict:
    """Lê o catálogo. Retorna {} se ausente/ilegível."""
    path = path or catalog_path()
    if not path or not path.exists():
        return {}
    try:
        return json.loads(path.read_text())
    except (json.JSONDecodeError, OSError) as e:
        log.warning("Unreadable firefoxpwa catalog: %s", e)
        return {}


def save_catalog(data: dict, path: Path | None = None) -> Path | None:
    """Escrita atômica (tmp + replace), restrita ao dono (0600)."""
    path = path or catalog_path()
    if not path:
        return None
    external.assert_writable(path)  # ES-4: config.json do firefoxpwa
    tmp = path.with_name(path.name + TMP_SUFFIX)
    content = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    tmp.write_text(content)
    os.chmod(tmp, 0o600)
    tmp.replace(path)
    return path


def backup_catalog(path: Path | None = None) -> Path | None:
    """Cria o backup integral uma única vez (não sobrescreve backup existente)."""
    path = path or catalog_path()
    if not path or not path.exists():
        return None
    bak = path.with_name(path.name + BACKUP_SUFFIX)
    external.assert_writable(bak)  # ES-4: mesmo diretório do catálogo
    if not bak.exists():
        shutil.copy2(path, bak)
        log.info("firefoxpwa catalog saved to %s", bak)
    # Fase 11 (F11-E3): o backup guarda TODOS os sites — inclusive os que a
    # suspensão tirou do catálogo. Restringe ao dono (o config vivo já é 0600).
    os.chmod(bak, 0o600)
    return bak


class CatalogUnreadableError(PwmError):
    """Catálogo ausente/ilegível ou não gravável — nada foi alterado."""

    code = "recovery.catalog_unreadable"
    default_message = "Firefox PWA catalog is unreadable or not writable; nothing was changed."


def _read_catalog_strict(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise CatalogUnreadableError(params={"path": str(path)}) from e
    if not isinstance(data, dict):
        raise CatalogUnreadableError(params={"path": str(path)})
    return data


def validate_catalog_writable() -> None:
    """Valida leitura/escrita do catálogo atual e do `.pwm.bak` sem mutar."""
    path = catalog_path()
    if not path or not path.exists():
        return
    _read_catalog_strict(path)
    bak = backup_path(path)
    if bak and bak.exists():
        _read_catalog_strict(bak)
        external.assert_writable(bak)
    external.assert_writable(path)


def _write_catalog_snapshot(
    profile_id: str, path: Path, bak: Path | None
) -> Path:
    root = config.BACKUP_DIR / "catalog-forget"
    try:
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        safe = "".join(c if c.isalnum() or c in "._-" else "-" for c in profile_id)[:48]
        dest = root / f"{safe or 'profile'}-{ts}-{secrets.token_hex(2)}"
        n = 0
        while dest.exists():
            n += 1
            dest = root / f"{safe or 'profile'}-{ts}-{secrets.token_hex(2)}-{n}"
        dest.mkdir(parents=True, mode=0o700)
        shutil.copy2(path, dest / path.name)
        os.chmod(dest / path.name, 0o600)
        if bak is not None and bak.exists():
            shutil.copy2(bak, dest / bak.name)
            os.chmod(dest / bak.name, 0o600)
    except OSError as e:
        raise CatalogUnreadableError(params={"path": str(root)}) from e
    return dest


def _strip_profile_from_catalog(
    data: dict[str, Any], profile_id: str
) -> tuple[dict[str, Any], list[str], bool]:
    sites = data.get("sites")
    if sites is None:
        sites = {}
    if not isinstance(sites, dict):
        raise CatalogUnreadableError()
    profiles = data.get("profiles")
    if profiles is None:
        profiles = {}
    if not isinstance(profiles, dict):
        raise CatalogUnreadableError()

    prof = profiles.get(profile_id)
    listed: list[str] = []
    if isinstance(prof, dict) and isinstance(prof.get("sites"), list):
        listed = [s for s in prof["sites"] if isinstance(s, str)]

    removed: set[str] = {
        str(app_id)
        for app_id, entry in sites.items()
        if isinstance(entry, dict) and str(entry.get("profile") or "") == profile_id
    }
    removed.update(app_id for app_id in listed if app_id in sites)

    new_sites = {
        app_id: entry for app_id, entry in sites.items() if app_id not in removed
    }
    still_referenced = any(
        isinstance(entry, dict) and str(entry.get("profile") or "") == profile_id
        for entry in new_sites.values()
    )

    new_profiles: dict[str, Any] = {}
    removed_profile = False
    for pid, profile in profiles.items():
        if not isinstance(profile, dict):
            new_profiles[pid] = profile
            continue
        updated = dict(profile)
        if isinstance(updated.get("sites"), list):
            updated["sites"] = [s for s in updated["sites"] if s not in removed]
        if (
            pid == profile_id
            and pid != DEFAULT_PROFILE_ID
            and not still_referenced
        ):
            removed_profile = True
            continue
        new_profiles[pid] = updated

    desired = dict(data)
    desired["sites"] = new_sites
    desired["profiles"] = new_profiles
    return desired, sorted(removed), removed_profile


def forget_profile_sites(profile_id: str) -> dict[str, Any]:
    """Remove um profile ausente do catálogo atual e do `.pwm.bak`.

    Nunca toca no profile Default; preserva o resto do catálogo. Grava um
    snapshot datado em `BACKUP_DIR` antes de qualquer escrita.
    """
    with profile_ops():
        path = catalog_path()
        if not path or not path.exists():
            return {"removed_sites": [], "removed_profile": False, "snapshot": None}
        current = _read_catalog_strict(path)
        bak = backup_path(path)
        bak_data = (
            _read_catalog_strict(bak) if bak and bak.exists() else None
        )
        external.assert_writable(path)
        if bak_data is not None and bak is not None:
            external.assert_writable(bak)

        current_desired, current_removed, current_profile_removed = (
            _strip_profile_from_catalog(current, profile_id)
        )
        bak_desired = None
        bak_removed: list[str] = []
        bak_profile_removed = False
        if bak_data is not None:
            bak_desired, bak_removed, bak_profile_removed = (
                _strip_profile_from_catalog(bak_data, profile_id)
            )

        snapshot = _write_catalog_snapshot(
            profile_id, path, bak if bak_data is not None else None
        )
        try:
            # backup primeiro: se o atual falhar, o backup limpo não
            # ressuscita entradas no próximo apply_catalog.
            if bak is not None and bak_desired is not None:
                save_catalog(bak_desired, bak)
            save_catalog(current_desired, path)
        except PermissionError:
            raise
        except OSError as e:
            raise CatalogUnreadableError(params={"path": str(path)}) from e

        removed = sorted(set(current_removed) | set(bak_removed))
        removed_profile = current_profile_removed or bak_profile_removed
        log.info(
            "Catalog forget profile %s: %d site(s), profile_removed=%s, snapshot=%s",
            profile_id, len(removed), removed_profile, snapshot,
        )
        return {
            "removed_sites": removed,
            "removed_profile": removed_profile,
            "snapshot": str(snapshot),
        }


def _profile_sites(profiles: dict) -> dict[str, list[str]]:
    return {
        pid: [s for s in (prof.get("sites") or [])]
        for pid, prof in profiles.items()
    }


def restorable_sites(candidate_ids) -> set[str]:
    """Sites ausentes do catálogo que ainda têm launcher no sistema.

    Sinal de que a entrada saiu por suspensão do manager (que mexe só no
    `config.json`, preservando `.desktop`/`.deskcrypt` e o profile) e não por
    um `firefoxpwa site uninstall` (que apaga o launcher). São os que
    `apply_catalog` reconstrói — logo, não são remoção externa (o runtime
    sync cuida de remoções sem rastro).
    """
    from pwm.desktop import find_desktop

    return {a for a in candidate_ids if find_desktop(a) is not None}


def rebuild_entry(app_id: str) -> tuple[dict, dict] | None:
    """(entrada do site, entrada do profile) reconstruídas a partir do DB.

    Usado quando uma entrada ativa sumiu do catálogo (perda anterior ao
    F12-D4, backup apagado) e o site ainda tem launcher. O `manifest_url`
    é um data URL com o manifest mínimo — mesmo formato que o firefoxpwa
    grava ao instalar (`The document URL is required when the manifest URL
    is a data URL`, por isso `document_url` vem junto).
    """
    from pwm.db import get_connection

    with get_connection() as conn:
        row = conn.execute(
            "SELECT app_id, profile_id, name, url, icon_url FROM sites"
            " WHERE app_id = ?",
            (app_id,),
        ).fetchone()
    if not row:
        return None

    url = (row["url"] or "").strip()
    if not url.startswith(("http://", "https://")):
        return None

    name = row["name"] or url
    icon = row["icon_url"] or None
    profile_id = row["profile_id"] or app_id
    parts = urllib.parse.urlsplit(url)
    origin = f"{parts.scheme}://{parts.netloc}"

    manifest = {
        "start_url": url,
        "scope": origin + "/",
        "name": name,
        "description": "",
        "categories": [],
        "keywords": [],
        "dir": "auto",
        "display": "standalone",
        "orientation": "any",
        "prefer_related_applications": False,
        "related_applications": [],
        "protocol_handlers": [],
        "shortcuts": [],
        "icons": [{"src": icon, "sizes": "any", "purpose": "any"}] if icon else [],
        "screenshots": [],
    }
    raw = json.dumps(manifest, ensure_ascii=False, separators=(",", ":")).encode()
    manifest_url = (
        "data:application/manifest+json;base64," + base64.b64encode(raw).decode()
    )

    site: dict = {
        "ulid": app_id,
        "profile": profile_id,
        "config": {
            "name": name,
            "description": None,
            "start_url": None,
            "icon_url": icon,
            "document_url": url,
            "manifest_url": manifest_url,
            "categories": None,
            "keywords": None,
            "enabled_url_handlers": [],
            "enabled_protocol_handlers": [],
            "custom_protocol_handlers": [],
            "launch_on_login": False,
            "launch_on_browser": False,
        },
        "manifest": manifest,
    }
    profile: dict = {"ulid": profile_id, "name": name, "description": None, "sites": []}
    return site, profile


def _extend_backup(
    path: Path, current: dict, inactive: set[str], bak: Path | None
) -> dict:
    """Garante que toda entrada que vai ser removida exista no backup.

    Sem isso, um site instalado DEPOIS do snapshot único do backup (F11-D6)
    que fosse suspenso sairia do catálogo sem deixar rastro: a reativação
    não o encontrava e `suspended_sites()` não o conhecia → remoção externa
    falso (Fase 12, incidente 2026-09-24).
    """
    full = load_catalog(bak) if bak and bak.exists() else {}
    if not full:
        full = current

    sites = dict(full.get("sites", {}))
    profiles = dict(full.get("profiles", {}))
    added = 0
    for app_id in sorted(inactive):
        entry = current.get("sites", {}).get(app_id)
        if entry is None or app_id in sites:
            continue
        sites[app_id] = entry
        pid = entry.get("profile")
        if pid and pid not in profiles:
            src = current.get("profiles", {}).get(pid, {})
            meta = {k: v for k, v in src.items() if k != "sites"}
            meta.setdefault("ulid", pid)
            meta["sites"] = []
            profiles[pid] = meta
        added += 1

    if added and bak is not None:
        merged = dict(full)
        merged["sites"] = sites
        merged["profiles"] = profiles
        save_catalog(merged, bak)
        log.info("Catalog backup extended: +%d entries to suspend", added)
        return merged
    return full


def apply_catalog(inactive_sites) -> dict:
    """Converge o catálogo: inativos fora, ativos de volta, vazios removidos.

    Deriva do catálogo atual (preservando instalações externas novas) e usa o
    backup como fonte para reativar entradas suspensas. Idempotente: só
    escreve quando há mudança.
    """
    path = catalog_path()
    if not path or not path.exists():
        return {"suspended": [], "profiles_removed": [], "restored": [],
                "changed": False}

    backup_catalog(path)
    current = load_catalog(path)
    if not current:
        # catálogo ausente/ilegível: não sobrescrever às cegas
        return {"suspended": [], "profiles_removed": [], "restored": [],
                "changed": False}
    inactive = set(inactive_sites)
    bak = backup_path(path)
    # F12-D4a: tudo que vai sair entra no backup ANTES da remoção
    full = _extend_backup(path, current, inactive, bak)

    sites = dict(current.get("sites", {}))
    full_sites = full.get("sites", {})

    suspended: list[str] = []
    for app_id in sorted(inactive):
        if app_id in sites:
            del sites[app_id]
            suspended.append(app_id)

    # Reativa entradas de sites ativos que estejam suspensas (presentes no backup)
    for app_id, entry in full_sites.items():
        if app_id in inactive:
            continue
        if app_id not in sites:
            sites[app_id] = entry

    # F12-D4b: sites ativos que sumiram do catálogo sem desinstalação
    # (perda anterior ao backup ampliado) são reconstruídos do DB.
    restored: list[str] = []
    restored_profiles: dict[str, dict] = {}
    try:
        from pwm.db import get_connection

        with get_connection() as conn:
            db_site_ids = {
                r["app_id"]
                for r in conn.execute("SELECT app_id FROM sites").fetchall()
            }
        candidates = db_site_ids - inactive - set(sites)
        for app_id in sorted(restorable_sites(candidates)):
            rebuilt = rebuild_entry(app_id)
            if not rebuilt:
                continue
            site_entry, profile_entry = rebuilt
            sites[app_id] = site_entry
            restored_profiles.setdefault(profile_entry["ulid"], profile_entry)
            restored.append(app_id)
    except Exception as e:  # noqa: BLE001 — restauração é best-effort
        log.warning("Entry restoration failed: %s", e)

    # Metadados de profiles: união de backup + atual (sem a lista de sites)
    new_profiles: dict[str, dict] = {}
    for source in (restored_profiles, full.get("profiles", {}),
                   current.get("profiles", {})):
        for pid, prof in source.items():
            if pid not in new_profiles:
                meta = {k: v for k, v in prof.items() if k != "sites"}
                meta["sites"] = []
                new_profiles[pid] = meta

    for app_id, entry in sites.items():
        pid = entry.get("profile")
        if pid in new_profiles:
            new_profiles[pid]["sites"].append(app_id)

    # Remove profiles esvaziados PELA suspensão (nunca o Default)
    profiles_removed: list[str] = []
    full_profile_sites = _profile_sites(full.get("profiles", {}))
    current_profile_sites = _profile_sites(current.get("profiles", {}))
    for pid in list(new_profiles):
        if pid == DEFAULT_PROFILE_ID:
            continue
        if new_profiles[pid]["sites"]:
            continue
        had = set(full_profile_sites.get(pid, [])) | set(current_profile_sites.get(pid, []))
        if had and had <= inactive:
            del new_profiles[pid]
            profiles_removed.append(pid)

    desired = dict(current)
    desired["sites"] = sites
    desired["profiles"] = new_profiles

    # F11-D6: o backup é criado UMA vez (byte-a-byte da 1ª escrita), então sites
    # instalados depois dele nunca entram nele — e o backup é a ÚNICA fonte de
    # reativação de um site suspenso. Com nada suspenso, `desired` é o catálogo
    # completo (reativado) e vira o novo snapshot: instalações novas entram no
    # backup ANTES de qualquer suspensão. Com algo suspenso o backup não é
    # tocado no todo (F11-D6), mas o `_extend_backup` acima garante que cada
    # entrada a remover esteja nele (F12-D4a).
    if not inactive and bak is not None and load_catalog(bak) != desired:
        save_catalog(desired, bak)
        log.info(
            "Catalog backup regenerated (%d sites) - nothing suspended",
            len(desired.get("sites", {})),
        )

    changed = desired != current
    if changed:
        save_catalog(desired, path)
        log.info(
            "Catalog updated: %d suspended, %d restored,"
            " %d profiles removed",
            len(suspended), len(restored), len(profiles_removed),
        )
    return {
        "suspended": suspended,
        "restored": restored,
        "profiles_removed": profiles_removed,
        "changed": changed,
    }


def restore_catalog(path: Path | None = None) -> bool:
    """Restaura o catálogo do backup integral (idempotente)."""
    path = path or catalog_path()
    if not path:
        return False
    bak = path.with_name(path.name + BACKUP_SUFFIX)
    if not bak.exists():
        return False
    external.assert_writable(path)  # ES-4: devolve o backup por cima do atual
    shutil.copy2(bak, path)
    log.info("firefoxpwa catalog restored from %s", bak)
    return True


def catalog_drift(expected_inactive) -> list[str]:
    """App IDs que deveriam estar suspensos mas reapareceram no catálogo."""
    sites = load_catalog().get("sites", {})
    return sorted(a for a in expected_inactive if a in sites)


def suspended_sites() -> set[str]:
    """App IDs removidos pelo lock: presentes no backup, ausentes no atual.

    Usado para distinguir suspensão intencional de remoção externa.
    """
    bak = backup_path()
    if not bak or not bak.exists():
        return set()
    full = load_catalog(bak)
    current = load_catalog()
    return set(full.get("sites", {})) - set(current.get("sites", {}))
