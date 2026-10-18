"""Wizard de troca de senha mestra (web-first-run Fase D — v1 §4.5/D5).

O manager executa o MESMO `run_password_switch` do CLI por fases
(decrypt → rekey do SQLCipher → reconfirm → reencrypt), com precondições
em 409 estruturado (fonte única: `pwm.vault.switch_precondition`),
retomada automática pela fase registrada e SSE para o relatório final.
Saga do plano change-master-password-cycle: step 1 backup de personas+
scripts → step 2 verificação (sha256) → step 3 troca — o POST exige o
`backup_id` verificado (guard server-side sem estado de saga no backend).
Zero-knowledge intacto: a chave NOVA vem derivada no browser (PBKDF2),
nunca a senha em claro.
"""
import asyncio
import base64
import json
import threading

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator

from adapter.dependencies import get_aes_key, get_session_id, get_session_store
from adapter.session_store import SecureSessionStore
from pwm.logging_config import get_logger

log = get_logger("vault-route")

router = APIRouter(prefix="/api/vault", tags=["vault"])

# Uma troca por vez: a fase é estado global do cofre (runtime_state).
_switch_lock = threading.Lock()

_REAUTH_MESSAGE = (
    "Senha mestre alterada — entre de novo para uma nova sessão "
    "(a sessão anterior guarda a chave antiga)."
)


class PasswordSwitchBody(BaseModel):
    new_aes_key_b64: str = Field(..., min_length=44, max_length=64)
    # Saga step 1+2 (plano change-master-password-cycle §4): obrigatório —
    # ausente/vazio → 409 `backup_required` (contrato, não 422).
    backup_id: str | None = Field(None, min_length=1, max_length=128)

    @field_validator("new_aes_key_b64")
    @classmethod
    def validate_key(cls, v: str) -> str:
        try:
            key = base64.b64decode(v, validate=True)
        except Exception as e:
            raise ValueError("Chave AES inválida: deve ser base64 de 32 bytes") from e
        if len(key) != 32:
            raise ValueError("Chave AES inválida: deve ser base64 de 32 bytes")
        return v


class BackupIdBody(BaseModel):
    backup_id: str = Field(..., min_length=1, max_length=128)


def _backup_http_error(e: Exception, *, unknown_status: int) -> HTTPException:
    """Mapeia falhas do backup pré-troca em 409/404 estruturados."""
    if isinstance(e, ValueError):
        return HTTPException(
            400, {"reason": "backup_invalid", "hint": "backup_id malformado."}
        )
    if isinstance(e, FileNotFoundError):
        return HTTPException(
            unknown_status,
            {"reason": "backup_unknown", "hint": "Crie o backup (step 1) e verifique (step 2)."},
        )
    hint = "Refaça o backup (step 1) e verifique (step 2) antes de trocar."
    if isinstance(e, json.JSONDecodeError):
        hint = "Backup ilegível (JSON corrompido) — refaça o backup (step 1)."
    return HTTPException(409, {"reason": "backup_corrupt", "hint": hint})


def _switch_stage() -> str | None:
    from pwm.vault import read_vault_state

    try:
        state = read_vault_state() or {}
    except Exception:  # noqa: BLE001
        return None
    if state.get("mode") == "password_switch":
        return state.get("stage")
    return None


async def _verified_backup(backup_id: str | None, *, unknown_status: int) -> dict:
    """Prova o backup pré-troca (409 `backup_required` quando ausente)."""
    from pwm.vault import verify_pre_switch_backup

    if not backup_id:
        raise HTTPException(
            409,
            {
                "reason": "backup_required",
                "hint": "Crie o backup de personas e scripts (step 1) e "
                "verifique-o (step 2) antes de trocar a senha.",
            },
        )
    try:
        return await asyncio.to_thread(verify_pre_switch_backup, backup_id)
    except (ValueError, FileNotFoundError, RuntimeError, KeyError, OSError,
            json.JSONDecodeError) as e:
        raise _backup_http_error(e, unknown_status=unknown_status) from e


@router.get("/password-switch/status")
async def password_switch_status(aes_key: bytes = Depends(get_aes_key)):
    """Estado + precondições para o wizard (pós-unlock; 403 sem chave)."""
    from pwm.vault import switch_precondition

    reason, hint = await asyncio.to_thread(switch_precondition)
    stage = await asyncio.to_thread(_switch_stage)
    return {
        "active": stage is not None,
        "stage": stage,
        "preconditions": {"ok": reason is None, "reason": reason, "hint": hint},
    }


