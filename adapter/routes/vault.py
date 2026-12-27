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
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator

from adapter.dependencies import get_aes_key, get_session_id, get_session_store
from adapter.errors import ApiError
from adapter.session_store import SecureSessionStore
from pwm import maintenance
from pwm.i18n import resolve_lang, tr
from pwm.logging_config import get_logger

log = get_logger("vault-route")

router = APIRouter(prefix="/api/vault", tags=["vault"])

# Uma troca por vez: a fase é estado global do cofre (runtime_state).
_switch_lock = threading.Lock()

# Códigos/hints usados pelo wizard; mensagens vivem em pwm/locales.
_REASON_CODES = {
    "backup_stale": "vault.backup_stale",
    "backup_not_current": "vault.backup_not_current",
    "backup_invalid": "vault.backup_invalid",
    "unlinked_sites_required": "vault.unlinked_sites_required",
    "unlinked_sites_changed": "vault.unlinked_sites_changed",
}


def _reason_code(reason: str | None) -> str:
    return _REASON_CODES.get(reason or "", "vault.precondition_failed")


def _reason_hint_code(reason: str | None) -> str:
    if not reason:
        return "vault.precondition_failed.hint"
    if reason in _REASON_CODES:
        return f"{_REASON_CODES[reason]}.hint"
    return f"vault.precondition.{reason}.hint"


def _validate_aes_key_b64(v: str) -> str:
    try:
        key = base64.b64decode(v, validate=True)
    except Exception as e:
        raise ValueError("Invalid AES key: must be base64 of 32 bytes") from e
    if len(key) != 32:
        raise ValueError("Invalid AES key: must be base64 of 32 bytes")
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


def _password_value_error(e: ValueError) -> ApiError:
    if "72 bytes" in str(e):
        return ApiError(400, "vault.admin_password_too_long")
    return ApiError(400, "vault.admin_password_invalid")


