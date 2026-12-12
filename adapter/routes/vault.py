"""Wizard de troca de senha — mestra e admin (ciclo v3 + v4).

O manager executa o MESMO `run_password_switch` do CLI por fases
(decrypt → rekey do SQLCipher → reconfirm), com precondições em 409
estruturado (fonte única: `pwm.vault.switch_precondition`), retomada
automática pela fase registrada e SSE para o relatório final.

v4 (docs/plans/vault-n-backup-v4.md): lock de manutenção + marker,
comparação do backup com o estado atual, latest da operação, admin dentro do
lock, sentinel removido antes do rekey, restore/discard/resume.
"""
import asyncio
import base64
import json
import threading
import uuid

import bcrypt
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator

from adapter.dependencies import get_aes_key, get_session_id, get_session_store
from adapter.session_store import SecureSessionStore
from pwm import maintenance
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
    # v3 §3.4: a mestra ANTIGA é provada no POST (sentinel/DB) — prompt de
    # boa prática obrigatório, não basta a sessão destravada.
    old_aes_key_b64: str = Field(..., min_length=44, max_length=64)
    new_aes_key_b64: str = Field(..., min_length=44, max_length=64)
    backup_id: str | None = Field(None, min_length=1, max_length=128)
    operation_id: str | None = Field(None, min_length=1, max_length=64)
    include_admin: bool = False
    current_admin_password: str | None = Field(None, min_length=1, max_length=72)
    new_admin_password: str | None = Field(None, min_length=8, max_length=72)
    acknowledge_unlinked: bool = False
    acknowledged_unlinked_ids: list[str] = Field(default_factory=list)
    resume: bool = False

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


class BackupIdBody(BaseModel):
    backup_id: str = Field(..., min_length=1, max_length=128)


class BackupBody(BaseModel):
    acknowledge_unlinked: bool = False
    acknowledged_unlinked_ids: list[str] = Field(default_factory=list)


class OperationBody(BaseModel):
    operation_id: str = Field(..., min_length=1, max_length=64)


class RestoreBody(OperationBody):
    backup_id: str = Field(..., min_length=1, max_length=128)
    confirm: str = Field(..., min_length=1, max_length=32)


class DiscardBody(OperationBody):
    confirm: str = Field(..., min_length=1, max_length=32)


def _check_admin_password(password: str, hashed: str | None) -> bool:
    """checkpw tolerante: ValueError (senha > 72 B) = não confere."""
    if not hashed:
        return False
    try:
        return bcrypt.checkpw(password.encode(), hashed.encode())
    except ValueError:
        return False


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
    except (ValueError, TypeError, FileNotFoundError, RuntimeError, KeyError, OSError,
            json.JSONDecodeError) as e:
        raise _backup_http_error(e, unknown_status=unknown_status) from e


def _check_unlinked(
    unlinked: list[dict],
    acknowledged: bool,
    acknowledged_ids: list[str] | None,
) -> None:
    """Exige consentimento para o conjunto ATUAL de sites sem persona."""
    if not unlinked:
        return
    if not acknowledged:
        raise HTTPException(
            409,
            {
                "reason": "unlinked_sites_required",
                "hint": (
                    "Há sites sem persona vinculada que não entram no backup. "
                    "Vincule-os ou marque 'Continuar sem vincular'."
                ),
                "unlinked_sites": unlinked,
            },
        )
    if acknowledged_ids:
        current = {str(s.get("app_id")) for s in unlinked}
        if set(acknowledged_ids) != current:
            raise HTTPException(
                409,
                {
                    "reason": "unlinked_sites_changed",
                    "hint": (
                        "A lista de sites sem persona mudou; revise e "
                        "confirme novamente."
                    ),
                    "unlinked_sites": unlinked,
                },
            )


def _maintenance_error(e: Exception) -> HTTPException:
    if isinstance(e, maintenance.MaintenanceBlocked):
        return HTTPException(
            409,
            {"reason": "maintenance_blocked", "hint": e.hint, "state": e.state},
        )
    if isinstance(e, maintenance.MaintenanceLocked):
        return HTTPException(
            409,
            {
                "reason": "maintenance_locked",
                "hint": str(e),
                "state": e.metadata.get("state"),
            },
        )
    return HTTPException(409, {"reason": "maintenance_error", "hint": str(e)})