@router.post("/password-switch/backup")
async def password_switch_backup(aes_key: bytes = Depends(get_aes_key)):
    """Saga step 1 (D5): backup de personas+scripts (plaintext por contrato)."""
    from pwm.vault import backup_personas_scripts

    return await asyncio.to_thread(backup_personas_scripts)


@router.post("/password-switch/verify-backup")
async def password_switch_verify_backup(
    body: BackupIdBody,
    aes_key: bytes = Depends(get_aes_key),
):
    """Saga step 2: prova de integridade do backup (sha256 + parse)."""
    return await _verified_backup(body.backup_id, unknown_status=404)


@router.post("/password-switch")
async def password_switch(
    body: PasswordSwitchBody,
    aes_key: bytes = Depends(get_aes_key),
    session_id: str = Depends(get_session_id),
    store: SecureSessionStore = Depends(get_session_store),
):
    """Executa a troca em fases; SSE `complete`/`error` com o relatório."""
    from pwm.vault import run_password_switch, switch_precondition, verify_sentinel

    reason, hint = await asyncio.to_thread(switch_precondition)
    if reason:
        raise HTTPException(409, {"reason": reason, "hint": hint})

    backup = await _verified_backup(body.backup_id, unknown_status=409)

    new_key = base64.b64decode(body.new_aes_key_b64)
    stage = await asyncio.to_thread(_switch_stage)

    if stage == "reconfirm":
        # Retomada pós-reconfirm (ciclo v2: fase final — sentinela e DB já
        # estão na chave NOVA); a sessão precisa tê-la provado no unlock
        # (CLI: mesma lógica de fase).
        if new_key != aes_key:
            raise HTTPException(
                400,
                {
                    "reason": "resume_needs_current_password",
                    "hint": "A troca já passou da troca de sentinela — informe "
                    "a senha ATUAL (a nova já está aplicada).",
                },
            )
        if not await asyncio.to_thread(verify_sentinel, aes_key):
            raise HTTPException(
                401,
                {
                    "reason": "stale_session",
                    "hint": "Entre de novo para provar a senha atual.",
                },
            )
        run_args = (aes_key, aes_key)
    else:
        if new_key == aes_key:
            raise HTTPException(400, "A nova senha é idêntica à atual — nada a fazer.")
        if not await asyncio.to_thread(verify_sentinel, aes_key):
            raise HTTPException(
                401,
                {
                    "reason": "stale_session",
                    "hint": "A sessão não corresponde à senha do cofre — "
                    "desbloqueie de novo.",
                },
            )
        run_args = (aes_key, new_key)

    if not _switch_lock.acquire(blocking=False):
        raise HTTPException(
            409, {"reason": "already_running", "hint": "Outra troca está em andamento."}
        )

    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()

    def _run() -> None:
        try:
            result = run_password_switch(*run_args)
            if result.get("complete"):
                # A sessão guarda a chave ANTIGA: wipe força novo login/unlock
                # (o warmup do próximo unlock re-derivou a db_key nova).
                store.wipe(session_id)
                result = {
                    **result,
                    "reauth_required": True,
                    "message": _REAUTH_MESSAGE,
                }
            result = {**result, "backup": {
                "backup_id": backup["backup_id"], "dir": backup["dir"],
            }}
            queue.put_nowait(("complete", result))
        except Exception as e:  # falha vira evento, não conexão morta
            log.exception("password-switch falhou")
            queue.put_nowait(("error", {"error": str(e)}))
        finally:
            _switch_lock.release()

    try:
        loop.run_in_executor(None, _run)
    except Exception:
        _switch_lock.release()
        raise

    async def event_generator():
        # Fases ao vivo (plano change-master-password-cycle §10): a cada
        # heartbeat o estágio registrado em runtime_state é observado; mudou
        # → evento `stage` (UI mostra "criando banco cifrado…", "sentinela…").
        last_stage = None
        while True:
            try:
                event_type, data = await asyncio.wait_for(queue.get(), timeout=0.5)
                yield f"event: {event_type}\ndata: {json.dumps(data)}\n\n"
                if event_type in ("complete", "error"):
                    break
            except TimeoutError:
                yield ": heartbeat\n\n"
                stage = await asyncio.to_thread(_switch_stage)
                if stage and stage != last_stage:
                    last_stage = stage
                    yield f"event: stage\ndata: {json.dumps({'stage': stage})}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
