"""Wizard de troca de senha — mestra e admin (ciclo v3, plano
change-master-password-cycle-v2). O manager executa o MESMO
`run_password_switch` do CLI por fases (decrypt → rekey do SQLCipher →
reconfirm), com precondições em 409 estruturado (fonte única:
`pwm.vault.switch_precondition`), retomada automática pela fase
registrada e SSE para o relatório final. Saga: step 1 backup de personas+
scripts → step 2 verificação (sha256) → step 3 troca — o POST exige o
`backup_id` verificado (guard server-side sem estado de saga no backend).
Zero-knowledge intacto: as chaves (velha e nova) vêm derivadas no browser
(PBKDF2), nunca as senhas em claro — exceto a senha de ADMINISTRADOR, que
por design vive em bcrypt server-side (mesma exposição do /auth/login).
A senha mestra ANTIGA é provada no POST via sentinel (prompt de boa
prática, §3.4 do plano v3).
"""
import asyncio
import base64
import json
import threading

import bcrypt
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

_ADMIN_HASH_ABSENT = {
    "reason": "admin_hash_absent",
    "hint": "Nenhuma senha de administrador está configurada nesta instalação.",
}

_ADMIN_INCORRECT = {
    "reason": "admin_password_incorrect",
    "hint": "Senha de administrador incorreta.",
}

_MASTER_INCORRECT = {
    "reason": "master_password_incorrect",
    "hint": "Senha mestra incorreta.",
}


def _validate_aes_key_b64(v: str) -> str:
    try:
        key = base64.b64decode(v, validate=True)
    except Exception as e:
        raise ValueError("Chave AES inválida: deve ser base64 de 32 bytes") from e
    if len(key) != 32:
        raise ValueError("Chave AES inválida: deve ser base64 de 32 bytes")
    return v


class PasswordSwitchBody(BaseModel):
    # v3 §3.4: a mestra ANTIGA é provada no POST (sentinel) — prompt de
    # boa prática obrigatório, não basta a sessão destravada.
    old_aes_key_b64: str = Field(..., min_length=44, max_length=64)
    new_aes_key_b64: str = Field(..., min_length=44, max_length=64)
    # Saga step 1+2 (plano change-master-password-cycle §4): obrigatório —
    # ausente/vazio → 409 `backup_required` (contrato, não 422).
    backup_id: str | None = Field(None, min_length=1, max_length=128)

    @field_validator("old_aes_key_b64", "new_aes_key_b64")
    @classmethod
    def validate_key(cls, v: str) -> str:
        return _validate_aes_key_b64(v)


class MasterVerifyBody(BaseModel):
    aes_key_b64: str = Field(..., min_length=44, max_length=64)

    @field_validator("aes_key_b64")
    @classmethod
    def validate_key(cls, v: str) -> str:
        return _validate_aes_key_b64(v)


class AdminVerifyBody(BaseModel):
    # Verificação de senha EXISTENTE: sem piso de força (o que vale é o
    # bcrypt); teto 72 chars evita ValueError do checkpw (teto bcrypt).
    admin_password: str = Field(..., min_length=1, max_length=72)


class AdminPasswordBody(BaseModel):
    # Piso/teto do setup (§9 do plano v3): medidor de força roda no cliente;
    # servidor só impõe o piso do onboarding + teto bcrypt (72 B).
    current_admin_password: str = Field(..., min_length=1, max_length=72)
    new_admin_password: str = Field(..., min_length=8, max_length=72)


