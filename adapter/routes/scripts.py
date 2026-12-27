"""Rotas da aba Scripts (docs/scripts-tab.md): CRUD + status + lote em user.js."""
import asyncio

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from adapter.dependencies import get_aes_key
from adapter.errors import ApiError
from pwm.scripts import (
    EXPORT_FORMAT,
    EXPORT_VERSION,
    ScriptError,
    ScriptNotFound,
    apply_script,
    create_script,
    delete_script,
    export_scripts,
    get_script,
    import_scripts,
    list_scripts,
    remove_from_script,
    script_status,
    update_script,
)

router = APIRouter(prefix="/api/scripts", tags=["scripts"])


class ScriptIn(BaseModel):
    title: str
    description: str = ""
    prefs: list[dict]


class BatchIn(BaseModel):
    targets: list[str] = []
    include_template: bool = False


class ScriptsImportIn(BaseModel):
    scripts: list[dict]
    replace: bool = False


def _get_or_404(script_id: str) -> dict:
    script = get_script(script_id)
    if script is None:
        raise ApiError(404, "scripts.not_found", params={"id": script_id})
    return script


def _wrap_script_error(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except ScriptError as e:
        raise ApiError(400, e.code, params=e.params) from e
    except ScriptNotFound as e:
        raise ApiError(404, e.code, params=e.params) from e
    except LookupError as e:
        raise ApiError(404, "scripts.not_found") from e


def _import_scripts(body: ScriptsImportIn) -> dict:
    payload = {
        "format": EXPORT_FORMAT,
        "version": EXPORT_VERSION,
        "scripts": body.scripts,
    }
    return _wrap_script_error(import_scripts, payload, replace=body.replace)


def _update_script(script_id: str, body: ScriptIn) -> dict:
    _get_or_404(script_id)
    return _wrap_script_error(
        update_script, script_id, body.title, body.description, body.prefs
    )


def _delete_script(script_id: str) -> dict:
    _get_or_404(script_id)
    _wrap_script_error(delete_script, script_id)
    return {"deleted": True}


def _script_status(script_id: str) -> dict:
    script = _get_or_404(script_id)
    return script_status(script)


def _batch_targets(body: BatchIn) -> list[str]:
    if not body.targets and not body.include_template:
        raise ApiError(400, "scripts.targets_required")
    return body.targets


def _apply_script(script_id: str, body: BatchIn) -> dict:
    targets = _batch_targets(body)
    return apply_script(_get_or_404(script_id), targets, body.include_template)


def _remove_script(script_id: str, body: BatchIn) -> dict:
    targets = _batch_targets(body)
    return remove_from_script(
        _get_or_404(script_id), targets, body.include_template
    )


@router.get("")
async def list_scripts_route(_: bytes = Depends(get_aes_key)):
    return await asyncio.to_thread(list_scripts)


@router.get("/export")
async def export_scripts_route(_: bytes = Depends(get_aes_key)):
    """JSON portátil da lista (v1.1) — download com nome estável."""
    return JSONResponse(
        await asyncio.to_thread(export_scripts),
        headers={
            "Content-Disposition": 'attachment; filename="pwm-scripts.json"'
        },
    )


@router.post("/import")
async def import_scripts_route(body: ScriptsImportIn, _: bytes = Depends(get_aes_key)):
    return await asyncio.to_thread(_import_scripts, body)


@router.post("", status_code=201)
async def create_script_route(body: ScriptIn, _: bytes = Depends(get_aes_key)):
    return await asyncio.to_thread(
        _wrap_script_error,
        create_script, body.title, body.description, body.prefs,
    )


@router.put("/{script_id}")
async def update_script_route(
    script_id: str, body: ScriptIn, _: bytes = Depends(get_aes_key)
):
    return await asyncio.to_thread(_update_script, script_id, body)


@router.delete("/{script_id}")
async def delete_script_route(script_id: str, _: bytes = Depends(get_aes_key)):
    return await asyncio.to_thread(_delete_script, script_id)


@router.get("/{script_id}/status")
async def script_status_route(script_id: str, _: bytes = Depends(get_aes_key)):
    # 65+ leituras de user.js: IO-bound -> fora do event loop
    return await asyncio.to_thread(_script_status, script_id)


@router.post("/{script_id}/apply")
async def apply_script_route(
    script_id: str, body: BatchIn, _: bytes = Depends(get_aes_key)
):
    return await asyncio.to_thread(_apply_script, script_id, body)


@router.post("/{script_id}/remove")
async def remove_script_route(
    script_id: str, body: BatchIn, _: bytes = Depends(get_aes_key)
):
    return await asyncio.to_thread(_remove_script, script_id, body)