@router.get("/password-switch/status")
async def password_switch_status(aes_key: bytes = Depends(get_aes_key)):
    """Estado + precondições + remédios para o wizard (pós-unlock; 403 sem chave)."""
    from pwm.vault import (
        latest_backup,
        remediation_state,
        switch_precondition,
        unlinked_sites,
    )

    marker = await asyncio.to_thread(maintenance.status)
    allow_resume = marker.get("state") == "interrupted"
    reason, hint = await asyncio.to_thread(
        switch_precondition, allow_resume=allow_resume
    )
    stage = await asyncio.to_thread(_switch_stage)
    remediation = await asyncio.to_thread(remediation_state)
    try:
        unlinked = await asyncio.to_thread(unlinked_sites)
    except Exception:  # noqa: BLE001 — DB pode estar em transição
        unlinked = []
    return {
        "active": stage is not None,
        "stage": stage,
        "preconditions": {"ok": reason is None, "reason": reason, "hint": hint},
        "remediation": remediation,
        "maintenance": marker,
        "unlinked_sites": unlinked,
        "latest_backup": await asyncio.to_thread(latest_backup),
    }


@router.post("/password-switch/backup")
async def password_switch_backup(
    body: BackupBody | None = None,
    aes_key: bytes = Depends(get_aes_key),
):
    """Saga step 1 (v4): snapshot de personas/sites/scripts + latest."""
    from pwm.vault import backup_personas_scripts, unlinked_sites

    body = body or BackupBody()
    try:
        await asyncio.to_thread(maintenance.guard_mutation)
    except Exception as e:
        raise _maintenance_error(e) from e
    unlinked = await asyncio.to_thread(unlinked_sites)
    _check_unlinked(
        unlinked, body.acknowledge_unlinked, body.acknowledged_unlinked_ids
    )
    operation_id = uuid.uuid4().hex
    try:
        return await asyncio.to_thread(
            backup_personas_scripts,
            operation_id=operation_id,
            acknowledge_unlinked=body.acknowledge_unlinked,
        )
    except Exception as e:
        log.exception("backup pré-troca falhou")
        raise HTTPException(
            500, {"reason": "backup_failed", "hint": str(e)}
        ) from e


@router.post("/password-switch/verify-backup")
async def password_switch_verify_backup(
    body: BackupIdBody,
    aes_key: bytes = Depends(get_aes_key),
):
    """Saga step 2 (v4): integridade + latest + comparação com o estado atual."""
    from pwm.vault import compare_backup_to_current

    try:
        report = await asyncio.to_thread(compare_backup_to_current, body.backup_id)
    except (ValueError, TypeError, FileNotFoundError, RuntimeError, KeyError, OSError,
            json.JSONDecodeError) as e:
        raise _backup_http_error(e, unknown_status=404) from e
    if not report.get("ok"):
        raise HTTPException(
            409,
            {
                "reason": report.get("reason") or "backup_invalid",
                "hint": report.get("hint") or "Backup inválido.",
                **{k: report[k] for k in (
                    "backup_counts", "current_counts", "differences",
                    "unlinked_sites", "latest",
                ) if k in report},
            },
        )
    return report


# ------------------------------------------------ ciclo v3: duas senhas ---
# Senha de ADMINISTRADOR: prova (bcrypt) e troca (re-hash). A prova NÃO
# re-emite sessão — o /auth/login re-emitiria o cookie e mataria a chave
# AES da RAM da sessão atual. A troca de admin NÃO toca no cofre (D-c).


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


def _verify_old_key(old_key: bytes, *, resume: bool) -> None:
    """Prova a mestra antiga/atual: sentinel; se ausente e resume, o DB."""
    from pwm import db
    from pwm.vault import sentinel_exists, verify_sentinel

    if sentinel_exists():
        if not verify_sentinel(old_key):
            raise HTTPException(
                401,
                {
                    "reason": "old_password_incorrect",
                    "hint": "A senha mestra ATUAL não confere com o cofre.",
                },
            )
        return
    if not resume:
        raise HTTPException(
            409,
            {
                "reason": "no_sentinel",
                "hint": "Sentinel ausente; faça unlock para recriá-lo.",
            },
        )
    if not db.key_opens_database(db.derive_db_key(old_key)):
        raise HTTPException(401, _MASTER_INCORRECT)


def _admin_change(body: PasswordSwitchBody) -> bool:
    """Prova/grava a admin dentro do lock; devolve True se mudou."""
    from pwm.config import get_settings, overwrite_admin_hash

    hashed = get_settings().admin_password_hash
    if not hashed:
        if body.include_admin:
            raise HTTPException(409, _ADMIN_HASH_ABSENT)
        return False
    # Compatibilidade: chamadas antigas de master-only sem admin continuam
    # válidas; a UI/CLI v4 sempre enviam a prova e o caminho com admin exige.
    if body.current_admin_password is None and not body.include_admin:
        return False
    if body.current_admin_password is None:
        raise HTTPException(
            401,
            {
                "reason": "admin_password_required",
                "hint": "Informe a senha de administrador atual.",
            },
        )
    if not _check_admin_password(body.current_admin_password, hashed):
        raise HTTPException(401, _ADMIN_INCORRECT)
    if not body.include_admin:
        return False
    if not body.new_admin_password:
        raise HTTPException(400, "Nova senha de administrador ausente.")
    try:
        overwrite_admin_hash(body.new_admin_password)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return True


