from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from adapter.dependencies import get_session_store
from adapter.errors import ApiError, error_response, response_from_api_error
from adapter.routes import (
    actions,
    addons,
    auth,
    backups,
    effective,
    personas,
    recovery,
    runtime_profiles,
    scripts,
    setup,
    sites,
    system,
    vault,
)
from pwm.db import DatabaseLockedError, initialize_db
from pwm.logging_config import get_logger

log = get_logger("adapter")


@asynccontextmanager
async def lifespan(app: FastAPI):
    from pwm.logging_config import setup_logging

    setup_logging()
    print("🔐 PWA Manager Adapter starting...")
    # v4: marker `active` com lock livre = serviço reiniciou no meio da
    # manutenção; vira `interrupted` (não apaga o marker). O lock órfão é
    # limpo pelo próprio flock (processo morto).
    try:
        from pwm import maintenance

        maintenance.reconcile_startup()
    except Exception as e:  # noqa: BLE001 — nunca derrubar o boot
        print(f"⚠️  Maintenance lock reconcile failed: {e}")
    # F2.2 (FS-mode): DB em repouso cifrado sem chave = BOOT SEM DB. O
    # initialize_db é idempotente — roda de novo pós-unlock (adapter/warmup).
    try:
        initialize_db()
    except DatabaseLockedError:
        print("🔒 Encrypted DB at rest: FS-mode boot (DB work after unlock)")

    if _db_openable():
        # Fase 10 (F10-D4): sem chave não dá para descriptografar; sinaliza que há
        # perfis ativos criptografados para a UI reconciliar no unlock.
        _lifespan_db_work()
    else:
        print("⏳ DB steps deferred to first unlock (warm-up)")
        yield
        _lifespan_shutdown()
        return

    yield
    _lifespan_shutdown()


def _db_openable() -> bool:
    """FS-mode: False quando o DB em disco está cipher e sem chave na RAM."""
    from pwm.db import db_file_encrypted, get_database_key

    return (not db_file_encrypted()) or get_database_key() is not None


def _lifespan_db_work() -> None:
    from pwm import maintenance

    # Importa sites do config.json do firefoxpwa (idempotente)
    if maintenance.mutation_blocked():
        print("⏸️  Maintenance pending: site import skipped")
    else:
        try:
            from adapter.routes.system import _import_sites_from_config
            result = _import_sites_from_config()
            imported = result.get("imported", 0)
            if imported:
                print(f"📦 {imported} sites imported from firefoxpwa")
        except Exception as e:  # noqa: BLE001 — importação nunca deve derrubar o server
            print(f"⚠️  Site import failed: {e}")

    # Sincroniza config vivo com o DB (evita config_drift no primeiro boot)
    if maintenance.mutation_blocked():
        print("⏸️  Maintenance pending: live config sync skipped")
    else:
        try:
            from adapter.routes.system import _sync_live_config
            _sync_live_config()
            print("🔄 Live config synchronized")
        except Exception as e:  # noqa: BLE001 — sincronização nunca deve derrubar o boot
            print(f"⚠️  Config sync failed: {e}")

    # Fase 10 (F10-D4): sem chave não dá para descriptografar; sinaliza que há
    # perfis ativos criptografados para a UI reconciliar no unlock.
    if maintenance.mutation_blocked():
        print("⏸️  Maintenance pending: reconciliation check skipped")
    else:
        try:
            from pwm.effective import (
                has_encrypted_active_profiles,
                set_reconcile_pending,
            )
            pending = has_encrypted_active_profiles()
            set_reconcile_pending(pending)
            if pending:
                print("🔐 Active profiles encrypted: reconciliation pending on unlock")
        except Exception as e:  # noqa: BLE001 — nunca bloquear o boot
            print(f"⚠️  Reconciliation check failed: {e}")

        # docs/uxui-enhance-loading-state.md §2.3: a task do apply morre com o
        # processo — sem isto o marcador ficaria "em uso" eterno e a UI só
        # esperaria polling que nunca termina.
        try:
            from pwm.db import set_runtime_state
            from pwm.effective import APPLY_PROGRESS_KEY
            set_runtime_state(APPLY_PROGRESS_KEY, {"running": False})
        except Exception as e:  # noqa: BLE001 — nunca bloquear o boot
            print(f"⚠️  Apply marker reset failed: {e}")

    # Watcher do config.json do runtime sempre ativo (sync contínuo)
    try:
        from adapter.routes.system import _start_watcher

        _start_watcher()
        print("👁️  Site watcher started")
    except Exception as e:  # noqa: BLE001 — watcher é otimização, nunca bloqueia boot
        print(f"⚠️  Watcher failed to start: {e}")


