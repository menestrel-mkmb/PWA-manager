"""Rotas de recuperação: manifesto + resolução guiada de anomalias."""

import asyncio

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from adapter.dependencies import get_aes_key
from adapter.errors import ApiError
from pwm import oplock
from pwm.oplock import OpLockTimeout
from pwm.paths import InvalidPathError, safe_component
from pwm.session import archive_profile
from pwm.sync import (
    regenerate_config,
    resolve_missing_forget,
    resolve_missing_relink,
    resolve_missing_restore_archive,
    resolve_orphan_archive,
    resolve_pending_complete,
    resolve_pending_discard,
    resolve_unmanaged_import,
    restore_snapshot,
    run_sync,
)

router = APIRouter(prefix="/api/recovery", tags=["recovery"])


class ResolveRequest(BaseModel):
    type: str
    entity_id: str
    action: str
    target_persona_id: str | None = None  # p/ unmanaged_decrypted -> import
    target: str | None = None             # p/ missing_profile -> relink


@router.get("/manifest")
async def recovery_manifest(_: bytes = Depends(get_aes_key)):
    # Fase 2 do plano fix-abba: event loop NUNCA executa I/O síncrono — o
    # `run_sync` varre o filesystem inteiro.
    from pwm import quarantine, recovery_auto

    report = await asyncio.to_thread(run_sync)
    anomalies = await asyncio.to_thread(recovery_auto.enrich_anomalies, report)
    payload = await asyncio.to_thread(recovery_auto.report_payload)
    issues = await asyncio.to_thread(quarantine.backup_issues)
    return {
        "requires_auth": report.requires_resolution,
        "anomalies": anomalies,
        "fs_consistent": report.fs_consistent,
        "config_valid": report.config_valid,
        "backup_issues": issues,
        **payload,
    }


@router.post("/report/ack")
async def acknowledge_recovery_report(_: bytes = Depends(get_aes_key)):
    """Marca o relatório de auto-resoluções como lido."""
    from pwm import recovery_state

    count = await asyncio.to_thread(recovery_state.acknowledge_report)
    return {"acknowledged": count}


def _validate_resolve_body(body: ResolveRequest) -> None:
    try:
        safe_component(body.entity_id, field="entity id")
        if body.target is not None:
            safe_component(body.target, field="target")
        if body.target_persona_id is not None:
            safe_component(body.target_persona_id, field="target persona id")
    except InvalidPathError as e:
        raise ApiError(400, "recovery.invalid_target") from e