@router.post("/password-switch")
async def password_switch(
    body: PasswordSwitchBody,
    aes_key: bytes = Depends(get_aes_key),
    store: SecureSessionStore = Depends(get_session_store),
):
    """Executa a troca em fases; SSE `complete`/`error` com o relatório."""
    from pwm.vault import (
        compare_backup_to_current,
        restore_admin_from_backup,
        run_password_switch,
        switch_precondition,
        unlinked_sites,
    )

    marker = await asyncio.to_thread(maintenance.read_marker)
    marker_state = (marker or {}).get("state")
    if marker_state == "failed":
        raise HTTPException(
            409,
            {
                "reason": "maintenance_failed",
                "hint": "Manutenção falhou; restaure ou descarte antes de trocar.",
            },
        )
    db_stage = await asyncio.to_thread(_switch_stage)
    resume = bool(
        body.resume
        or marker_state == "interrupted"
        or db_stage == "reconfirm"
    )
    if marker_state == "active":
        raise HTTPException(
            409, {"reason": "already_running", "hint": "Outra troca está em andamento."}
        )

    if not _switch_lock.acquire(blocking=False):
        raise HTTPException(
            409, {"reason": "already_running", "hint": "Outra troca está em andamento."}
        )
    lock = None
    try:
        operation_id = body.operation_id or uuid.uuid4().hex
        try:
            lock = await asyncio.to_thread(
                maintenance.acquire,
                operation_id=operation_id,
                backup_id=body.backup_id,
                owner="adapter",
            )
        except Exception as e:
            _switch_lock.release()
            raise _maintenance_error(e) from e

        await asyncio.to_thread(
            maintenance.write_marker,
            "active",
            operation_id=operation_id,
            backup_id=body.backup_id,
            phase="prepared",
        )

        admin_changed = False
        try:
            reason, hint = await asyncio.to_thread(
                switch_precondition, allow_resume=resume
            )
            if reason:
                raise HTTPException(409, {"reason": reason, "hint": hint})

            backup = await _verified_backup(body.backup_id, unknown_status=409)
            backup_id = str(backup["backup_id"])
            manifest_operation = backup.get("operation_id")
            if (
                body.operation_id
                and manifest_operation
                and body.operation_id != manifest_operation
            ):
                raise HTTPException(
                    409,
                    {
                        "reason": "backup_not_current",
                        "hint": "O backup pertence a outra operação.",
                    },
                )
            comparison = await asyncio.to_thread(
                compare_backup_to_current,
                backup_id,
                require_latest=not resume,
            )
            if not comparison.get("ok"):
                raise HTTPException(
                    409,
                    {
                        "reason": comparison.get("reason") or "backup_stale",
                        "hint": comparison.get("hint") or "Backup inválido.",
                        **{k: comparison[k] for k in (
                            "backup_counts", "current_counts", "differences",
                            "unlinked_sites", "latest",
                        ) if k in comparison},
                    },
                )
            unlinked = await asyncio.to_thread(unlinked_sites)
            _check_unlinked(
                unlinked,
                body.acknowledge_unlinked,
                body.acknowledged_unlinked_ids,
            )

            old_key = base64.b64decode(body.old_aes_key_b64)
            new_key = base64.b64decode(body.new_aes_key_b64)
            if resume:
                if new_key != old_key:
                    raise HTTPException(
                        400,
                        {
                            "reason": "resume_needs_current_password",
                            "hint": "Na retomada, informe a mestra que abre o banco.",
                        },
                    )
            elif new_key == old_key:
                raise HTTPException(400, "A nova senha é idêntica à atual — nada a fazer.")

            await asyncio.to_thread(_verify_old_key, old_key, resume=resume)

            admin_changed = await asyncio.to_thread(_admin_change, body)
            if admin_changed:
                await asyncio.to_thread(
                    maintenance.write_marker,
                    "active",
                    operation_id=operation_id,
                    backup_id=body.backup_id,
                    phase="admin",
                    admin_changed=True,
                )
                lock.update(phase="admin", admin_changed=True)
        except HTTPException:
            if admin_changed:
                try:
                    await asyncio.to_thread(restore_admin_from_backup, backup_id)
                except Exception:
                    log.exception("rollback do env.bak falhou")
            await asyncio.to_thread(maintenance.clear_marker)
            lock.release()
            raise
        except Exception as e:
            if admin_changed:
                try:
                    await asyncio.to_thread(restore_admin_from_backup, backup_id)
                except Exception:
                    log.exception("rollback do env.bak falhou")
            await asyncio.to_thread(
                maintenance.write_marker,
                "failed",
                operation_id=operation_id,
                backup_id=body.backup_id,
                phase="prepared",
                failure={"phase": "prepared", "error": str(e)},
            )
            lock.release()
            raise _maintenance_error(e) from e

        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue()

        def _run() -> None:
            try:
                with maintenance.internal():
                    result = run_password_switch(
                        old_key, new_key, lock=lock
                    )
                if result.get("complete"):
                    store.wipe()
                    result = {
                        **result,
                        "reauth_required": True,
                        "message": _REAUTH_MESSAGE,
                    }
                    maintenance.clear_marker()
                else:
                    phase_now = lock.metadata.get("phase") or "unknown"
                    if admin_changed:
                        restore_admin_from_backup(backup_id)
                    maintenance.write_marker(
                        "failed",
                        operation_id=operation_id,
                        backup_id=body.backup_id,
                        phase=phase_now,
                        rekey_done=bool(lock.metadata.get("rekey_done")),
                        admin_changed=admin_changed,
                        failure={"phase": phase_now, "error": "incomplete"},
                    )
                result = {**result, "backup": {
                    "backup_id": backup["backup_id"], "dir": backup["dir"],
                }}
                queue.put_nowait(("complete", result))
            except maintenance.MaintenanceCancelled as e:
                maintenance.clear_marker()
                queue.put_nowait(("error", {"error": str(e), "cancelled": True}))
            except Exception as e:
                log.exception("password-switch falhou")
                try:
                    if admin_changed:
                        restore_admin_from_backup(backup_id)
                except Exception:
                    log.exception("rollback do env.bak falhou")
                phase_now = lock.metadata.get("phase") or "unknown"
                maintenance.write_marker(
                    "failed",
                    operation_id=operation_id,
                    backup_id=body.backup_id,
                    phase=phase_now,
                    rekey_done=bool(lock.metadata.get("rekey_done")),
                    admin_changed=admin_changed,
                    failure={"phase": phase_now, "error": str(e)},
                )
                queue.put_nowait(("error", {"error": str(e)}))
            finally:
                lock.release()
                _switch_lock.release()

        loop.run_in_executor(None, _run)

        async def event_generator():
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
    except Exception:
        # Caminhos que falharam antes do executor: os blocos internos podem
        # já ter liberado; release é idempotente via try/except.
        if lock is not None:
            try:
                lock.release()
            except Exception as e:  # noqa: BLE001 — fd já fechado
                log.debug("release duplo do lock: %s", e)
        try:
            _switch_lock.release()
        except RuntimeError:
            pass
        raise


