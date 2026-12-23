"""Listagem de sites por contexto (persona)."""
import asyncio

from fastapi import APIRouter, Depends

from adapter.dependencies import get_aes_key
from adapter.errors import ApiError
from pwm.db import get_connection

router = APIRouter(prefix="/api/sites", tags=["sites"])


def _list_sites(persona_id: str | None) -> list[dict]:
    query = """
        SELECT s.app_id, s.name, s.url, s.icon_url, s.source, s.profile_id,
               (SELECT COUNT(*) FROM persona_sites ps
                 WHERE ps.app_id = s.app_id AND ps.persona_id NOT IN ('all', 'temp-new', 'unassigned')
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
                WHERE ps.app_id IN ({placeholders}) AND p.id NOT IN ('all', 'temp-new', 'unassigned')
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

    Fase 12: `persona_count`/`persona_names` são as personas REAIS — as
    visões derivadas `all`/`unassigned` não contam. `unassigned` marca o site
    que ainda não está em nenhuma persona: é ele que a UI mostra como "sem
    persona".
    """
    return await asyncio.to_thread(_list_sites, persona_id)


@router.get("/events")
async def list_sync_events(_: bytes = Depends(get_aes_key)):
    """Histórico recente de mudanças detectadas no runtime (adicionados/removidos)."""
    from pwm.runtime_sync import load_events

    def _payload():
        items = load_events()
        return {"items": list(reversed(items))}

    return await asyncio.to_thread(_payload)


@router.post("/events/{event_id}/dismiss")
async def dismiss_sync_event(event_id: str, _: bytes = Depends(get_aes_key)):
    """Dispensa o aviso: remove só o evento; perfil/pacote selado ficam."""
    from pwm.runtime_sync import dismiss_event

    try:
        return await asyncio.to_thread(dismiss_event, event_id)
    except FileNotFoundError as e:
        raise ApiError(404, "sites.event_not_found") from e


@router.post("/events/{event_id}/reinstall")
async def reinstall_sync_event(event_id: str, _: bytes = Depends(get_aes_key)):
    """Reinstala PWA removido no mesmo perfil e restaura vínculos de persona."""
    from pwm.runtime_sync import reinstall_event

    try:
        return await asyncio.to_thread(reinstall_event, event_id)
    except FileNotFoundError as e:
        raise ApiError(404, "sites.event_not_found") from e
    except (RuntimeError, ValueError, OSError) as e:
        raise ApiError(
            400, "sites.reinstall_failed", params={"error": str(e)}
        ) from e