def _resolve(body: ResolveRequest, aes_key: bytes) -> dict:
    """Corpo síncrono do resolve (roda em `to_thread` — Fase 2 do plano)."""
    if body.type == "unmanaged_decrypted":
        if body.action == "archive":
            result = archive_profile(
                body.entity_id,
                aes_key,
                ops_timeout=oplock.INTERACTIVE_OPS_TIMEOUT,
            )
            if result is None:
                raise FileNotFoundError(f"Profile {body.entity_id} missing")
            return {"status": "archived", "path": str(result)}
        if body.action == "import":
            pid = body.target_persona_id or body.entity_id
            resolve_unmanaged_import(pid)
            return {"status": "imported", "persona_id": pid}

    elif body.type == "orphan_archive" and body.action == "archive":
        path = resolve_orphan_archive(
            body.entity_id,
            aes_key,
            ops_timeout=oplock.INTERACTIVE_OPS_TIMEOUT,
        )
        return {"status": "moved_to_backup", "path": str(path)}

    elif body.type == "missing_profile":
        if body.action == "forget":
            resolve_missing_forget(body.entity_id, aes_key)
            return {"status": "forgotten", "id": body.entity_id}
        if body.action == "relink":
            if not body.target:
                raise ApiError(400, "recovery.relink_target_required")
            path = resolve_missing_relink(
                body.entity_id,
                body.target,
                ops_timeout=oplock.INTERACTIVE_OPS_TIMEOUT,
            )
            return {"status": "relinked", "path": str(path)}
        if body.action == "restore_archive":
            path = resolve_missing_restore_archive(
                body.entity_id, ops_timeout=oplock.INTERACTIVE_OPS_TIMEOUT
            )
            return {"status": "archive_restored", "path": str(path)}

    elif body.type == "config_drift":
        if body.action == "regenerate":
            path = regenerate_config(aes_key, origin="manual")
            return {"status": "regenerated", "path": str(path)}
        if body.action == "restore_snapshot":
            src = restore_snapshot(aes_key, origin="manual")
            return {"status": "snapshot_restored", "path": str(src)}

    elif body.type == "pending_decrypt":
        if body.action == "quarantine":
            path = resolve_pending_discard(
                body.entity_id,
                aes_key,
                ops_timeout=oplock.INTERACTIVE_OPS_TIMEOUT,
            )
            return {"status": "discarded", "kept": str(path)}
        if body.action == "complete":
            path = resolve_pending_complete(
                body.entity_id,
                aes_key,
                ops_timeout=oplock.INTERACTIVE_OPS_TIMEOUT,
            )
            return {"status": "completed", "path": str(path)}
        if body.action == "discard":
            path = resolve_pending_discard(
                body.entity_id,
                aes_key,
                ops_timeout=oplock.INTERACTIVE_OPS_TIMEOUT,
            )
            return {"status": "discarded", "kept": str(path)}

    elif body.type == "desktop_visibility_drift" and body.action == "reapply":
        from pwm.desktop import reapply_visibility

        path = reapply_visibility(body.entity_id)
        return {"status": "reapplied", "path": str(path)}

    elif body.type == "real_pending_decrypt":
        from pwm.sync import (
            resolve_real_pending_complete,
            resolve_real_pending_discard,
        )

        if body.action == "quarantine":
            path = resolve_real_pending_discard(
                body.entity_id,
                aes_key,
                ops_timeout=oplock.INTERACTIVE_OPS_TIMEOUT,
            )
            return {"status": "discarded", "kept": str(path)}
        if body.action == "complete":
            path = resolve_real_pending_complete(
                body.entity_id,
                aes_key,
                ops_timeout=oplock.INTERACTIVE_OPS_TIMEOUT,
            )
            return {"status": "completed", "path": str(path)}
        if body.action == "discard":
            path = resolve_real_pending_discard(
                body.entity_id,
                aes_key,
                ops_timeout=oplock.INTERACTIVE_OPS_TIMEOUT,
            )
            return {"status": "discarded", "kept": str(path)}

    elif body.type == "real_missing_profile" and body.action == "forget":
        from pwm.sync import resolve_real_missing_forget

        removed = resolve_real_missing_forget(
            body.entity_id,
            aes_key,
            ops_timeout=oplock.INTERACTIVE_OPS_TIMEOUT,
        )
        return {"status": "forgotten", "id": body.entity_id, "sites_removed": removed}

    elif body.type == "catalog_drift" and body.action == "reapply":
        from pwm.sync import resolve_catalog_reapply

        return {"status": "reapplied", "catalog": resolve_catalog_reapply()}

    raise ApiError(
        400,
        "recovery.unsupported",
        params={"type": body.type, "action": body.action},
    )


@router.post("/resolve")
async def resolve_anomaly(
    body: ResolveRequest,
    aes_key: bytes = Depends(get_aes_key),
):
    # Fase 2 do plano fix-abba: dispatch inteiro (pack/crypto/rmtree) em thread.
    # Fase 3: `OpLockTimeout` -> 409 com orientação de novo clique.
    from pwm.catalog import CatalogUnreadableError

    _validate_resolve_body(body)
    try:
        result = await asyncio.to_thread(_resolve, body, aes_key)
        from pwm import recovery_state

        await asyncio.to_thread(
            recovery_state.unsuppress_auto, body.type, body.entity_id
        )
        await asyncio.to_thread(
            recovery_state.clear_failure, body.type, body.entity_id
        )
        return result
    except CatalogUnreadableError as e:
        raise ApiError(409, e.code) from e
    except InvalidPathError as e:
        raise ApiError(400, "recovery.invalid_target") from e
    except FileNotFoundError as e:
        raise ApiError(404, "recovery.not_found") from e
    except OpLockTimeout as e:
        raise ApiError(409, "recovery.oplock_timeout") from e
    except PermissionError as e:
        raise ApiError(409, "recovery.permission_denied") from e


@router.post("/finalize")
async def finalize_recovery(_: bytes = Depends(get_aes_key)):
    """Re-roda o sync: UI segue para o dashboard se não restar anomalia."""
    report = await asyncio.to_thread(run_sync)
    return {
        "requires_auth": report.requires_resolution,
        "anomalies": report.anomalies,
    }