@router.post("/password-switch/cancel")
async def password_switch_cancel(
    body: OperationBody,
    session_id: str = Depends(get_session_id),
) -> dict:
    ok = await asyncio.to_thread(maintenance.request_cancel, body.operation_id)
    if not ok:
        raise HTTPException(
            409, {"reason": "not_running", "hint": "Manutenção não está ativa."}
        )
    return {"status": "cancel_requested"}


@router.post("/password-switch/resume")
async def password_switch_resume(
    body: OperationBody,
    aes_key: bytes = Depends(get_aes_key),
) -> dict:
    """Recria o sentinel com a mestra que abre o DB e conclui a retomada."""
    from pwm import db
    from pwm.vault import (
        clear_vault_state,
        create_sentinel,
        sentinel_exists,
        verify_sentinel,
    )

    marker = await asyncio.to_thread(maintenance.read_marker)
    if not marker or marker.get("state") != "interrupted":
        raise HTTPException(
            409, {"reason": "not_interrupted", "hint": "Nada para retomar."}
        )
    if marker.get("operation_id") != body.operation_id:
        raise HTTPException(
            409, {"reason": "operation_mismatch", "hint": "Operação diferente."}
        )
    if not db.key_opens_database(db.derive_db_key(aes_key)):
        raise HTTPException(401, _MASTER_INCORRECT)
    lock = None
    try:
        lock = await asyncio.to_thread(
            maintenance.acquire,
            operation_id=body.operation_id,
            backup_id=marker.get("backup_id"),
            owner="adapter",
        )
        marker_backup = marker.get("backup_id")
        with maintenance.internal():
            if marker.get("admin_changed") and marker_backup:
                from pwm.vault import restore_admin_from_backup

                await asyncio.to_thread(
                    restore_admin_from_backup, str(marker_backup)
                )
            if not sentinel_exists() or not verify_sentinel(aes_key):
                await asyncio.to_thread(create_sentinel, aes_key)
            await asyncio.to_thread(clear_vault_state)
        await asyncio.to_thread(maintenance.clear_marker)
        return {"status": "resumed"}
    except Exception as e:
        raise _maintenance_error(e) from e
    finally:
        if lock is not None:
            lock.release()


