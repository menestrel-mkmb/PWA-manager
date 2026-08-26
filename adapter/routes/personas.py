
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from adapter.dependencies import get_aes_key
from pwm.config import DATA_DIR
from pwm.db import get_connection
from pwm.merge import write_config

router = APIRouter(prefix="/api/personas", tags=["personas"])


class PersonaOut(BaseModel):
    id: str
    name: str
    enabled: bool
    sort_order: int


@router.get("", response_model=list[PersonaOut])
async def list_personas(_: bytes = Depends(get_aes_key)):
    """Lista personas. Requer unlock (chave valida sessão ativa)."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT id, name, enabled, sort_order FROM personas ORDER BY sort_order, name"
        ).fetchall()
    return [dict(r) for r in rows]


@router.post("/{persona_id}/toggle")
async def toggle_persona(persona_id: str, _: bytes = Depends(get_aes_key)):
    """Toggle enabled/disabled. Idempotente. Re-gera config derivado."""
    with get_connection() as conn:
        cur = conn.execute(
            "UPDATE personas SET enabled = NOT enabled,"
            " updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (persona_id,),
        )
        if cur.rowcount == 0:
            raise HTTPException(404, f"Persona {persona_id} não encontrada")

    # Fora da conexão: write_config abre sua própria (DB é fonte; config é derivado)
    write_config(DATA_DIR / "config.complete.json", DATA_DIR / "config.last_valid.json")

    return {"status": "toggled", "id": persona_id}
