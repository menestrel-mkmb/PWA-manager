"""Cópias de Quarentena: listar, restaurar, apagar e expurgo de antigas."""
import asyncio

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from adapter.dependencies import get_aes_key
from adapter.errors import ApiError
from pwm import quarantine
from pwm.external import HostStoreBlockedError
from pwm.oplock import OpLockTimeout

router = APIRouter(prefix="/api/backups", tags=["backups"])


class DeleteOldBody(BaseModel):
    dry_run: bool = False


def _wrap(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except OpLockTimeout as e:
        raise ApiError(409, "backups.busy") from e
    except HostStoreBlockedError as e:
        raise ApiError(403, "backups.host_blocked") from e
    except FileNotFoundError as e:
        raise ApiError(404, "backups.not_found") from e
    except PermissionError as e:
        raise ApiError(409, "backups.in_use") from e
    except quarantine.CapsuleMissing as e:
        raise ApiError(404, "backups.missing") from e
    except quarantine.CapsuleCorrupt as e:
        raise ApiError(409, "backups.corrupt") from e
    except quarantine.QuarantineError as e:
        raise ApiError(400, e.code, params=e.params) from e


@router.get("")
async def list_backups(_: bytes = Depends(get_aes_key)):
    return await asyncio.to_thread(_wrap, quarantine.list_capsules)


@router.post("/delete-old")
async def delete_old_backups(
    body: DeleteOldBody | None = None,
    _: bytes = Depends(get_aes_key),
):
    dry_run = bool(body.dry_run) if body is not None else False
    return await asyncio.to_thread(
        _wrap, quarantine.delete_old_capsules, dry_run=dry_run
    )


@router.post("/{capsule_id}/restore")
async def restore_backup(
    capsule_id: str, aes_key: bytes = Depends(get_aes_key)
):
    return await asyncio.to_thread(
        _wrap, quarantine.restore_capsule, capsule_id, aes_key
    )


@router.post("/{capsule_id}/delete")
async def delete_backup(
    capsule_id: str, _: bytes = Depends(get_aes_key)
):
    return await asyncio.to_thread(_wrap, quarantine.delete_capsule, capsule_id)