def _check_admin_password(password: str, hashed: str | None) -> bool:
    """checkpw tolerante: ValueError (senha > 72 B) = não confere."""
    if not hashed:
        return False
    try:
        return bcrypt.checkpw(password.encode(), hashed.encode())
    except ValueError:
        return False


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
    """Estado + precondições + remédios para o wizard (pós-unlock; 403 sem chave)."""
    from pwm.vault import remediation_state, switch_precondition

    reason, hint = await asyncio.to_thread(switch_precondition)
    stage = await asyncio.to_thread(_switch_stage)
    remediation = await asyncio.to_thread(remediation_state)
    return {
        "active": stage is not None,
        "stage": stage,
        "preconditions": {"ok": reason is None, "reason": reason, "hint": hint},
        # plano §11.2: quais botões de remediação a UI deve habilitar
        "remediation": remediation,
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


# ------------------------------------------------ ciclo v3: duas senhas ---
# Senha de ADMINISTRADOR: prova (bcrypt) e troca (re-hash). A prova NÃO
# re-emite sessão — o /auth/login re-emitiria o cookie e mataria a chave
# AES da RAM da sessão atual. A troca de admin NÃO toca no cofre (D-c):
# sem saga/backup, sem guard de perfis.


@router.post("/password-switch/verify-admin")
async def password_switch_verify_admin(
    body: AdminVerifyBody,
    session_id: str = Depends(get_session_id),
) -> dict:
    """Prova da senha de administrador ATUAL (v3 §3.1) → {ok: true} | 401."""
    from pwm.config import get_settings

    hashed = get_settings().admin_password_hash
    if not hashed:
        raise HTTPException(409, _ADMIN_HASH_ABSENT)
    if not await asyncio.to_thread(
        _check_admin_password, body.admin_password, hashed
    ):
        raise HTTPException(401, _ADMIN_INCORRECT)
    return {"ok": True}


@router.post("/password-switch/verify-master")
async def password_switch_verify_master(
    body: MasterVerifyBody,
    session_id: str = Depends(get_session_id),
) -> dict:
    """Prova da senha mestra ATUAL via sentinel (v3 §3.2) → {ok: true} | 401."""
    from pwm.vault import verify_sentinel

    key = base64.b64decode(body.aes_key_b64)
    if not await asyncio.to_thread(verify_sentinel, key):
        raise HTTPException(401, _MASTER_INCORRECT)
    return {"ok": True}


@router.post("/admin-password")
async def admin_password_change(
    body: AdminPasswordBody,
    session_id: str = Depends(get_session_id),
) -> dict:
    """Troca a senha de administrador (v3 §3.3): prova da ATUAL (bcrypt) →
    re-hash da nova no ENV_FILE (0600). Instantânea — sem saga (D-c).
    Sessões JWT existentes não são invalidadas."""
    from pwm.config import get_settings, overwrite_admin_hash

    hashed = get_settings().admin_password_hash
    if not hashed:
        raise HTTPException(409, _ADMIN_HASH_ABSENT)
    if not await asyncio.to_thread(
        _check_admin_password, body.current_admin_password, hashed
    ):
        raise HTTPException(401, _ADMIN_INCORRECT)
    try:
        await asyncio.to_thread(overwrite_admin_hash, body.new_admin_password)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    log.info("senha de administrador trocada (ciclo v3)")
    return {"status": "ok"}


@router.post("/password-switch")
async def password_switch(
    body: PasswordSwitchBody,
    aes_key: bytes = Depends(get_aes_key),
    store: SecureSessionStore = Depends(get_session_store),
):
    """Executa a troca em fases; SSE `complete`/`error` com o relatório."""
    from pwm.vault import run_password_switch, switch_precondition, verify_sentinel

    reason, hint = await asyncio.to_thread(switch_precondition)
    if reason:
        raise HTTPException(409, {"reason": reason, "hint": hint})

    backup = await _verified_backup(body.backup_id, unknown_status=409)

    old_key = base64.b64decode(body.old_aes_key_b64)
    new_key = base64.b64decode(body.new_aes_key_b64)
    stage = await asyncio.to_thread(_switch_stage)

    # v3 §3.4: a prova da senha ATUAL vem do POST (o cliente re-deriva da
    # senha digitada no wizard) — sentinel arbitra; a sessão destravada
    # (get_aes_key) segue como gate de postura, não como prova.
    if not await asyncio.to_thread(verify_sentinel, old_key):
        raise HTTPException(
            401,
            {
                "reason": "old_password_incorrect",
                "hint": "A senha mestra ATUAL não confere com o cofre.",
            },
        )

    if stage == "reconfirm":
        # Retomada pós-reconfirm (ciclo v2: fase final — sentinela e DB já
        # estão na chave NOVA); o old_key postado acabou de prová-la.
        if new_key != old_key:
            raise HTTPException(
                400,
                {
                    "reason": "resume_needs_current_password",
                    "hint": "A troca já passou da troca de sentinela — informe "
                    "a senha ATUAL (a nova já está aplicada).",
                },
            )
    else:
        if new_key == old_key:
            raise HTTPException(400, "A nova senha é idêntica à atual — nada a fazer.")
    run_args = (old_key, new_key)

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
                # TODAS as sessões guardam a chave ANTIGA: wipe total força
                # novo login/unlock (o warmup do próximo unlock re-deriva a
                # db_key nova). Uma aba esquecida não pode continuar válida.
                store.wipe()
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
