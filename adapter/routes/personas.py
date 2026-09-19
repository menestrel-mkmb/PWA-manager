
import asyncio
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from adapter.dependencies import get_aes_key
from pwm.config import DATA_DIR
from pwm.db import get_connection
from pwm.merge import write_config

router = APIRouter(prefix="/api/personas", tags=["personas"])


async def _apply_effective_state(aes_key: bytes) -> dict:
    """Aplica cripto/visibilidade após mudança de enable/assign (Fase 6)."""
    from pwm.effective import apply_state

    report = await asyncio.to_thread(apply_state, None, aes_key, False)
    return {
        "locked": report.locked,
        "unlocked": report.unlocked,
        "hidden": report.hidden,
        "shown": report.shown,
        "pending": report.pending,
        "failed": report.failed,
    }


class PersonaOut(BaseModel):
    id: str
    name: str
    enabled: bool
    sort_order: int
    site_ids: list[str] = []


class CreatePersonaIn(BaseModel):
    name: str


class RenamePersonaIn(BaseModel):
    name: str


class SetSitesIn(BaseModel):
    site_ids: list[str]


def _get_site_ids(conn, persona_id: str) -> list[str]:
    rows = conn.execute(
        "SELECT app_id FROM persona_sites WHERE persona_id = ?",
        (persona_id,),
    ).fetchall()
    return [r["app_id"] for r in rows]


@router.get("", response_model=list[PersonaOut])
async def list_personas(_: bytes = Depends(get_aes_key)):
    """Lista personas com seus site_ids. Requer unlock."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT id, name, enabled, sort_order FROM personas ORDER BY sort_order, name"
        ).fetchall()
        all_site_ids = [r["app_id"] for r in conn.execute("SELECT app_id FROM sites").fetchall()]
        result = []
        for r in rows:
            d = dict(r)
            if d["id"] == "all":
                d["site_ids"] = all_site_ids
            else:
                d["site_ids"] = _get_site_ids(conn, d["id"])
            result.append(d)
    return result


@router.post("", response_model=PersonaOut)
async def create_persona(body: CreatePersonaIn, _: bytes = Depends(get_aes_key)):
    """Cria uma nova persona."""
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "Nome não pode ser vazio")
    persona_id = uuid.uuid4().hex[:8]
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO personas (id, name, enabled, sort_order) VALUES (?, ?, 0, 0)",
            (persona_id, name),
        )
        row = conn.execute(
            "SELECT id, name, enabled, sort_order FROM personas WHERE id = ?",
            (persona_id,),
        ).fetchone()
    write_config(DATA_DIR / "config.complete.json", DATA_DIR / "config.last_valid.json")
    d = dict(row)
    d["site_ids"] = []
    return d


@router.post("/{persona_id}/rename")
async def rename_persona(persona_id: str, body: RenamePersonaIn, _: bytes = Depends(get_aes_key)):
    """Renomeia uma persona."""
    if persona_id == "all":
        raise HTTPException(400, "A persona 'All' não pode ser renomeada")
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "Nome não pode ser vazio")
    with get_connection() as conn:
        cur = conn.execute(
            "UPDATE personas SET name = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (name, persona_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(404, f"Persona {persona_id} não encontrada")
    return {"status": "renamed", "id": persona_id, "name": name}


@router.post("/{persona_id}/delete")
async def delete_persona(persona_id: str, _: bytes = Depends(get_aes_key)):
    """Exclui uma persona e suas associações."""
    if persona_id == "all":
        raise HTTPException(400, "A persona 'All' não pode ser excluída")
    with get_connection() as conn:
        cur = conn.execute("DELETE FROM personas WHERE id = ?", (persona_id,))
        if cur.rowcount == 0:
            raise HTTPException(404, f"Persona {persona_id} não encontrada")
    write_config(DATA_DIR / "config.complete.json", DATA_DIR / "config.last_valid.json")
    return {"status": "deleted", "id": persona_id}


@router.post("/{persona_id}/sites")
async def set_persona_sites(persona_id: str, body: SetSitesIn, aes_key: bytes = Depends(get_aes_key)):
    """Substitui os sites atribuídos a uma persona."""
    if persona_id == "all":
        raise HTTPException(400, "A persona 'All' é administrada automaticamente com todos os sites")
    with get_connection() as conn:
        exists = conn.execute(
            "SELECT id FROM personas WHERE id = ?", (persona_id,)
        ).fetchone()
        if not exists:
            raise HTTPException(404, f"Persona {persona_id} não encontrada")
        conn.execute("DELETE FROM persona_sites WHERE persona_id = ?", (persona_id,))
        for app_id in body.site_ids:
            conn.execute(
                "INSERT OR IGNORE INTO persona_sites (persona_id, app_id) VALUES (?, ?)",
                (persona_id, app_id),
            )
    write_config(DATA_DIR / "config.complete.json", DATA_DIR / "config.last_valid.json")
    result = await _apply_effective_state(aes_key)
    return {"status": "saved", "id": persona_id, "count": len(body.site_ids), **result}


@router.post("/{persona_id}/toggle")
async def toggle_persona(persona_id: str, aes_key: bytes = Depends(get_aes_key)):
    """Toggle enabled/disabled. Idempotente. Re-gera config e aplica estado."""
    with get_connection() as conn:
        cur = conn.execute(
            "UPDATE personas SET enabled = NOT enabled,"
            " updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (persona_id,),
        )
        if cur.rowcount == 0:
            raise HTTPException(404, f"Persona {persona_id} não encontrada")

    write_config(DATA_DIR / "config.complete.json", DATA_DIR / "config.last_valid.json")

    result = await _apply_effective_state(aes_key)
    return {"status": "toggled", "id": persona_id, **result}
