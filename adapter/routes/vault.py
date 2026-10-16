"""Wizard de troca de senha mestra (web-first-run Fase D — v1 §4.5/D5).

O manager executa o MESMO `run_password_switch` do CLI por fases
(decrypt → rekey do SQLCipher → reconfirm → reencrypt), com precondições
em 409 estruturado, retomada automática pela fase registrada e SSE para o
relatório final. Zero-knowledge intacto: a chave NOVA vem derivada no
browser (PBKDF2), nunca a senha em claro.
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


def _preconditions() -> tuple[str | None, str | None]:
    """Primeira precondição que impede a troca: (reason, hint); (None, None) = ok."""
    from pwm import effective, meta, profiles_io
    from pwm.vault import read_vault_state, sentinel_exists

    if profiles_io.running_profile_dirs():
        return (
            "profiles_in_use",
            "Feche os apps (PWAs/Firefox) que estão usando perfis e tente de novo.",
        )
    if effective.reconcile_pending() or effective.get_pending():
        return (
            "pending",
            "Rode 'pwm sync' e garanta que 'pwm pending' esteja vazio antes da troca.",
        )
    if not sentinel_exists():
        return (
            "no_sentinel",
            (
                "O cofre nunca foi confirmado nesta instalação — desbloqueie "
                "na tela de unlock."
            ),
        )
    try:
        state = read_vault_state() or {}
    except Exception:  # noqa: BLE001 — DB cifrado sem chave na RAM: sem fase
        state = {}
    if state.get("mode") == "db_migration":
        return ("db_migration", "Migração do cofre em andamento — conclua-a antes.")
    if meta.conflicts():
        return (
            "meta_conflict",
            (
                "Plaintext e .aes dos metadados coexistem — desbloqueie o cofre "
                "para resolver."
            ),
        )
    return None, None


def _switch_stage() -> str | None:
    from pwm.vault import read_vault_state

    try:
        state = read_vault_state() or {}
    except Exception:  # noqa: BLE001
        return None
    if state.get("mode") == "password_switch":
        return state.get("stage")
    return None


@router.get("/password-switch/status")
async def password_switch_status(aes_key: bytes = Depends(get_aes_key)):
    """Estado + precondições para o wizard (pós-unlock; 403 sem chave)."""
    reason, hint = await asyncio.to_thread(_preconditions)
    stage = await asyncio.to_thread(_switch_stage)
    return {
        "active": stage is not None,
        "stage": stage,
        "preconditions": {"ok": reason is None, "reason": reason, "hint": hint},
    }


@router.post("/password-switch")
async def password_switch(
    body: PasswordSwitchBody,
    aes_key: bytes = Depends(get_aes_key),
    session_id: str = Depends(get_session_id),
    store: SecureSessionStore = Depends(get_session_store),
):
    """Executa a troca em fases; SSE `complete`/`error` com o relatório."""
    from pwm.vault import run_password_switch, verify_sentinel

    reason, hint = await asyncio.to_thread(_preconditions)
    if reason:
        raise HTTPException(409, {"reason": reason, "hint": hint})

    new_key = base64.b64decode(body.new_aes_key_b64)
    stage = await asyncio.to_thread(_switch_stage)

    if stage == "reencrypt":
        # Retomada pós-reconfirm: sentinela e DB já estão na chave NOVA; a
        # sessão precisa tê-la provado no unlock (CLI: mesma lógica de fase).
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
        while True:
            try:
                event_type, data = await asyncio.wait_for(queue.get(), timeout=0.5)
                yield f"event: {event_type}\ndata: {json.dumps(data)}\n\n"
                if event_type in ("complete", "error"):
                    break
            except TimeoutError:
                yield ": heartbeat\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