def _backup_http_error(e: Exception, *, unknown_status: int) -> ApiError:
    """Mapeia falhas do backup pré-troca em 409/404 estruturados."""
    if isinstance(e, ValueError):
        return ApiError(
            400,
            "vault.backup_invalid",
            reason="backup_invalid",
            hint_code="vault.backup_invalid.hint",
        )
    if isinstance(e, FileNotFoundError):
        return ApiError(
            unknown_status,
            "vault.backup_unknown",
            reason="backup_unknown",
            hint_code="vault.backup_unknown.hint",
        )
    hint = "vault.backup_corrupt.json.hint" if isinstance(
        e, json.JSONDecodeError
    ) else "vault.backup_corrupt.hint"
    return ApiError(
        409,
        "vault.backup_corrupt",
        reason="backup_corrupt",
        hint_code=hint,
    )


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
        raise ApiError(
            409,
            "vault.backup_required",
            reason="backup_required",
            hint_code="vault.backup_required.hint",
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
        raise ApiError(
            409,
            "vault.unlinked_sites_required",
            reason="unlinked_sites_required",
            hint_code="vault.unlinked_sites_required.hint",
            unlinked_sites=unlinked,
        )
    if acknowledged_ids:
        current = {str(s.get("app_id")) for s in unlinked}
        if set(acknowledged_ids) != current:
            raise ApiError(
                409,
                "vault.unlinked_sites_changed",
                reason="unlinked_sites_changed",
                hint_code="vault.unlinked_sites_changed.hint",
                unlinked_sites=unlinked,
            )


def _maintenance_error(e: Exception) -> ApiError:
    if isinstance(e, maintenance.MaintenanceBlocked):
        return ApiError(
            409,
            "vault.maintenance_blocked",
            reason="maintenance_blocked",
            state=e.state,
            hint_code="vault.maintenance_blocked.hint",
        )
    if isinstance(e, maintenance.MaintenanceLocked):
        return ApiError(
            409,
            "vault.maintenance_locked",
            reason="maintenance_locked",
            state=e.metadata.get("state"),
            hint_code="vault.maintenance_locked.hint",
        )
    return ApiError(
        409,
        "vault.maintenance_error",
        reason="maintenance_error",
        hint_code="vault.maintenance_error.hint",
    )


@router.get("/password-switch/status")
async def password_switch_status(
    request: Request,
    aes_key: bytes = Depends(get_aes_key),
):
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
    lang = resolve_lang(request.headers.get("accept-language"))
    localized_hint = tr(_reason_hint_code(reason), lang) if reason else ""
    return {
        "active": stage is not None,
        "stage": stage,
        "preconditions": {
            "ok": reason is None,
            "reason": reason,
            "hint": localized_hint or hint,
        },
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
        log.exception("pre-switch backup failed")
        raise ApiError(
            500,
            "vault.backup_failed",
            reason="backup_failed",
            hint_code="vault.backup_failed.hint",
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
        reason = report.get("reason") or "backup_invalid"
        raise ApiError(
            409,
            _reason_code(reason),
            reason=reason,
            hint_code=_reason_hint_code(reason),
            **{k: report[k] for k in (
                "backup_counts", "current_counts", "differences",
                "unlinked_sites", "latest",
            ) if k in report},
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
        raise ApiError(
                409,
                "vault.admin_hash_absent",
                reason="admin_hash_absent",
            )
    if not await asyncio.to_thread(
        _check_admin_password, body.admin_password, hashed
    ):
        raise ApiError(
                401,
                "vault.admin_password_incorrect",
                reason="admin_password_incorrect",
            )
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
        raise ApiError(
                401,
                "vault.master_password_incorrect",
                reason="master_password_incorrect",
            )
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
        raise ApiError(
                409,
                "vault.admin_hash_absent",
                reason="admin_hash_absent",
            )
    if not await asyncio.to_thread(
        _check_admin_password, body.current_admin_password, hashed
    ):
        raise ApiError(
                401,
                "vault.admin_password_incorrect",
                reason="admin_password_incorrect",
            )
    try:
        await asyncio.to_thread(overwrite_admin_hash, body.new_admin_password)
    except ValueError as e:
        raise _password_value_error(e) from e
    log.info("administrator password changed (v3 cycle)")
    return {"status": "ok"}


def _verify_old_key(old_key: bytes, *, resume: bool) -> None:
    """Prova a mestra antiga/atual: sentinel; se ausente e resume, o DB."""
    from pwm import db
    from pwm.vault import sentinel_exists, verify_sentinel

    if sentinel_exists():
        if not verify_sentinel(old_key):
            raise ApiError(
                401,
                "vault.old_password_incorrect",
                reason="old_password_incorrect",
                hint_code="vault.old_password_incorrect.hint",
            )
        return
    if not resume:
        raise ApiError(
            409,
            "vault.no_sentinel",
            reason="no_sentinel",
            hint_code="vault.no_sentinel.hint",
        )
    if not db.key_opens_database(db.derive_db_key(old_key)):
        raise ApiError(
                401,
                "vault.master_password_incorrect",
                reason="master_password_incorrect",
            )


def _admin_change(body: PasswordSwitchBody) -> bool:
    """Prova/grava a admin dentro do lock; devolve True se mudou."""
    from pwm.config import get_settings, overwrite_admin_hash

    hashed = get_settings().admin_password_hash
    if not hashed:
        if body.include_admin:
            raise ApiError(
                409,
                "vault.admin_hash_absent",
                reason="admin_hash_absent",
            )
        return False
    # Compatibilidade: chamadas antigas de master-only sem admin continuam
    # válidas; a UI/CLI v4 sempre enviam a prova e o caminho com admin exige.
    if body.current_admin_password is None and not body.include_admin:
        return False
    if body.current_admin_password is None:
        raise ApiError(
            401,
            "vault.admin_password_required",
            reason="admin_password_required",
            hint_code="vault.admin_password_required.hint",
        )
    if not _check_admin_password(body.current_admin_password, hashed):
        raise ApiError(
                401,
                "vault.admin_password_incorrect",
                reason="admin_password_incorrect",
            )
    if not body.include_admin:
        return False
    if not body.new_admin_password:
        raise ApiError(400, "vault.new_admin_password_missing")
    try:
        overwrite_admin_hash(body.new_admin_password)
    except ValueError as e:
        raise _password_value_error(e) from e
    return True


@router.post("/password-switch")
async def password_switch(
    body: PasswordSwitchBody,
    request: Request,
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

    lang = resolve_lang(request.headers.get("accept-language"))
    marker = await asyncio.to_thread(maintenance.read_marker)
    marker_state = (marker or {}).get("state")
    if marker_state == "failed":
        raise ApiError(
            409,
            "vault.maintenance_failed",
            reason="maintenance_failed",
            hint_code="vault.maintenance_failed.hint",
        )
    db_stage = await asyncio.to_thread(_switch_stage)
    resume = bool(
        body.resume
        or marker_state == "interrupted"
        or db_stage == "reconfirm"
    )
    if marker_state == "active":
        raise ApiError(
            409,
            "vault.already_running",
            reason="already_running",
            hint_code="vault.already_running.hint",
        )

    if not _switch_lock.acquire(blocking=False):
        raise ApiError(
            409,
            "vault.already_running",
            reason="already_running",
            hint_code="vault.already_running.hint",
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
            reason, _hint = await asyncio.to_thread(
                switch_precondition, allow_resume=resume
            )
            if reason:
                raise ApiError(
                    409,
                    _reason_code(reason),
                    reason=reason,
                    hint_code=_reason_hint_code(reason),
                )

            backup = await _verified_backup(body.backup_id, unknown_status=409)
            backup_id = str(backup["backup_id"])
            manifest_operation = backup.get("operation_id")
            if (
                body.operation_id
                and manifest_operation
                and body.operation_id != manifest_operation
            ):
                raise ApiError(
                    409,
                    "vault.backup_not_current",
                    reason="backup_not_current",
                    hint_code="vault.backup_not_current.hint",
                )
            comparison = await asyncio.to_thread(
                compare_backup_to_current,
                backup_id,
                require_latest=not resume,
            )
            if not comparison.get("ok"):
                reason = comparison.get("reason") or "backup_stale"
                raise ApiError(
                    409,
                    _reason_code(reason),
                    reason=reason,
                    hint_code=_reason_hint_code(reason),
                    **{k: comparison[k] for k in (
                        "backup_counts", "current_counts", "differences",
                        "unlinked_sites", "latest",
                    ) if k in comparison},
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
                    raise ApiError(
                        400,
                        "vault.resume_needs_current_password",
                        reason="resume_needs_current_password",
                        hint_code="vault.resume_needs_current_password.hint",
                    )
            elif new_key == old_key:
                raise ApiError(400, "vault.new_password_same")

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
        except ApiError:
            if admin_changed:
                try:
                    await asyncio.to_thread(restore_admin_from_backup, backup_id)
                except Exception:
                    log.exception("env.bak rollback failed")
            await asyncio.to_thread(maintenance.clear_marker)
            lock.release()
            raise
        except Exception as e:
            if admin_changed:
                try:
                    await asyncio.to_thread(restore_admin_from_backup, backup_id)
                except Exception:
                    log.exception("env.bak rollback failed")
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

        def _push(item: tuple[str, dict]) -> None:
            try:
                loop.call_soon_threadsafe(queue.put_nowait, item)
            except RuntimeError:
                pass  # cliente desconectou e o loop fechou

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
                        "message": tr("vault.reauth_required", lang),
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
                _push(("complete", result))
            except maintenance.MaintenanceCancelled:
                if admin_changed:
                    try:
                        restore_admin_from_backup(backup_id)
                    except Exception:
                        log.exception("env.bak rollback failed")
                try:
                    from pwm import quarantine

                    quarantine.recover_rewrap(old_key)
                except Exception:
                    log.exception("quarantine rewrap rollback failed")
                maintenance.clear_marker()
                _push((
                    "error",
                    {
                        "code": "vault.switch_cancelled",
                        "message": tr("vault.switch_cancelled", lang),
                        "error": tr("vault.switch_cancelled", lang),
                        "cancelled": True,
                    },
                ))
            except Exception as e:
                log.exception("password-switch failed")
                try:
                    if admin_changed:
                        restore_admin_from_backup(backup_id)
                except Exception:
                    log.exception("env.bak rollback failed")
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
                _push((
                    "error",
                    {
                        "code": "vault.switch_failed",
                        "message": tr("vault.switch_failed", lang),
                        "error": tr("vault.switch_failed", lang),
                    },
                ))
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
                log.debug("double lock release: %s", e)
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
        raise ApiError(
            409,
            "vault.not_running",
            reason="not_running",
            hint_code="vault.not_running.hint",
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
        raise ApiError(
            409,
            "vault.not_interrupted",
            reason="not_interrupted",
            hint_code="vault.not_interrupted.hint",
        )
    if marker.get("operation_id") != body.operation_id:
        raise ApiError(
            409,
            "vault.operation_mismatch",
            reason="operation_mismatch",
            hint_code="vault.operation_mismatch.hint",
        )
    if not db.key_opens_database(db.derive_db_key(aes_key)):
        raise ApiError(
                401,
                "vault.master_password_incorrect",
                reason="master_password_incorrect",
            )
    lock = None
    try:
        lock = await asyncio.to_thread(
            maintenance.acquire,
            operation_id=body.operation_id,
            backup_id=marker.get("backup_id"),
            owner="adapter",
        )
        marker_backup = marker.get("backup_id")

        def _run_resume() -> None:
            from pwm import quarantine
            from pwm.vault import restore_admin_from_backup

            with maintenance.internal():
                if marker.get("admin_changed") and marker_backup:
                    restore_admin_from_backup(str(marker_backup))
                quarantine.recover_rewrap(aes_key)
                if not sentinel_exists() or not verify_sentinel(aes_key):
                    create_sentinel(aes_key)
                clear_vault_state()

        await asyncio.to_thread(_run_resume)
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
        raise ApiError(
            409,
            "vault.not_failed",
            reason="not_failed",
            hint_code="vault.not_failed.hint",
        )
    backup_id = marker.get("backup_id")
    if not backup_id:
        raise ApiError(
            409,
            "vault.backup_unknown",
            reason="backup_unknown",
            hint_code="vault.backup_unknown.hint",
        )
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
        raise ApiError(400, "vault.confirm_restore")
    marker = await asyncio.to_thread(maintenance.read_marker)
    if not marker or marker.get("state") != "failed":
        raise ApiError(
            409,
            "vault.not_failed",
            reason="not_failed",
            hint_code="vault.not_failed.hint",
        )
    if marker.get("operation_id") != body.operation_id:
        raise ApiError(
            409,
            "vault.operation_mismatch",
            reason="operation_mismatch",
            hint_code="vault.operation_mismatch.hint",
        )
    if marker.get("backup_id") != body.backup_id:
        raise ApiError(
            409,
            "vault.backup_mismatch",
            reason="backup_mismatch",
            hint_code="vault.backup_mismatch.hint",
        )
    lock = None
    try:
        lock = await asyncio.to_thread(
            maintenance.acquire,
            operation_id=body.operation_id,
            backup_id=body.backup_id,
            owner="adapter",
        )
        def _run_restore() -> dict:
            with maintenance.internal():
                result = restore_pre_switch_backup(
                    body.backup_id, key=aes_key
                )
                if not sentinel_exists() or not verify_sentinel(aes_key):
                    create_sentinel(aes_key)
                clear_vault_state()
                return result

        result = await asyncio.to_thread(_run_restore)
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
        raise ApiError(400, "vault.confirm_discard")
    marker = await asyncio.to_thread(maintenance.read_marker)
    if not marker or marker.get("state") not in ("failed", "interrupted"):
        raise ApiError(
            409,
            "vault.nothing_to_discard",
            reason="nothing_to_discard",
            hint_code="vault.nothing_to_discard.hint",
        )
    if marker.get("operation_id") != body.operation_id:
        raise ApiError(
            409,
            "vault.operation_mismatch",
            reason="operation_mismatch",
            hint_code="vault.operation_mismatch.hint",
        )
    lock = None
    try:
        lock = await asyncio.to_thread(
            maintenance.acquire,
            operation_id=body.operation_id,
            backup_id=marker.get("backup_id"),
            owner="adapter",
        )
        from pwm.vault import clear_vault_state

        def _run_discard() -> None:
            with maintenance.internal():
                try:
                    clear_vault_state()
                except Exception:  # noqa: BLE001 — DB pode estar locked/ausente
                    log.debug("discard without DB: vault state was not cleared")

        await asyncio.to_thread(_run_discard)
        await asyncio.to_thread(maintenance.clear_marker)
        return {"status": "discarded"}
    except Exception as e:
        raise _maintenance_error(e) from e
    finally:
        if lock is not None:
            lock.release()