def _lifespan_shutdown() -> None:
    try:
        from adapter.routes.system import _stop_watcher
        _stop_watcher()
    except Exception:  # noqa: BLE001, S110
        # Watcher é best-effort: falha no shutdown não deve travar a máquina
        pass

    # Shutdown: lock de emergência com a chave EM RAM. "pwm lock no ExecStop"
    # (doc original) é inviável — systemd não tem TTY nem deveria ter segredos;
    # lock_all usa a CHAVE da sessão (Fase 7: cobre os profiles REAIS).
    #
    # Fase 8 (F8-D4): force=False — apps AINDA ABERTOS ficam pending. Nunca
    # faz rmtree do diretório de um app rodando (corrompia/perdia dados).
    store = get_session_store()
    key = store.any_key()
    if key is not None:
        # v4: durante/pós manutenção pendente, o lock de shutdown é uma
        # mutação e deve ser pulado; os perfis seguem descriptografados e a
        # recuperação decide o próximo passo.
        try:
            from pwm import maintenance

            marker = maintenance.read_marker() or {}
            if (
                maintenance.lock_is_held()
                or marker.get("state") in maintenance.BLOCKING_STATES
            ):
                print(
                    "⏸️  Maintenance pending: shutdown lock skipped "
                    "(profiles remain as they are)"
                )
                store.wipe()
                from adapter.warmup import post_lock_cleanup

                post_lock_cleanup()
                return
        except Exception as e:  # noqa: BLE001 — nunca segurar o shutdown
            print(f"⚠️  Maintenance check on shutdown failed: {e}")
        # Fase 11 (F11-E1): "criptografar tudo ao encerrar" é opcional.
        # Sem estado gravado (ou se a leitura falhar) -> criptografa (padrão).
        try:
            from adapter.routes.system import _read_lock_on_logout

            encrypt_on_logout = _read_lock_on_logout()
        except Exception as e:  # noqa: BLE001 — default seguro = cifrar
            print(f"⚠️  unreadable lock_on_logout ({e}): encrypting by default")
            encrypt_on_logout = True

        if not encrypt_on_logout:
            print("🔓 lock_on_logout disabled: profiles left on disk in plaintext")
        else:
            print("🔒 Shutdown with open session: emergency global lock (25s)...")
            try:
                from pwm.effective import lock_all

                results = lock_all(key, force=False, deadline_seconds=25)
                print(f"   {len(results['encrypted'])} profiles, "
                      f"{len(results['failed'])} failed, "
                      f"{len(results['skipped'])} pending")
            except Exception as e:  # noqa: BLE001 — nunca segurar o shutdown da máquina
                print(f"⚠️  Emergency lock failed: {e}")

        # v3/D5: selo dos metadados é INCONDICIONAL (fora do condicional
        # lock_on_logout — política de metadados é separada da de perfis).
        try:
            from pwm import meta

            seal = meta.seal_all(key)
            print(f"🔐 Metadata seal: {len(seal['sealed'])} sealed, "
                  f"{len(seal['skipped'])} conflict(s), {len(seal['failed'])} failure(s)")
        except Exception as e:  # noqa: BLE001 — nunca segurar o shutdown da máquina
            print(f"⚠️  Metadata seal failed: {e}")

    wiped = store.wipe()
    print(f"🧹 Shutdown: {wiped} sessions wiped from RAM")

    # F2.2: db_key sai da RAM — o arquivo em repouso fica seguro (cipher).
    try:
        from adapter.warmup import post_lock_cleanup

        post_lock_cleanup()
    except Exception as e:  # noqa: BLE001 — não bloquear o shutdown
        print(f"⚠️  db_key cleanup on shutdown failed: {e}")