@router.get("/password-switch/restore/preview")
async def password_switch_restore_preview(
    aes_key: bytes = Depends(get_aes_key),
) -> dict:
    from pwm.vault import compare_backup_to_current

    marker = await asyncio.to_thread(maintenance.read_marker)
    if not marker or marker.get("state") != "failed":
        raise HTTPException(
            409, {"reason": "not_failed", "hint": "Não há falha para restaurar."}
        )
    backup_id = marker.get("backup_id")
    if not backup_id:
        raise HTTPException(409, {"reason": "backup_unknown", "hint": "Marker sem backup."})
    try:
        report = await asyncio.to_thread(
            compare_backup_to_current, backup_id, require_latest=False
        )
    except (ValueError, TypeError, FileNotFoundError, RuntimeError, KeyError, OSError,
            json.JSONDecodeError) as e:
        raise _backup_http_error(e, unknown_status=404) from e
    return {
        "operation_id": marker.get("operation_id"),
        "backup_id": backup_id,
        **report,
    }


@router.post("/password-switch/restore")
async def password_switch_restore(
    body: RestoreBody,
    aes_key: bytes = Depends(get_aes_key),
) -> dict:
    from pwm.vault import (
        clear_vault_state,
        create_sentinel,
        restore_pre_switch_backup,
        sentinel_exists,
        verify_sentinel,
    )

    if body.confirm != "RESTAURAR":
        raise HTTPException(400, "Digite RESTAURAR para confirmar.")
    marker = await asyncio.to_thread(maintenance.read_marker)
    if not marker or marker.get("state") != "failed":
        raise HTTPException(409, {"reason": "not_failed", "hint": "Nada para restaurar."})
    if marker.get("operation_id") != body.operation_id:
        raise HTTPException(409, {"reason": "operation_mismatch", "hint": "Operação diferente."})
    if marker.get("backup_id") != body.backup_id:
        raise HTTPException(409, {"reason": "backup_mismatch", "hint": "Backup diferente."})
    lock = None
    try:
        lock = await asyncio.to_thread(
            maintenance.acquire,
            operation_id=body.operation_id,
            backup_id=body.backup_id,
            owner="adapter",
        )
        with maintenance.internal():
            result = await asyncio.to_thread(
                restore_pre_switch_backup, body.backup_id, key=aes_key
            )
            if not sentinel_exists() or not verify_sentinel(aes_key):
                await asyncio.to_thread(create_sentinel, aes_key)
            await asyncio.to_thread(clear_vault_state)
        await asyncio.to_thread(maintenance.clear_marker)
        return {"status": "restored", **result}
    except Exception as e:
        raise _maintenance_error(e) from e
    finally:
        if lock is not None:
            lock.release()


@router.post("/password-switch/discard")
async def password_switch_discard(
    body: DiscardBody,
    session_id: str = Depends(get_session_id),
) -> dict:
    if body.confirm != "DESCARTAR":
        raise HTTPException(400, "Digite DESCARTAR para confirmar.")
    marker = await asyncio.to_thread(maintenance.read_marker)
    if not marker or marker.get("state") not in ("failed", "interrupted"):
        raise HTTPException(409, {"reason": "nothing_to_discard", "hint": "Nada para descartar."})
    if marker.get("operation_id") != body.operation_id:
        raise HTTPException(409, {"reason": "operation_mismatch", "hint": "Operação diferente."})
    lock = None
    try:
        lock = await asyncio.to_thread(
            maintenance.acquire,
            operation_id=body.operation_id,
            backup_id=marker.get("backup_id"),
            owner="adapter",
        )
        from pwm.vault import clear_vault_state

        with maintenance.internal():
            try:
                await asyncio.to_thread(clear_vault_state)
            except Exception:  # noqa: BLE001 — DB pode estar locked/ausente
                log.debug("discard sem DB: estado do cofre não foi limpo")
            await asyncio.to_thread(maintenance.clear_marker)
        return {"status": "discarded"}
    except Exception as e:
        raise _maintenance_error(e) from e
    finally:
        if lock is not None:
            lock.release()
