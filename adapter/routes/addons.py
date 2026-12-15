"""Rotas da aba Add-ons (docs/addon-tab.md, D-3; v2.2 = docs/addons-ui-v2.md):
captura + lote + install seed + uninstall + rollback.

Espelho de `routes/scripts.py`: `Depends(get_aes_key)` (401),
`AddonError` → 400, `LookupError` → 404, work pesado em `asyncio.to_thread`.
"""
import asyncio
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from adapter.dependencies import get_aes_key
from adapter.errors import ApiError
from pwm.addons import (
    AddonError,
    ensure_xpi_cache,
    export_addon,
    guard_profile,
    import_addon,
    install_cancel,
    install_silent,
    install_status,
    installed_uuid,
    launch_dialog_install,
    overview,
    remove_policy_entry,
    rollback_addon,
    seed_install,
    uninstall_seed,
    verify_addon,
)
from pwm.i18n import resolve_lang, tr_map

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
    # D14: "dialog" | "silent"; default = seed legado (CLI/testes — a UI
    # sempre passa o modo explícito)
    mode: str = "seed"


class UninstallIn(BaseModel):
    addon_id: str
    targets: list[str] = []


def _wrap_addon_error(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except AddonError as e:
        raise ApiError(400, e.code, params=e.params) from e
    except LookupError as e:
        raise ApiError(404, "addons.not_found") from e


def _validate_body_envelope(envelope: dict | None) -> dict | None:
    if envelope is None:
        return None
    from pwm.addons import _validate_envelope

    try:
        return _validate_envelope(envelope)
    except AddonError as e:
        raise ApiError(400, e.code, params=e.params) from e


def _apply_batch(body: ApplyIn, lang: str = "en-US") -> dict:
    envelope = _validate_body_envelope(body.envelope)
    if envelope is not None and envelope.get("addon_id") != body.addon_id:
        # docs/addons-ui-v2.md F1/D12: a UI nunca injeta o add-on errado
        raise ApiError(
            400,
            "addons.envelope.addon_mismatch",
            params={
                "found": envelope.get("addon_id"),
                "expected": body.addon_id,
            },
        )
    if envelope is None:
        if not body.source_profile:
            raise ApiError(400, "addons.apply.source_required")
        envelope = _wrap_addon_error(export_addon, body.addon_id, body.source_profile)
    if not body.targets:
        raise ApiError(400, "addons.apply.target_required")

    result: dict = {"applied": [], "skipped": [], "failed": []}
    for pid in body.targets:
        try:
            guard_profile(pid)  # indisponível (em uso/cripto/ausente) → skipped
        except AddonError as e:
            result["skipped"].append({
                "profile_id": pid,
                "reason": tr_map(e.code, lang, e.params),
            })
            continue
        seeded = False
        try:
            if body.install and installed_uuid(pid, body.addon_id) is None:
                seed_install(pid, body.addon_id)
                seeded = True
            entry = import_addon(envelope, pid)
        except AddonError as e:
            item: dict = {
                "profile_id": pid,
                "error": tr_map(e.code, lang, e.params),
            }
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


def _install_batch(body: InstallIn, lang: str = "en-US") -> dict:
    """Seed de instalação por alvo (docs/addons-ui-v2.md D6/D5)."""
    result: dict = {"installed": [], "skipped": [], "failed": []}
    for pid in body.targets:
        try:
            guard_profile(pid)
        except AddonError as e:
            result["skipped"].append({
                "profile_id": pid,
                "reason": tr_map(e.code, lang, e.params),
            })
            continue
        if installed_uuid(pid, body.addon_id):
            result["skipped"].append({
                "profile_id": pid,
                "reason": tr_map(
                    "addons.install.already_installed",
                    lang,
                    {"addon": body.addon_id, "profile": pid},
                ),
            })
            continue
        try:
            entry = seed_install(pid, body.addon_id)
        except AddonError as e:
            result["failed"].append({
                "profile_id": pid,
                "error": tr_map(e.code, lang, e.params),
            })
            continue
        seeded = entry.get("seeded") or {}
        result["installed"].append({
            "profile_id": pid,
            "uuid": seeded.get("uuid"),
            "xpi": seeded.get("xpi_copied", False),
        })
    return result


def _uninstall_batch(body: UninstallIn, lang: str = "en-US") -> dict:
    """Desfaz o seed por alvo (rollback de grupo 2, docs/addons-ui-v2.md D8)."""
    result: dict = {"restored": [], "skipped": [], "failed": []}
    for pid in body.targets:
        try:
            guard_profile(pid)
        except AddonError as e:
            result["skipped"].append({
                "profile_id": pid,
                "reason": tr_map(e.code, lang, e.params),
            })
            continue
        try:
            out = uninstall_seed(pid, body.addon_id)
        except AddonError as e:
            result["failed"].append({
                "profile_id": pid,
                "error": tr_map(e.code, lang, e.params),
            })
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
async def addons_apply_route(
    body: ApplyIn,
    request: Request,
    _: bytes = Depends(get_aes_key),
):
    """Import em lote (A2): backup raw + write + verify por alvo."""
    lang = resolve_lang(request.headers.get("accept-language"))
    return await asyncio.to_thread(_apply_batch, body, lang)


@router.post("/install")
async def addons_install_route(
    body: InstallIn,
    request: Request,
    _: bytes = Depends(get_aes_key),
):
    """Instalação D14: `dialog` = lança o PWA na URL do XPI (1 alvo — fila
    1-a-1, UI enforça); `silent` = entrada temporária na policy; `seed` =
    legado CLI (docs/addons-ui-v2.md §4.1)."""
    if body.mode == "dialog":
        if len(body.targets) != 1:
            raise ApiError(400, "addons.install.dialog_one_target")
        return await asyncio.to_thread(
            _wrap_addon_error, launch_dialog_install, body.targets[0], body.addon_id
        )
    if body.mode == "silent":
        return await asyncio.to_thread(
            _wrap_addon_error, install_silent, body.addon_id, body.targets
        )
    if body.mode == "seed":
        lang = resolve_lang(request.headers.get("accept-language"))
        return await asyncio.to_thread(_install_batch, body, lang)
    raise ApiError(
        400, "addons.install.mode_unknown", params={"mode": body.mode}
    )


class InstallStatusIn(BaseModel):
    addon_id: str


@router.post("/install-status")
async def addons_install_status_route(
    body: InstallStatusIn, _: bytes = Depends(get_aes_key)
):
    """Detecção dos pendentes (prova em disco) + conclusão: sai do pendente,
    restaura `start_url` (O2) e remove a entrada da policy quando 100%."""
    return await asyncio.to_thread(_wrap_addon_error, install_status, body.addon_id)


class InstallCancelIn(BaseModel):
    addon_id: str
    profile_id: str | None = None  # diálogo: 1 perfil; None no soft: silent


@router.post("/install-cancel")
async def addons_install_cancel_route(
    body: InstallCancelIn, _: bytes = Depends(get_aes_key)
):
    """Cancela pendente (restaura start_url, remove entrada da policy)."""
    return await asyncio.to_thread(
        _wrap_addon_error, install_cancel, body.profile_id or "", body.addon_id
    )


class PolicyRemoveIn(BaseModel):
    addon_id: str


@router.post("/policy-remove")
async def addons_policy_remove_route(
    body: PolicyRemoveIn, _: bytes = Depends(get_aes_key)
):
    """Remove SÓ a entrada gerenciada da policy ("Remover policy AMO") —
    add-ons já instalados permanecem; pendentes não instalados → cancelled.
    Nunca toca em entradas de terceiros (uBlock)."""
    return await asyncio.to_thread(
        _wrap_addon_error, remove_policy_entry, body.addon_id
    )


@router.get("/xpi/{addon_id}")
async def addons_xpi_route(addon_id: str):
    """XPI cacheado — SEM auth (a policy da Gecko não manda credenciais;
    bind é 127.0.0.1 e o XPI já mora em perfis deste usuário)."""
    try:
        path = await asyncio.to_thread(ensure_xpi_cache, addon_id)
    except AddonError as e:
        raise ApiError(404, e.code, params=e.params) from e
    return FileResponse(
        path, media_type="application/x-xpinstall"
    )


@router.post("/uninstall")
async def addons_uninstall_route(
    body: UninstallIn,
    request: Request,
    _: bytes = Depends(get_aes_key),
):
    """Desfaz o seed (rollback de grupo 2) — só o que este gerenciador criou."""
    lang = resolve_lang(request.headers.get("accept-language"))
    return await asyncio.to_thread(_uninstall_batch, body, lang)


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
