import asyncio
import json

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from adapter.dependencies import get_aes_key, get_current_session, get_session_store
from adapter.errors import ApiError
from adapter.session_store import SecureSessionStore
from pwm import oplock
from pwm.i18n import resolve_lang, tr
from pwm.logging_config import get_logger
from pwm.oplock import OpLockTimeout
from pwm.progress import Progress, localize
from pwm.session import restore_all, restore_many

log = get_logger("actions")

router = APIRouter(prefix="/api/actions", tags=["actions"])

DELETE_COOKIE_HEADER = "pwm_session=; Max-Age=0; Path=/; HttpOnly; SameSite=strict"

def _progress_payload(
    current: int,
    total: int,
    event: Progress | str,
    extra: dict | None,
    lang: str,
) -> dict:
    payload: dict = {"current": current, "total": total}
    if isinstance(event, Progress):
        payload["message_key"] = event.key
        payload["params"] = dict(event.params)
        payload["message"] = localize(event, lang)
    else:
        payload["message"] = event
    if extra:
        payload.update(extra)
    return payload


class RestoreRequest(BaseModel):
    profile_ids: list[str] | None = None
    all: bool = False


@router.post("/restore")
async def restore_profiles_route(
    body: RestoreRequest,
    aes_key: bytes = Depends(get_aes_key),
):
    """Descriptografa .aes -> diretório (Fase 6/7, restore unificado).

    Fase 3 do plano fix-abba: rota interativa — `profile_ops` com timeout
    (409 + novo clique) em vez de espera infinita sob apply em curso.
    """
    try:
        if body.all:
            return await asyncio.to_thread(
                restore_all, aes_key, ops_timeout=oplock.INTERACTIVE_OPS_TIMEOUT
            )

        ids = body.profile_ids or []
        if not ids:
            raise ApiError(400, "actions.profile_ids_required")
        from pwm.paths import InvalidPathError, safe_component

        try:
            for pid in ids:
                safe_component(pid, field="profile id")
        except InvalidPathError as e:
            raise ApiError(400, "actions.invalid_profile_id") from e

        # CPU/IO-bound: não bloquear o event loop
        return await asyncio.to_thread(
            restore_many, ids, aes_key, ops_timeout=oplock.INTERACTIVE_OPS_TIMEOUT
        )
    except ValueError as e:
        raise ApiError(400, "actions.invalid_profile_id") from e
    except OpLockTimeout as e:
        raise ApiError(409, "actions.oplock_timeout") from e


@router.get("/pending")
async def list_pending(_: bytes = Depends(get_aes_key)):
    """Locks adiados por app em uso (Fase 6, decisão D4)."""
    from pwm.effective import get_pending

    return {"items": await asyncio.to_thread(get_pending)}


@router.post("/retry")
async def retry_locks(
    aes_key: bytes = Depends(get_aes_key),
    force: bool = False,
):
    """Reaplica o estado efetivo nas pendências após fechar os apps.

    Fase 3 do plano fix-abba: interativa — timeout no `profile_ops` → 409.
    """
    from pwm.effective import retry_pending

    try:
        report = await asyncio.to_thread(
            retry_pending, aes_key, force,
            ops_timeout=oplock.INTERACTIVE_OPS_TIMEOUT,
        )
    except OpLockTimeout as e:
        raise ApiError(409, "actions.oplock_timeout") from e
    return {
        "locked": report.locked,
        "unlocked": report.unlocked,
        "hidden": report.hidden,
        "shown": report.shown,
        "pending": report.pending,
        "failed": report.failed,
    }


class CloseRequest(BaseModel):
    app_id: str | None = None
    profile_id: str | None = None
    force: bool = False


@router.post("/close")
async def close_pwa(body: CloseRequest, aes_key: bytes = Depends(get_aes_key)):
    """Encerra o PWA (SIGTERM; `force` = SIGKILL) e reaplica o lock (F9-D6)."""
    from pwm import profiles_io
    from pwm.db import get_connection
    from pwm.effective import get_pending, retry_pending

    def _resolve_profile() -> str | None:
        if body.profile_id:
            return body.profile_id
        if not body.app_id:
            return None
        with get_connection() as conn:
            row = conn.execute(
                "SELECT profile_id FROM sites WHERE app_id = ?", (body.app_id,)
            ).fetchone()
        return row["profile_id"] if row and row["profile_id"] else None

    profile_id = await asyncio.to_thread(_resolve_profile)
    if not profile_id:
        raise ApiError(404, "actions.close_not_found")

    try:
        result = await asyncio.to_thread(
            profiles_io.terminate_profile, profile_id, body.force
        )
    except ValueError as e:
        raise ApiError(400, "actions.invalid_profile_id") from e
    try:
        # Fase 3 do plano fix-abba: interativa — timeout no `profile_ops` → 409.
        report = await asyncio.to_thread(
            retry_pending, aes_key, body.force,
            ops_timeout=oplock.INTERACTIVE_OPS_TIMEOUT,
        )
    except OpLockTimeout as e:
        raise ApiError(409, "actions.oplock_timeout") from e
    pending = await asyncio.to_thread(get_pending)
    return {
        "profile_id": profile_id,
        "pids": result["pids"],
        "closed": result["closed"],
        "forced": result["forced"],
        "locked": report.locked,
        "hidden": report.hidden,
        "pending": pending,
        "failed": report.failed,
    }


