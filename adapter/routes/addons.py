"""Rotas da aba Add-ons (docs/addon-tab.md, D-3; v2.2 = docs/addons-ui-v2.md):
captura + lote + install seed + uninstall + rollback.

Espelho de `routes/scripts.py`: `Depends(get_aes_key)` (401),
`AddonError` → 400, `LookupError` → 404, work pesado em `asyncio.to_thread`.
"""
import asyncio
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from adapter.dependencies import get_aes_key
from pwm.addons import (
    AddonError,
    export_addon,
    guard_profile,
    import_addon,
    installed_uuid,
    overview,
    rollback_addon,
    seed_install,
    uninstall_seed,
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
    install: bool = False  # docs/addons-ui-v2.md D5: injetar add-on com config


class VerifyIn(BaseModel):
    addon_id: str
    profile_id: str


class RollbackIn(BaseModel):
    addon_id: str
    profile_id: str
    ts: str | None = None


class InstallIn(BaseModel):
    addon_id: str
    targets: list[str] = []


class UninstallIn(BaseModel):
    addon_id: str
    targets: list[str] = []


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
    if envelope is not None and envelope.get("addon_id") != body.addon_id:
        # docs/addons-ui-v2.md F1/D12: a UI nunca injeta o add-on errado
        raise HTTPException(
            400,
            f"Envelope é de '{envelope.get('addon_id')}' (esperado '{body.addon_id}')",
        )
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
        seeded = False
        try:
            if body.install and installed_uuid(pid, body.addon_id) is None:
                seed_install(pid, body.addon_id)
                seeded = True
            entry = import_addon(envelope, pid)
        except AddonError as e:
            item: dict = {"profile_id": pid, "error": str(e)}
            if seeded:
                item["seeded"] = True  # instalou e falhou no import ⇒ undo = uninstall
            bts = getattr(e, "backup_ts", None)
            if bts:
                item["backup_ts"] = bts
            result["failed"].append(item)
            continue
        result["applied"].append({
            "profile_id": pid,
            "state": entry["state"],
            "written": entry.get("written", 0),
            "kept": entry.get("kept", 0),
            "backup_ts": Path(entry["backup"]).name if entry.get("backup") else None,
            "seeded": seeded,
        })
    return result


def _install_batch(body: InstallIn) -> dict:
    """Seed de instalação por alvo (docs/addons-ui-v2.md D6/D5)."""
    result: dict = {"installed": [], "skipped": [], "failed": []}
    for pid in body.targets:
        try:
            guard_profile(pid)
        except AddonError as e:
            result["skipped"].append({"profile_id": pid, "reason": str(e)})
            continue
        if installed_uuid(pid, body.addon_id):
            result["skipped"].append({"profile_id": pid, "reason": "já instalado"})
            continue
        try:
            entry = seed_install(pid, body.addon_id)
        except AddonError as e:
            result["failed"].append({"profile_id": pid, "error": str(e)})
            continue
        seeded = entry.get("seeded") or {}
        result["installed"].append({
            "profile_id": pid,
            "uuid": seeded.get("uuid"),
            "xpi": seeded.get("xpi_copied", False),
        })
    return result


def _uninstall_batch(body: UninstallIn) -> dict:
    """Desfaz o seed por alvo (rollback de grupo 2, docs/addons-ui-v2.md D8)."""
    result: dict = {"restored": [], "skipped": [], "failed": []}
    for pid in body.targets:
        try:
            guard_profile(pid)
        except AddonError as e:
            result["skipped"].append({"profile_id": pid, "reason": str(e)})
            continue
        try:
            out = uninstall_seed(pid, body.addon_id)
        except AddonError as e:
            result["failed"].append({"profile_id": pid, "error": str(e)})
            continue
        result["restored"].append({
            "profile_id": pid,
            "state": out.get("state", "never"),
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


@router.post("/install")
async def addons_install_route(body: InstallIn, _: bytes = Depends(get_aes_key)):
    """Seed de instalação por alvo (XPI do template + pref + store vazio)."""
    return await asyncio.to_thread(_install_batch, body)


@router.post("/uninstall")
async def addons_uninstall_route(body: UninstallIn, _: bytes = Depends(get_aes_key)):
    """Desfaz o seed (rollback de grupo 2) — só o que este gerenciador criou."""
    return await asyncio.to_thread(_uninstall_batch, body)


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
