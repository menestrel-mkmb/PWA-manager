"""Rotas de sistema: crypto-params, install-mode e relatório de sync."""
import base64

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from adapter.dependencies import get_aes_key, get_session_id
from pwm.config import get_settings
from pwm.db import get_runtime_state, set_runtime_state
from pwm.session import get_session_salt
from pwm.sync import run_sync

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/sync")
async def sync_report(_: bytes = Depends(get_aes_key)):
    """Relatório tripartite read-only (DB <-> config <-> filesystem)."""
    report = run_sync()
    return {
        "anomalies": report.anomalies,
        "db_consistent": report.db_consistent,
        "fs_consistent": report.fs_consistent,
        "config_valid": report.config_valid,
        "requires_resolution": report.requires_resolution,
    }


@router.get("/config/crypto-params")
async def crypto_params(_: str = Depends(get_session_id)):
    """Fonte única dos parâmetros PBKDF2 (armadilha nº 1 do doc).

    ⚠️ Exige APENAS login (JWT) — nunca get_aes_key: estes parâmetros são
    o PRIMEIRO passo do unlock; exigir a chave aqui recria o deadlock.
    O salt é o da SESSÃO (persistido em runtime_state): garante que a
    chave derivada no browser seja estável entre boots.
    """
    settings = get_settings()
    salt = get_session_salt()
    return {
        "iterations": settings.pbkdf2_iterations,
        "hash": "SHA-256",
        "key_size": settings.aes_key_size,
        "salt_b64": base64.b64encode(salt).decode(),
    }


class InstallModeBody(BaseModel):
    enabled: bool


INSTALL_MODE_KEY = "install_mode"


def _read_install_mode() -> bool:
    state = get_runtime_state(INSTALL_MODE_KEY)
    return bool(state and state.get("enabled"))


@router.get("/settings/install-mode")
async def get_install_mode(_: bytes = Depends(get_aes_key)):
    return {"enabled": _read_install_mode()}


@router.post("/settings/install-mode")
async def set_install_mode(body: InstallModeBody, _: bytes = Depends(get_aes_key)):
    set_runtime_state(INSTALL_MODE_KEY, {"enabled": body.enabled})
    return {"enabled": body.enabled}
