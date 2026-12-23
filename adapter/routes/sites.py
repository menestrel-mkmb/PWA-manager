"""Listagem de sites por contexto (persona)."""
import asyncio

from fastapi import APIRouter, Depends

from adapter.dependencies import get_aes_key
from pwm.db import get_connection

router = APIRouter(prefix="/api/sites", tags=["sites"])


def _list_sites(persona_id: str | None) -> list[dict]:
    query = """
        SELECT s.app_id, s.name, s.url, s.icon_url, s.source, s.profile_id,
               (SELECT COUNT(*) FROM persona_sites ps
                 WHERE ps.app_id = s.app_id AND ps.persona_id != 'all'
                ) AS persona_count
        FROM sites s
    """
    params: list[str] = []
    if persona_id:
        query += """
            INNER JOIN persona_sites ps ON s.app_id = ps.app_id
            WHERE ps.persona_id = ?
        """
        params.append(persona_id)
    query += " ORDER BY name COLLATE NOCASE"

    with get_connection() as conn:
        rows = conn.execute(query, params).fetchall()
        result = [dict(r) for r in rows]

        # Fetch persona names for each site (sem o balde `all`)
        site_ids = [r["app_id"] for r in result]
        names_map: dict[str, list[str]] = {}
        if site_ids:
            placeholders = ",".join("?" * len(site_ids))
            name_rows = conn.execute(f"""
                SELECT ps.app_id, p.name
                FROM persona_sites ps
                JOIN personas p ON p.id = ps.persona_id
                WHERE ps.app_id IN ({placeholders}) AND p.id != 'all'
                ORDER BY p.name
            """, site_ids).fetchall()
            for nr in name_rows:
                names_map.setdefault(nr["app_id"], []).append(nr["name"])

        for r in result:
            r["persona_names"] = names_map.get(r["app_id"], [])
            r["unassigned"] = not r["persona_names"]

    return result


@router.get("")
async def list_sites(
    persona_id: str | None = None,
    _: bytes = Depends(get_aes_key),
):
    """Lista sites. Sem JOIN com persona_sites para evitar duplicatas.

    Fase 12: `persona_count`/`persona_names` são as personas REAIS — o balde
    automático `all` não conta. `unassigned` marca o site que ainda não está
    em nenhuma persona (só no balde `all`, ou nem isso): é ele que a UI mostra
    como "sem persona".
    """
    return await asyncio.to_thread(_list_sites, persona_id)
