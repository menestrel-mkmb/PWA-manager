"""Rotas da aba Add-ons (docs/addon-tab.md, D-3): captura + lote + rollback.

Espelho de `routes/scripts.py`: `Depends(get_aes_key)` (401),
`AddonError` → 400, `LookupError` → 404, work pesado em `asyncio.to_thread`.
"""
import asyncio

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from adapter.dependencies import get_aes_key
from pwm.addons import (
    AddonError,
    export_addon,
    guard_profile,
    import_addon,
    overview,
    rollback_addon,
    verify_addon,
)

router = APIRouter(prefix="/api/addons", tags=["addons"])


class CaptureIn(BaseModel):
    addon_id: str
    profile_id: str | None = None


class ApplyIn(BaseModel):
    addon_id: str
    source_profile: str | None = None
    envelope: dict | None = None
    targets: list[str] = []


class VerifyIn(BaseModel):
    addon_id: str
    profile_id: str


class RollbackIn(BaseModel):
    addon_id: str
    profile_id: str
    ts: str | None = None


def _wrap_addon_error(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except AddonError as e:
        raise HTTPException(400, str(e)) from e
    except LookupError as e:
        raise HTTPException(404, str(e)) from e


def _validate_body_envelope(envelope: dict | None) -> dict | None:
    if envelope is None:
        return None
    from pwm.addons import _validate_envelope

    try:
        return _validate_envelope(envelope)
    except AddonError as e:
        raise HTTPException(400, str(e)) from e


def _apply_batch(body: ApplyIn) -> dict:
    envelope = _validate_body_envelope(body.envelope)
    if envelope is None:
        if not body.source_profile:
            raise HTTPException(
                400, "Informe source_profile ou envelope (JSON carregado)"
            )
        envelope = _wrap_addon_error(export_addon, body.addon_id, body.source_profile)
    if not body.targets:
        raise HTTPException(400, "Informe ao menos um alvo (perfil fechado)")

    result: dict = {"applied": [], "skipped": [], "failed": []}
    for pid in body.targets:
        try:
            guard_profile(pid)  # indisponível (em uso/cripto/ausente) → skipped
        except AddonError as e:
            result["skipped"].append({"profile_id": pid, "reason": str(e)})
            continue
        try:
            entry = import_addon(envelope, pid)
        except AddonError as e:
            result["failed"].append({"profile_id": pid, "error": str(e)})
            continue
        result["applied"].append({
            "profile_id": pid,
            "state": entry["state"],
            "written": entry.get("written", 0),
            "kept": entry.get("kept", 0),
        })
    return result


@router.get("")
async def addons_overview_route(_: bytes = Depends(get_aes_key)):
    """Presença-lite + estados + backups por (perfil × addon)."""
    return await asyncio.to_thread(_wrap_addon_error, overview)


@router.post("/capture")
async def addons_capture_route(body: CaptureIn, _: bytes = Depends(get_aes_key)):
    """Captura o envelope do store do addon (preview/download)."""
    return await asyncio.to_thread(
        _wrap_addon_error, export_addon, body.addon_id, body.profile_id
    )


@router.post("/apply")
async def addons_apply_route(body: ApplyIn, _: bytes = Depends(get_aes_key)):
    """Import em lote (A2): backup raw + write + verify por alvo."""
    return await asyncio.to_thread(_apply_batch, body)


@router.post("/verify")
async def addons_verify_route(body: VerifyIn, _: bytes = Depends(get_aes_key)):
    """Re-leitura + compare canônico contra o envelope."""
    return await asyncio.to_thread(
        _wrap_addon_error, verify_addon, body.profile_id, body.addon_id
    )


@router.post("/rollback")
async def addons_rollback_route(body: RollbackIn, _: bytes = Depends(get_aes_key)):
    """Restaura o backup raw (bytes) — ts opcional (default: último)."""
    return await asyncio.to_thread(
        _wrap_addon_error, rollback_addon, body.profile_id, body.addon_id, body.ts
    )
