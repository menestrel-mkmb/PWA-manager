"""Rotas de sistema: expõe pwm.sync (checklist: CRUD mapeado a db/merge/sync)."""
from fastapi import APIRouter, Depends

from adapter.dependencies import get_aes_key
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
