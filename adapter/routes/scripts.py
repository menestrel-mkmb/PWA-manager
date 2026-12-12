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


@router.get("")
async def list_scripts_route(_: bytes = Depends(get_aes_key)):
    return list_scripts()


@router.get("/export")
async def export_scripts_route(_: bytes = Depends(get_aes_key)):
    """JSON portátil da lista (v1.1) — download com nome estável."""
    return JSONResponse(
        export_scripts(),
        headers={
            "Content-Disposition": 'attachment; filename="pwm-scripts.json"'
        },
    )


@router.post("/import")
async def import_scripts_route(body: ScriptsImportIn, _: bytes = Depends(get_aes_key)):
    payload = {
        "format": EXPORT_FORMAT,
        "version": EXPORT_VERSION,
        "scripts": body.scripts,
    }
    return _wrap_script_error(import_scripts, payload, replace=body.replace)


@router.post("", status_code=201)
async def create_script_route(body: ScriptIn, _: bytes = Depends(get_aes_key)):
    return _wrap_script_error(
        create_script, body.title, body.description, body.prefs
    )


@router.put("/{script_id}")
async def update_script_route(
    script_id: str, body: ScriptIn, _: bytes = Depends(get_aes_key)
):
    _get_or_404(script_id)
    return _wrap_script_error(
        update_script, script_id, body.title, body.description, body.prefs
    )


@router.delete("/{script_id}")
async def delete_script_route(script_id: str, _: bytes = Depends(get_aes_key)):
    _get_or_404(script_id)
    _wrap_script_error(delete_script, script_id)
    return {"deleted": True}


@router.get("/{script_id}/status")
async def script_status_route(script_id: str, _: bytes = Depends(get_aes_key)):
    script = _get_or_404(script_id)
    # 65+ leituras de user.js: IO-bound -> fora do event loop
    return await asyncio.to_thread(script_status, script)


@router.post("/{script_id}/apply")
async def apply_script_route(
    script_id: str, body: BatchIn, _: bytes = Depends(get_aes_key)
):
    script = _get_or_404(script_id)
    if not body.targets and not body.include_template:
        raise ApiError(400, "scripts.targets_required")
    return await asyncio.to_thread(
        apply_script, script, body.targets, body.include_template
    )


@router.post("/{script_id}/remove")
async def remove_script_route(
    script_id: str, body: BatchIn, _: bytes = Depends(get_aes_key)
):
    script = _get_or_404(script_id)
    if not body.targets and not body.include_template:
        raise ApiError(400, "scripts.targets_required")
    return await asyncio.to_thread(
        remove_from_script, script, body.targets, body.include_template
    )
