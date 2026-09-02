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
    """Lista sites. Sem JOIN com persona_sites para evitar duplicatas."""
    query = """
        SELECT s.app_id, s.name, s.url, s.icon_url, s.source, s.profile_id,
               (SELECT COUNT(*) FROM persona_sites ps WHERE ps.app_id = s.app_id) AS persona_count
        FROM sites s
    """
    params: list[str] = []
    if persona_id:
        query += """
            INNER JOIN persona_sites ps ON s.app_id = ps.app_id
            WHERE ps.persona_id = ?
        """
        params.append(persona_id)
    query += " ORDER BY name"

    with get_connection() as conn:
        rows = conn.execute(query, params).fetchall()
        result = [dict(r) for r in rows]

        # Fetch persona names for each site
        site_ids = [r["app_id"] for r in result]
        if site_ids:
            placeholders = ",".join("?" * len(site_ids))
            name_rows = conn.execute(f"""
                SELECT ps.app_id, p.name
                FROM persona_sites ps
                JOIN personas p ON p.id = ps.persona_id
                WHERE ps.app_id IN ({placeholders})
                ORDER BY p.name
            """, site_ids).fetchall()
            names_map: dict[str, list[str]] = {}
            for nr in name_rows:
                names_map.setdefault(nr["app_id"], []).append(nr["name"])
            for r in result:
                # "All" is auto-managed with all sites — count it
                r["persona_count"] = r["persona_count"] + 1
                r["persona_names"] = ["All"] + names_map.get(r["app_id"], [])

    return result
