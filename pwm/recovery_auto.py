"""Auto-resolução das anomalias com resolução única e segura.

Roda no warm-up pós-unlock, antes de `GET /recovery/manifest`. Cada ação que
remove/substitui dados cria uma Cópia de Quarentena antes de mutar o estado.
Falhas ficam registradas para o card manual mostrar o motivo.
"""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from pwm import config, quarantine, recovery_state
from pwm.db import get_connection
from pwm.logging_config import get_logger
from pwm.sync import (
    AnomalyType,
    SyncReport,
    regenerate_config,
    resolve_catalog_reapply,
    run_sync,
)

log = get_logger("recovery_auto")

AUTO_TYPES = {
    AnomalyType.CONFIG_DRIFT.value,
    AnomalyType.DESKTOP_VISIBILITY_DRIFT.value,
    AnomalyType.CATALOG_DRIFT.value,
    AnomalyType.REAL_PENDING_DECRYPT.value,
    AnomalyType.PENDING_DECRYPT.value,
    AnomalyType.ORPHAN_ARCHIVE.value,
}

MANAGED_TYPES = {
    AnomalyType.UNMANAGED_DECRYPTED.value,
    AnomalyType.ORPHAN_ARCHIVE.value,
    AnomalyType.MISSING_PROFILE.value,
    AnomalyType.PENDING_DECRYPT.value,
}
PROFILE_TYPES = {
    AnomalyType.REAL_PENDING_DECRYPT.value,
    AnomalyType.REAL_MISSING_PROFILE.value,
}
SITE_TYPES = {AnomalyType.DESKTOP_VISIBILITY_DRIFT.value}