app = FastAPI(title="PWA Manager v2 API", lifespan=lifespan)


# v4: guard de mutações. O middleware cobre todas as rotas HTTP; as rotas do
# wizard de senha são a exceção porque elas mesmas decidem lock/marker/resume.
# Login/unlock/renew e bootstrap/inspect são pré-sessão/read-only.
_MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
_MAINTENANCE_ALLOWED_EXACT = {
    "/api/auth/login",
    "/api/auth/unlock",
    "/api/auth/renew",
    "/api/setup/bootstrap",
    "/api/setup/inspect",
}
_MAINTENANCE_ALLOWED_PREFIXES = ("/api/vault/password-switch",)


def _maintenance_allowed(path: str) -> bool:
    return path in _MAINTENANCE_ALLOWED_EXACT or any(
        path.startswith(prefix) for prefix in _MAINTENANCE_ALLOWED_PREFIXES
    )


@app.middleware("http")
async def maintenance_guard(request: Request, call_next):
    if request.method in _MUTATING_METHODS and not _maintenance_allowed(
        request.url.path
    ):
        from pwm import maintenance

        try:
            maintenance.guard_mutation()
        except maintenance.MaintenanceBlocked as e:
            return error_response(
                request,
                409,
                "maintenance.blocked",
                reason="maintenance_blocked",
                state=e.state,
            )
        except maintenance.MaintenanceLocked as e:
            return error_response(
                request,
                409,
                "maintenance.locked",
                reason="maintenance_locked",
                state=e.metadata.get("state"),
            )
    return await call_next(request)


@app.exception_handler(ApiError)
async def api_error_handler(request: Request, exc: ApiError):
    return response_from_api_error(request, exc)


@app.exception_handler(DatabaseLockedError)
async def db_locked_handler(request: Request, _exc: DatabaseLockedError):
    """FS-mode (F2.2): qualquer rota DB-dependent pré-unlock → 403 fixo."""
    return error_response(request, 403, "vault.db_locked")


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    return error_response(
        request,
        422,
        "request.validation_error",
        errors=jsonable_encoder(exc.errors()),
    )


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    if exc.status_code == 404:
        code = "request.not_found"
    elif exc.status_code == 405:
        code = "request.method_not_allowed"
    else:
        code = "request.http_error"
    return error_response(
        request,
        exc.status_code,
        code,
        http_detail=exc.detail,
        headers=dict(exc.headers or {}),
    )


@app.exception_handler(Exception)
async def unexpected_error_handler(request: Request, exc: Exception):
    log.exception("Unhandled error in %s %s", request.method, request.url.path)
    return error_response(request, 500, "internal.unexpected")


# CORS restrito a localhost (armadilha nº 6: nunca "*" com credentials)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",  # Vite dev server (Fase 4)
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Registra rotas
app.include_router(auth.router)
app.include_router(setup.router)
app.include_router(personas.router)
app.include_router(actions.router)
app.include_router(system.router)
app.include_router(recovery.router)
app.include_router(backups.router)
app.include_router(runtime_profiles.router)
app.include_router(sites.router)
app.include_router(effective.router)
app.include_router(scripts.router)
app.include_router(addons.router)
app.include_router(vault.router)

# Serve UI estática (Fase 4 consome; mount por último para não sombrear /api)
ui_dir = Path(__file__).parent.parent / "ui"


class NoCacheStaticFiles(StaticFiles):
    """Revalida a cada load: módulos ESM sem `Cache-Control` entram no cache
    heurístico do navegador e a UI "para de atualizar" (tag de contagem,
    badges etc.) mesmo com o arquivo novo no disco."""

    def file_response(self, *args, **kwargs):
        resp = super().file_response(*args, **kwargs)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


if ui_dir.exists():
    app.mount("/", NoCacheStaticFiles(directory=str(ui_dir), html=True), name="ui")
