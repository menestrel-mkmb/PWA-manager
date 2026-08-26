"""Listagem de sites por contexto (persona)."""
from fastapi import APIRouter, Depends

from adapter.dependencies import get_aes_key
from pwm.db import get_connection

router = APIRouter(prefix="/api/sites", tags=["sites"])


@router.get("")
async def list_sites(
    persona_id: str | None = None,
    _: bytes = Depends(get_aes_key),
):
    """Lista sites, opcionalmente filtrados por persona."""
    query = """
        SELECT s.app_id, s.name, s.url, s.icon_url, s.source,
               s.profile_id, ps.persona_id
        FROM sites s
        LEFT JOIN persona_sites ps ON s.app_id = ps.app_id
    """
    params: list[str] = []
    if persona_id:
        query += " WHERE ps.persona_id = ?"
        params.append(persona_id)
    query += " ORDER BY s.name"

    with get_connection() as conn:
        rows = conn.execute(query, params).fetchall()
    return [dict(r) for r in rows]
