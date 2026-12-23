"""Estado efetivo para a aba "Resultante" da UI.

docs/uxui-enhance-loading-state.md §2.2 — snapshot único (sites + pendências
de cripto + resumo + último relatório) para conferência rápida sem rodar
apply nem varrer o filesystem na UI.
"""
import asyncio

from fastapi import APIRouter, Depends

from adapter.dependencies import get_aes_key
from pwm.effective import effective_view

router = APIRouter(prefix="/api/effective", tags=["effective"])


@router.get("/state")
async def get_effective_state(_: bytes = Depends(get_aes_key)):
    """Sites ativos/inativos, pendências de criptografia/descriptografia e
    resumo (sites vs profiles únicos vs estado no disco)."""
    return await asyncio.to_thread(effective_view)
