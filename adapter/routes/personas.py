
import asyncio
import uuid

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from adapter.dependencies import get_aes_key
from adapter.errors import ApiError
from pwm.db import get_connection
from pwm.merge import publish_config
from pwm.personas import (
    EXPORT_FORMAT,
    EXPORT_VERSION,
    RESERVED_PERSONA_IDS,
    PersonaError,
    export_personas,
    import_personas,
    retire_persona_artifacts,
)

router = APIRouter(prefix="/api/personas", tags=["personas"])


def _request_reconcile() -> dict:
    """Mudança de persona/site marca reconciliação pendente.

    A aplicação acontece pela UI via SSE `/actions/apply` (POST rápido +
    progresso na Atividade) — o `_apply_effective_state` inline antigo
    bloqueava o POST por minutos sem nenhum indicador
    (docs/uxui-enhance-loading-state.md §0.3/§2.2).
    """
    from pwm.effective import set_reconcile_pending

    set_reconcile_pending(True)
    return {"reconcile_pending": True}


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


class PersonasImportIn(BaseModel):
    personas: list[dict]
    sites: list[dict]
    profiles: list[dict] | None = None
    replace: bool = False


def _get_site_ids(conn, persona_id: str) -> list[str]:
    rows = conn.execute(
        "SELECT app_id FROM persona_sites WHERE persona_id = ?",
        (persona_id,),
    ).fetchall()
    return [r["app_id"] for r in rows]


def _list_personas() -> list[dict]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT id, name, enabled, sort_order FROM personas"
            " WHERE id NOT IN ('all', 'temp-new', 'unassigned')"
            " ORDER BY sort_order, name"
        ).fetchall()
        all_sites = [
            r["app_id"]
            for r in conn.execute(
                "SELECT app_id FROM sites"
                " ORDER BY name COLLATE NOCASE, app_id"
            ).fetchall()
        ]
        unassigned = [
            r["app_id"]
            for r in conn.execute("""
                SELECT s.app_id FROM sites s
                WHERE NOT EXISTS (
                    SELECT 1 FROM persona_sites ps
                    JOIN personas p ON p.id = ps.persona_id
                    WHERE ps.app_id = s.app_id
                      AND p.id NOT IN ('all', 'temp-new', 'unassigned')
                )
                ORDER BY s.name COLLATE NOCASE, s.app_id
            """).fetchall()
        ]
        result = []
        for r in rows:
            d = dict(r)
            d["site_ids"] = _get_site_ids(conn, d["id"])
            result.append(d)
    # Duas visões derivadas (não são linhas no DB; sempre ativas):
    # `all` = todos os sites detectados; `unassigned` = sites sem persona real.
    result.append({
        "id": "all",
        "name": "All",
        "enabled": True,
        "sort_order": 0,
        "site_ids": all_sites,
    })
    result.append({
        "id": "unassigned",
        "name": "No Persona",
        "enabled": True,
        "sort_order": 1,
        "site_ids": unassigned,
    })
    return result


def _export_personas(profiles: bool) -> dict:
    return export_personas(include_profiles=profiles)


def _import_personas(body: PersonasImportIn, aes_key: bytes) -> dict:
    payload: dict = {
        "format": EXPORT_FORMAT,
        "version": EXPORT_VERSION,
        "personas": body.personas,
        "sites": body.sites,
    }
    if body.profiles is not None:
        payload["profiles"] = body.profiles
    try:
        result = import_personas(payload, replace=body.replace, key=aes_key)
    except PersonaError as e:
        raise ApiError(400, e.code, params=e.params) from e
    publish_config()
    result.update(_request_reconcile())
    return {"status": "imported", **result}


def _create_persona(name: str) -> dict:
    name = name.strip()
    if not name:
        raise ApiError(400, "personas.name_empty")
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
    from pwm import config as pwm_config

    pwm_config.PROFILES_DIR.mkdir(parents=True, exist_ok=True)
    (pwm_config.PROFILES_DIR / persona_id).mkdir(exist_ok=True)
    publish_config()
    d = dict(row)
    d["site_ids"] = []
    return d


def _rename_persona(persona_id: str, name: str) -> dict:
    if persona_id in RESERVED_PERSONA_IDS:
        raise ApiError(400, "personas.all_rename")
    name = name.strip()
    if not name:
        raise ApiError(400, "personas.name_empty")
    with get_connection() as conn:
        cur = conn.execute(
            "UPDATE personas SET name = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (name, persona_id),
        )
        if cur.rowcount == 0:
            raise ApiError(
                404, "personas.not_found", params={"id": persona_id}
            )
    publish_config()
    return {"status": "renamed", "id": persona_id, "name": name}


def _delete_persona(persona_id: str, vault_key: bytes) -> dict:
    if persona_id in RESERVED_PERSONA_IDS:
        raise ApiError(400, "personas.all_delete")
    with get_connection() as conn:
        exists = conn.execute(
            "SELECT 1 FROM personas WHERE id = ?", (persona_id,)
        ).fetchone()
    if not exists:
        raise ApiError(404, "personas.not_found", params={"id": persona_id})
    # Antes do DB: falha ao arquivar/mover não apaga a persona pela metade.
    retire_persona_artifacts(persona_id, vault_key=vault_key)
    with get_connection() as conn:
        conn.execute("DELETE FROM personas WHERE id = ?", (persona_id,))
        # Sem isto sobram persona_sites órfãs: a tag de contagem passaria a
        # contar uma persona que já não existe (names vindo de JOIN = vazio).
        conn.execute("DELETE FROM persona_sites WHERE persona_id = ?", (persona_id,))
    publish_config()
    result = _request_reconcile()
    return {"status": "deleted", "id": persona_id, **result}