@router.post("/apply")
async def apply_effective_sse(
    request: Request,
    aes_key: bytes = Depends(get_aes_key),
):
    """Reconcilia o estado efetivo via SSE: progress -> complete (F10-D2/D3/D7).

    Descriptografa perfis ativos, criptografa inativos, aplica visibilidade e
    catalog lock. Usado no unlock e no "Sync Sites".
    """

    lang = resolve_lang(request.headers.get("accept-language"))

    async def event_generator():
        queue: asyncio.Queue[tuple[str, dict]] = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def push(item: tuple[str, dict]) -> None:
            try:
                loop.call_soon_threadsafe(queue.put_nowait, item)
            except RuntimeError:
                pass  # cliente desconectou e o loop fechou

        # Callback síncrono -> bridge para async queue (thread-safe via loop).
        # `extra` ({profile_id, action, label}) vira parte do payload: a UI
        # loga nome humano e atualiza a aba Resultante a cada perfil.
        def sync_progress(
            current: int, total: int, event: Progress | str,
            extra: dict | None = None,
        ) -> None:
            payload = _progress_payload(current, total, event, extra, lang)
            push(("progress", payload))

        from pwm.effective import converge_state

        task = loop.run_in_executor(
            None,
            lambda: converge_state(aes_key, False, sync_progress),
        )

        while True:
            try:
                event_type, data = await asyncio.wait_for(queue.get(), timeout=0.5)
                yield f"event: {event_type}\ndata: {json.dumps(data)}\n\n"
            except TimeoutError:
                if task.done():
                    break
                yield ": heartbeat\n\n"

        while not queue.empty():
            event_type, data = queue.get_nowait()
            yield f"event: {event_type}\ndata: {json.dumps(data)}\n\n"

        try:
            result = task.result()
        except Exception:  # noqa: BLE001 — falha vira evento, não conexão morta
            message = tr("actions.apply_failed", lang)
            error_payload = {
                "code": "actions.apply_failed",
                "message": message,
                "error": message,
            }
            yield f"event: error\ndata: {json.dumps(error_payload)}\n\n"
            return

        # `complete` = estado estável: o `converge_state` só termina quando
        # nenhuma mutação nova chega durante uma rodada; a bandeira é limpa
        # pelo finish gen-aware do próprio apply_state (sobrevive à queda
        # da conexão — docs/fix-reconciliate-trigger.md).
        payload = {
            "locked": result.locked,
            "unlocked": result.unlocked,
            "hidden": result.hidden,
            "shown": result.shown,
            "pending": result.pending,
            "failed": result.failed,
            "rounds": result.rounds,
        }
        yield f"event: complete\ndata: {json.dumps(payload)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/lock")
async def secure_lock_sse(
    request: Request,
    aes_key: bytes = Depends(get_aes_key),
    session_id: str = Depends(get_current_session),
    store: SecureSessionStore = Depends(get_session_store),
):
    """Secure lock via SSE: progress -> complete -> wiped.

    Ao final, a chave AES é wiped do store e o cookie de sessão é invalidado.

    Fase 11 (F11-E1): com `lock_on_logout` desligado a sessão ainda termina
    (chave sai da RAM, cookie invalidado), mas os profiles NÃO são cifrados.
    """
    from adapter.routes.system import _read_lock_on_logout

    encrypt_on_logout = _read_lock_on_logout()
    lang = resolve_lang(request.headers.get("accept-language"))

    async def event_generator():
        queue: asyncio.Queue[tuple[str, dict]] = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def push(item: tuple[str, dict]) -> None:
            try:
                loop.call_soon_threadsafe(queue.put_nowait, item)
            except RuntimeError:
                pass  # cliente desconectou e o loop fechou

        # Callback síncrono -> bridge para async queue (thread-safe via loop)
        def sync_progress(
            current: int, total: int, event: Progress | str
        ) -> None:
            push((
                "progress",
                _progress_payload(current, total, event, None, lang),
            ))

        def run_lock() -> None:
            """Lock + pós-lock no executor: a limpeza roda mesmo se o SSE cair."""
            result = {
                "encrypted": [],
                "failed": [],
                "skipped": [],
                "disabled": True,
            }
            failed = False
            try:
                if encrypt_on_logout:
                    from pwm.effective import lock_all

                    result = lock_all(aes_key, progress_cb=sync_progress)
            except Exception:
                log.exception("secure lock failed")
                failed = True

            if failed:
                message = tr("actions.lock_failed", lang)
                push((
                    "error",
                    {
                        "code": "actions.lock_failed",
                        "message": message,
                        "error": message,
                    },
                ))
            else:
                push(("complete", result))

            # v3/D5: selo dos metadados — incondicional (política separada da
            # de perfis), com a chave ainda em RAM; conflito D4 recusa e
            # segue honesto, nunca trava o logout.
            if not failed:
                try:
                    from pwm import meta

                    meta.seal_all(aes_key)
                except Exception:
                    log.exception("metadata seal on lock failed")

            # Wipe imediato + db_key fora da RAM: em finally para sobreviver a
            # desconexão do cliente SSE.
            try:
                store.wipe(session_id)
                from adapter.warmup import post_lock_cleanup

                post_lock_cleanup()
            except Exception:
                log.exception("post-lock cleanup failed")
            push(("wiped", {}))

        # CPU-bound: executor para não bloquear o event loop.
        task = loop.run_in_executor(None, run_lock)

        # Stream até task concluir, drenando eventos pendentes (sem perder nada)
        while True:
            try:
                event_type, data = await asyncio.wait_for(queue.get(), timeout=0.5)
                yield f"event: {event_type}\ndata: {json.dumps(data)}\n\n"
            except TimeoutError:
                if task.done() and queue.empty():
                    break
                yield ": heartbeat\n\n"  # mantém conexão viva atrás de proxies

        # Drena o que sobrou na fila após task.done()
        while not queue.empty():
            event_type, data = queue.get_nowait()
            yield f"event: {event_type}\ndata: {json.dumps(data)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # desabilita buffering em nginx/proxies
            "Set-Cookie": DELETE_COOKIE_HEADER,
        },
    )
