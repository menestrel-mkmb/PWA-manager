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
"""
import json
import os
import shutil
from pathlib import Path

from pwm.logging_config import get_logger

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
        log.warning("catálogo do firefoxpwa ilegível: %s", e)
        return {}


def save_catalog(data: dict, path: Path | None = None) -> Path | None:
    """Escrita atômica (tmp + replace), restrita ao dono (0600)."""
    path = path or catalog_path()
    if not path:
        return None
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
    if not bak.exists():
        shutil.copy2(path, bak)
        log.info("Catálogo do firefoxpwa salvo em %s", bak)
    # Fase 11 (F11-E3): o backup guarda TODOS os sites — inclusive os que a
    # suspensão tirou do catálogo. Restringe ao dono (o config vivo já é 0600).
    os.chmod(bak, 0o600)
    return bak


def _profile_sites(profiles: dict) -> dict[str, list[str]]:
    return {
        pid: [s for s in (prof.get("sites") or [])]
        for pid, prof in profiles.items()
    }


def apply_catalog(inactive_sites) -> dict:
    """Converge o catálogo: inativos fora, ativos de volta, vazios removidos.

    Deriva do catálogo atual (preservando instalações externas novas) e usa o
    backup como fonte para reativar entradas suspensas. Idempotente: só
    escreve quando há mudança.
    """
    path = catalog_path()
    if not path or not path.exists():
        return {"suspended": [], "profiles_removed": [], "changed": False}

    backup_catalog(path)
    current = load_catalog(path)
    if not current:
        # catálogo ausente/ilegível: não sobrescrever às cegas
        return {"suspended": [], "profiles_removed": [], "changed": False}
    inactive = set(inactive_sites)
    bak = backup_path(path)
    full = load_catalog(bak) or current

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

    # Metadados de profiles: união de backup + atual (sem a lista de sites)
    new_profiles: dict[str, dict] = {}
    for source in (full.get("profiles", {}), current.get("profiles", {})):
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
    # tocado — é ele quem guarda os suspensos.
    if not inactive and bak is not None and load_catalog(bak) != desired:
        save_catalog(desired, bak)
        log.info(
            "Catálogo backup regenerado (%d sites) — nada suspenso",
            len(desired.get("sites", {})),
        )

    changed = desired != current
    if changed:
        save_catalog(desired, path)
        log.info(
            "Catálogo atualizado: %d suspensos, %d profiles removidos",
            len(suspended), len(profiles_removed),
        )
    return {
        "suspended": suspended,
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
    shutil.copy2(bak, path)
    log.info("Catálogo do firefoxpwa restaurado de %s", bak)
    return True


def catalog_drift(expected_inactive) -> list[str]:
    """App IDs que deveriam estar suspensos mas reapareceram no catálogo."""
    sites = load_catalog().get("sites", {})
    return sorted(a for a in expected_inactive if a in sites)


def suspended_sites() -> set[str]:
    """App IDs removidos pelo lock: presentes no backup, ausentes no atual.

    Usado para não confundir site suspenso intencionalmente com `stale_site`.
    """
    bak = backup_path()
    if not bak or not bak.exists():
        return set()
    full = load_catalog(bak)
    current = load_catalog()
    return set(full.get("sites", {})) - set(current.get("sites", {}))