def _set_persona_sites(persona_id: str, site_ids: list[str]) -> dict:
    if persona_id in RESERVED_PERSONA_IDS:
        raise ApiError(400, "personas.all_sites_managed")
    with get_connection() as conn:
        exists = conn.execute(
            "SELECT id FROM personas WHERE id = ?", (persona_id,)
        ).fetchone()
        if not exists:
            raise ApiError(
                404, "personas.not_found", params={"id": persona_id}
            )
        conn.execute("DELETE FROM persona_sites WHERE persona_id = ?", (persona_id,))
        for app_id in site_ids:
            conn.execute(
                "INSERT OR IGNORE INTO persona_sites (persona_id, app_id) VALUES (?, ?)",
                (persona_id, app_id),
            )
    publish_config()
    result = _request_reconcile()
    return {"status": "saved", "id": persona_id, "count": len(site_ids), **result}


def _toggle_persona(persona_id: str) -> dict:
    if persona_id in RESERVED_PERSONA_IDS:
        raise ApiError(400, "personas.all_not_toggleable")
    with get_connection() as conn:
        cur = conn.execute(
            "UPDATE personas SET enabled = NOT enabled,"
            " updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (persona_id,),
        )
        if cur.rowcount == 0:
            raise ApiError(
                404, "personas.not_found", params={"id": persona_id}
            )
    publish_config()
    result = _request_reconcile()
    return {"status": "toggled", "id": persona_id, **result}


def _enable_all_personas() -> dict:
    with get_connection() as conn:
        cur = conn.execute(
            "UPDATE personas SET enabled = 1, updated_at = CURRENT_TIMESTAMP"
            " WHERE enabled = 0 AND id NOT IN ('all', 'temp-new', 'unassigned')",
        )
        enabled = cur.rowcount
    publish_config()
    result = _request_reconcile()
    return {"status": "enabled_all", "enabled": enabled, **result}


@router.get("", response_model=list[PersonaOut])
async def list_personas(_: bytes = Depends(get_aes_key)):
    """Lista personas com seus site_ids. Requer unlock."""
    return await asyncio.to_thread(_list_personas)


@router.get("/export")
async def export_personas_route(
    profiles: bool = False, _: bytes = Depends(get_aes_key)
):
    """Backup portátil das personas (envelope `pwm-personas` v1).

    `?profiles=true` = backup completo, com vínculos site→perfil
    (estado computado no FS; docs/plans/personas-backup.md).
    """
    payload = await asyncio.to_thread(_export_personas, profiles)
    return JSONResponse(
        payload,
        headers={
            "Content-Disposition": 'attachment; filename="pwm-personas.json"',
        },
    )


@router.post("/import")
async def import_personas_route(
    body: PersonasImportIn, aes_key: bytes = Depends(get_aes_key)
):
    """Importa um backup de personas (merge por id; UI nunca envia replace).

    Vínculos de perfil (`profiles`) são religados apenas quando o dado
    local existe (dir → direto; `.aes` → `decrypt_check` com a chave da
    sessão); sem chave/dados → skip reportado no payload de resposta.
    """
    return await asyncio.to_thread(_import_personas, body, aes_key)


@router.post("", response_model=PersonaOut)
async def create_persona(body: CreatePersonaIn, _: bytes = Depends(get_aes_key)):
    """Cria uma nova persona."""
    return await asyncio.to_thread(_create_persona, body.name)


@router.post("/{persona_id}/rename")
async def rename_persona(persona_id: str, body: RenamePersonaIn, _: bytes = Depends(get_aes_key)):
    """Renomeia uma persona."""
    return await asyncio.to_thread(_rename_persona, persona_id, body.name)


@router.post("/{persona_id}/delete")
async def delete_persona(persona_id: str, aes_key: bytes = Depends(get_aes_key)):
    """Exclui uma persona e suas associações."""
    return await asyncio.to_thread(_delete_persona, persona_id, aes_key)


@router.post("/{persona_id}/sites")
async def set_persona_sites(persona_id: str, body: SetSitesIn, aes_key: bytes = Depends(get_aes_key)):
    """Substitui os sites atribuídos a uma persona."""
    return await asyncio.to_thread(
        _set_persona_sites, persona_id, body.site_ids
    )


@router.post("/{persona_id}/toggle")
async def toggle_persona(persona_id: str, aes_key: bytes = Depends(get_aes_key)):
    """Toggle enabled/disabled. Idempotente. Re-gera config e aplica estado."""
    return await asyncio.to_thread(_toggle_persona, persona_id)


@router.post("/enable-all")
async def enable_all_personas(aes_key: bytes = Depends(get_aes_key)):
    """Ativa TODAS as personas de uma vez (plano §11.3 — aba Segurança).

    "Descriptografar tudo": persona desativada deixa o site inativo e o
    apply SELA o perfil real dele — ativar tudo + reconcile é o
    pré-requisito da troca de senha (tudo vira diretório). Espelha o
    toggle (`UPDATE + publish_config + _request_reconcile`); idempotente,
    `enabled` = personas alteradas (0 na 2ª chamada). A aplicação
    (SSE `/actions/apply`) segue sendo da UI — mesmo contrato do toggle.
    """
    return await asyncio.to_thread(_enable_all_personas)
