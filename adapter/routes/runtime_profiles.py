"""Rotas dos perfis reais do runtime (página Perfis).

Lista perfis do `config.json` do firefoxpwa com seus PWAs e transforma um
PWA de perfil compartilhado em perfil dedicado (mesmo `app_id`, sem copiar
dados). Erros de domínio mapeiam para 400/404/409; trabalho em thread.
"""
import asyncio

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from adapter.dependencies import get_aes_key
from adapter.errors import ApiError
from pwm.external import HostStoreBlockedError
from pwm.oplock import OpLockTimeout
from pwm.runtime_profiles import (
    RuntimeProfileError,
    extract_site_profile,
    list_profiles,
)

router = APIRouter(prefix="/api/runtime/profiles", tags=["runtime-profiles"])


class ExtractIn(BaseModel):
    name: str | None = None


def _wrap(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except RuntimeProfileError as e:
        raise ApiError(e.status, e.code, params=e.params) from e
    except OpLockTimeout as e:
        raise ApiError(409, "runtime_profiles.oplock_timeout") from e
    except HostStoreBlockedError as e:
        raise ApiError(403, "runtime_profiles.host_store_blocked") from e
    except PermissionError as e:
        raise ApiError(409, "runtime_profiles.permission_denied") from e


@router.get("")
async def get_runtime_profiles(_: bytes = Depends(get_aes_key)):
    profiles = await asyncio.to_thread(_wrap, list_profiles)
    return {"profiles": profiles}


@router.post("/{app_id}/extract")
async def extract_runtime_profile(
    app_id: str,
    body: ExtractIn | None = None,
    _: bytes = Depends(get_aes_key),
):
    name = body.name if body is not None else None
    return await asyncio.to_thread(_wrap, extract_site_profile, app_id, name)