def _subject_maps() -> tuple[dict[str, str], dict[str, dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    with get_connection() as conn:
        personas = {
            r["id"]: r["name"]
            for r in conn.execute("SELECT id, name FROM personas").fetchall()
        }
        sites = {
            r["app_id"]: {
                "id": r["app_id"],
                "name": r["name"],
                "url": r["url"] or "",
                "profile_id": r["profile_id"] or "",
            }
            for r in conn.execute(
                "SELECT app_id, name, url, profile_id FROM sites"
            ).fetchall()
        }
    by_profile: dict[str, list[dict[str, Any]]] = {}
    for site in sites.values():
        pid = site.get("profile_id")
        if pid:
            by_profile.setdefault(str(pid), []).append(
                {"id": site["id"], "name": site["name"], "url": site["url"]}
            )
    for items in by_profile.values():
        items.sort(key=lambda s: str(s["name"]).casefold())
    return personas, sites, by_profile


def subject_info(anomaly: dict[str, Any], maps: tuple) -> dict[str, Any]:
    personas, sites, by_profile = maps
    t = anomaly["type"]
    eid = str(anomaly["entity_id"])
    if t in MANAGED_TYPES:
        known = eid in personas
        return {
            "kind": "persona",
            "id": eid,
            "name": personas.get(eid, eid),
            "known": known,
        }
    if t in PROFILE_TYPES:
        apps = by_profile.get(eid, [])
        name = ", ".join(a["name"] for a in apps) if apps else eid
        return {"kind": "profile", "id": eid, "name": name, "sites": apps}
    if t in SITE_TYPES:
        site = sites.get(eid)
        return {
            "kind": "site",
            "id": eid,
            "name": site["name"] if site else eid,
            "url": site["url"] if site else "",
        }
    if t == AnomalyType.CATALOG_DRIFT.value:
        ids = list((anomaly.get("details") or {}).get("sites") or [])
        resolved = []
        for app_id in ids:
            site = sites.get(app_id)
            resolved.append({
                "id": app_id,
                "name": site["name"] if site else app_id,
                "url": site["url"] if site else "",
            })
        return {
            "kind": "catalog",
            "id": "*",
            "name": "Firefox PWA catalog",
            "sites": resolved,
        }
    if t == AnomalyType.CONFIG_DRIFT.value:
        return {"kind": "config", "id": eid, "name": eid}
    return {"kind": "unknown", "id": eid, "name": eid}


def enrich_anomalies(report: SyncReport) -> list[dict[str, Any]]:
    maps = _subject_maps()
    suppressed = recovery_state.suppressed_items()
    for anomaly in report.anomalies:
        anomaly["subject"] = subject_info(anomaly, maps)
        failure = recovery_state.failure_for(
            anomaly["type"], anomaly["entity_id"]
        )
        if failure:
            anomaly["auto_failure"] = failure
        if (
            anomaly["type"],
            anomaly["entity_id"],
        ) in suppressed:
            anomaly["auto_paused"] = True
    return report.anomalies


def _entity_name(anomaly: dict[str, Any], maps: tuple) -> str:
    subject = subject_info(anomaly, maps)
    return str(subject.get("name") or anomaly["entity_id"])


def _is_suppressed(anomaly: dict[str, Any]) -> bool:
    return recovery_state.is_auto_suppressed(
        anomaly["type"], anomaly["entity_id"]
    )


def _quarantine_live_config(
    vault_key: bytes, entity_id: str, entity_name: str, origin: str
) -> str | None:
    live = config.LIVE_CONFIG_PATH
    if not live.exists() or not live.is_file():
        return None
    cap = quarantine.create_capsule(
        vault_key,
        anomaly_type=AnomalyType.CONFIG_DRIFT.value,
        action="regenerate",
        entity_id=entity_id,
        entity_name=entity_name,
        origin=origin,
        impact="regenerated",
        path_sources=[{
            "kind": "file",
            "root": "live_config",
            "path": "",
            "source": live,
        }],
    )
    return cap["id"]


def _quarantine_file(
    vault_key: bytes,
    anomaly_type: str,
    action: str,
    entity_id: str,
    entity_name: str,
    source: Path,
    rel_path: str,
    origin: str = "auto",
) -> str:
    cap = quarantine.create_capsule(
        vault_key,
        anomaly_type=anomaly_type,
        action=action,
        entity_id=entity_id,
        entity_name=entity_name,
        origin=origin,
        impact="quarantined",
        path_sources=[{
            "kind": "file",
            "root": "profiles",
            "path": rel_path,
            "source": source,
        }],
    )
    return cap["id"]


def _quarantine_dir(
    vault_key: bytes,
    anomaly_type: str,
    action: str,
    entity_id: str,
    entity_name: str,
    source: Path,
    origin: str = "auto",
) -> str:
    cap = quarantine.create_capsule(
        vault_key,
        anomaly_type=anomaly_type,
        action=action,
        entity_id=entity_id,
        entity_name=entity_name,
        origin=origin,
        impact="quarantined",
        path_sources=[{
            "kind": "dir",
            "root": "profiles",
            "path": entity_id,
            "source": source,
        }],
    )
    return cap["id"]


def _resolve_auto_anomaly(
    anomaly: dict[str, Any], vault_key: bytes, maps: tuple
) -> tuple[str, str | None, str]:
    """Executa a resolução. Retorna `(action, quarantine_id, impact)`."""
    t = anomaly["type"]
    eid = str(anomaly["entity_id"])
    name = _entity_name(anomaly, maps)

    if t == AnomalyType.CONFIG_DRIFT.value:
        qid = _quarantine_live_config(vault_key, eid, name, "auto")
        regenerate_config()
        return "regenerate", qid, "regenerated"

    if t == AnomalyType.DESKTOP_VISIBILITY_DRIFT.value:
        from pwm.desktop import reapply_visibility

        reapply_visibility(eid)
        return "reapply", None, "reapplied"

    if t == AnomalyType.CATALOG_DRIFT.value:
        resolve_catalog_reapply()
        return "reapply", None, "reapplied"

    if t == AnomalyType.REAL_PENDING_DECRYPT.value:
        from pwm.session import quarantine_profile_sensitive

        cap = quarantine_profile_sensitive(
            vault_key, eid, origin="auto", entity_name=name
        )
        return "quarantine", cap["quarantine_id"], "quarantined"

    if t == AnomalyType.PENDING_DECRYPT.value:
        from pwm import profiles_io

        d = config.PROFILES_DIR / eid
        aes = config.PROFILES_DIR / f"{eid}.aes"
        if not aes.exists():
            raise FileNotFoundError(f"Archive {eid}.aes not found")
        if not d.is_dir():
            raise FileNotFoundError(f"Dir {d} not found")
        qid = _quarantine_dir(
            vault_key, t, "quarantine_dir", eid, name, d
        )
        # `.aes` é a cópia completa/verificada; a pasta pode estar parcial.
        shutil.rmtree(d)
        _ = profiles_io
        return "quarantine_dir", qid, "quarantined"

    if t == AnomalyType.ORPHAN_ARCHIVE.value:
        src = config.PROFILES_DIR / f"{eid}.aes"
        if not src.exists():
            raise FileNotFoundError(f"Archive {eid}.aes not found")
        qid = _quarantine_file(
            vault_key, t, "archive", eid, name, src, f"{eid}.aes"
        )
        src.unlink()
        return "archive", qid, "quarantined"

    raise ValueError(f"Not an auto-resolvable anomaly: {t}")


def auto_resolve(vault_key: bytes) -> list[dict[str, Any]]:
    """Resolve todas as anomalias auto-resolvíveis que ainda restam.

    Nunca levanta para o warm-up: falhas viram `auto_failure` no manifesto.
    Retorna as entradas de relatório criadas nesta rodada.
    """
    created: list[dict[str, Any]] = []
    try:
        report = run_sync()
    except Exception:
        log.exception("auto_resolve: run_sync failed")
        return created

    active = {
        (a["type"], str(a["entity_id"])) for a in report.anomalies
    }
    recovery_state.prune_suppressions(active)
    maps = _subject_maps()

    for anomaly in report.anomalies:
        t = anomaly["type"]
        eid = str(anomaly["entity_id"])
        if t not in AUTO_TYPES:
            continue
        if _is_suppressed(anomaly):
            continue
        name = _entity_name(anomaly, maps)
        try:
            action, qid, impact = _resolve_auto_anomaly(
                anomaly, vault_key, maps
            )
        except Exception as e:  # noqa: BLE001 — falha vira card manual
            log.warning("auto_resolve failed for %s/%s: %s", t, eid, e)
            recovery_state.record_failure(t, eid, str(e))
            continue
        recovery_state.clear_failure(t, eid)
        item = recovery_state.add_report_item(
            anomaly_type=t,
            action=action,
            entity_id=eid,
            entity_name=name,
            quarantine_id=qid,
            impact=impact,
        )
        created.append(item)
    return created


def report_payload() -> dict[str, Any]:
    """Itens pendentes do relatório + status atual das cápsulas."""
    items = recovery_state.pending_report_items()
    if not items:
        return {"report_pending": False, "auto_resolved": []}
    statuses: dict[str, dict[str, Any]] = {}
    try:
        listing = quarantine.list_capsules()["items"]
        statuses = {str(i["id"]): i for i in listing}
    except Exception as e:  # noqa: BLE001
        log.warning("Could not list capsules for report: %s", e)
    out = []
    for item in items:
        qid = item.get("quarantine_id")
        row = statuses.get(str(qid)) if qid else None
        out.append({
            **item,
            "quarantine_path": row["path"] if row else item.get("quarantine_path"),
            "quarantine_status": row["status"] if row else ("none" if not qid else "missing"),
        })
    return {"report_pending": True, "auto_resolved": out}
