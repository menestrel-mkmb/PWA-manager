"""Rotas de sistema: crypto-params, preferências, sync e importação de sites."""
import asyncio
import base64
import json
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from adapter.dependencies import get_aes_key, get_session_id
from adapter.errors import ApiError
from pwm.config import get_settings
from pwm.db import get_runtime_state, set_runtime_state
from pwm.i18n import resolve_lang
from pwm.logging_config import get_logger
from pwm.progress import Progress, localize
from pwm.session import get_session_salt
from pwm.sync import run_sync

log = get_logger("system")

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/sync")
async def sync_report(_: bytes = Depends(get_aes_key)):
    """Relatório tripartite read-only (DB <-> config <-> filesystem)."""
    # Fase 2 do plano fix-abba: varredura de FS nunca no event loop.
    report = await asyncio.to_thread(run_sync)
    return {
        "anomalies": report.anomalies,
        "db_consistent": report.db_consistent,
        "fs_consistent": report.fs_consistent,
        "config_valid": report.config_valid,
        "requires_resolution": report.requires_resolution,
    }


@router.get("/config/crypto-params")
async def crypto_params(_: str = Depends(get_session_id)):
    """Fonte única dos parâmetros PBKDF2 (armadilha nº 1 do doc).

    ⚠️ Exige APENAS login (JWT) — nunca get_aes_key: estes parâmetros são
    o PRIMEIRO passo do unlock; exigir a chave aqui recria o deadlock.
    Salt e iterações vêm do `vault.json` (Fase 7): garante que a chave do
    browser seja idêntica à de `derive_vault_key` (mesmo após rescue).
    """
    from pwm.vault import VaultMissingError, get_vault_iterations

    settings = get_settings()
    try:
        salt = get_session_salt()
        iterations = get_vault_iterations()
    except VaultMissingError as e:
        raise ApiError(409, e.code, params=e.params) from e
    return {
        "iterations": iterations,
        "hash": "SHA-256",
        "key_size": settings.aes_key_size,
        "salt_b64": base64.b64encode(salt).decode(),
    }


class EnabledBody(BaseModel):
    enabled: bool


# ------------------------------------------------------------------
# Background file-watcher: monitora config.json do firefoxpwa continuamente
# (sync automático do runtime). Rode em asyncio.Task.
# ------------------------------------------------------------------
_watcher_task: asyncio.Task | None = None
_last_mtime: float = 0.0
_last_size: int = -1
_WATCH_INTERVAL = 3  # segundos


async def _config_watcher_loop():
    """Periodicamente verifica se config.json mudou e importa novos sites."""
    global _last_mtime, _last_size
    while True:
        try:
            config_path = _find_firefoxpwa_config()
            if config_path and config_path.exists():
                stat = config_path.stat()
                if stat.st_mtime != _last_mtime or stat.st_size != _last_size:
                    from pwm import maintenance

                    if maintenance.mutation_blocked():
                        log.debug("Watcher: maintenance pending; sync paused")
                    else:
                        _last_mtime = stat.st_mtime
                        _last_size = stat.st_size
                        result = await asyncio.to_thread(_import_sites_from_config)
                        if result.get("changed"):
                            await asyncio.to_thread(_sync_live_config)
                            log.info(
                                "Watcher: runtime sync (%d added, %d removed)",
                                result.get("imported", 0),
                                result.get("removed", 0),
                            )
        except Exception:
            log.exception("Watcher: error checking config.json")
        await asyncio.sleep(_WATCH_INTERVAL)


def _start_watcher():
    global _watcher_task
    if _watcher_task and not _watcher_task.done():
        return
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        # Sem event loop (ex.: teste sync/CLI): watcher é best-effort
        log.debug("Watcher not started: no active event loop")
        return
    _watcher_task = asyncio.create_task(_config_watcher_loop())
    log.info("Watcher started (interval %ds)", _WATCH_INTERVAL)


def _stop_watcher():
    global _watcher_task
    if _watcher_task and not _watcher_task.done():
        _watcher_task.cancel()
        log.info("Watcher stopped")
    _watcher_task = None


def _sync_live_config():
    """Sincroniza config vivo (LIVE_CONFIG_PATH) com o DB.

    Delega a escrita para `publish_config` (atômica + `profile_ops`); um
    config vivo truncado é tratado como drift, nunca como 500.
    """
    from pwm.config import LIVE_CONFIG_PATH
    from pwm.merge import generate_config, publish_config

    expected = generate_config()
    try:
        current = (
            json.loads(LIVE_CONFIG_PATH.read_text()) if LIVE_CONFIG_PATH.exists()
            else {}
        )
    except (OSError, ValueError):
        current = {}
    if current != expected:
        publish_config()


# ------------------------------------------------------------------
# Modo de instalação de add-ons (Diálogo × Silenciosa) + consentimento
# ------------------------------------------------------------------

class AddonInstallBody(BaseModel):
    mode: str | None = None
    consent: bool | None = None


def _addon_install_payload() -> dict:
    from pwm.addons import addon_install_settings
    from pwm.policy import managed_entries

    payload = addon_install_settings()
    payload["managed_policies"] = managed_entries()
    return payload


@router.get("/settings/addon-install")
async def get_addon_install(_: bytes = Depends(get_aes_key)):
    return await asyncio.to_thread(_addon_install_payload)


@router.post("/settings/addon-install")
async def set_addon_install(
    body: AddonInstallBody, _: bytes = Depends(get_aes_key)
):
    from pwm.addons import AddonError, set_addon_install_settings

    if body.mode is None and body.consent is None:
        raise ApiError(400, "addons.install.settings_empty")
    try:
        await asyncio.to_thread(
            set_addon_install_settings,
            mode=body.mode,
            consent=body.consent,
        )
    except AddonError as e:
        raise ApiError(400, e.code, params=e.params) from e
    return await asyncio.to_thread(_addon_install_payload)


# ------------------------------------------------------------------
# Lock no logout (Fase 11 / F11-E1)
# ------------------------------------------------------------------
LOCK_ON_LOGOUT_KEY = "lock_on_logout"


def _read_lock_on_logout() -> bool:
    """`True` por padrão: sem estado gravado, o logout cifra todos os profiles.

    `False` desliga SÓ o "criptografar tudo ao encerrar" (logout + shutdown).
    A criptografia dos profiles inativos (personas desativadas) no apply/toggle
    continua sendo feita — ela é o anti-hijack enquanto o PC está ligado.
    """
    state = get_runtime_state(LOCK_ON_LOGOUT_KEY)
    if state is None or "enabled" not in state:
        return True
    return bool(state["enabled"])


@router.get("/settings/lock-on-logout")
async def get_lock_on_logout(_: bytes = Depends(get_aes_key)):
    return {"enabled": _read_lock_on_logout()}


@router.post("/settings/lock-on-logout")
async def set_lock_on_logout(body: EnabledBody, _: bytes = Depends(get_aes_key)):
    set_runtime_state(LOCK_ON_LOGOUT_KEY, {"enabled": body.enabled})
    log.info("lock_on_logout = %s", body.enabled)
    return {"enabled": body.enabled}


# ------------------------------------------------------------------
# Importação de sites do Firefox PWA config.json
# ------------------------------------------------------------------

def _find_firefoxpwa_config() -> Path | None:
    """Localiza config.json do firefoxpwa (delegado a pwm.firefoxpwa).

    Mantido como função de módulo para permitir monkeypatch nos testes.
    """
    from pwm.firefoxpwa import find_config_path

    return find_config_path()


def _import_sites_from_config() -> dict:
    """Reconcilia sites do runtime (config.json) ↔ DB.

    Delega a `pwm.runtime_sync.sync_runtime_sites`: novos PWAs entram sem
    persona (ativos), removidos externamente saem com evento no histórico,
    suspensões intencionais do catálogo são preservadas.
    """
    from pwm.runtime_sync import sync_runtime_sites

    return sync_runtime_sites(_find_firefoxpwa_config())


@router.post("/sites/sync")
async def sync_sites(
    reconcile: bool = True,
    aes_key: bytes = Depends(get_aes_key),
):
    """Importa sites do firefoxpwa e (por padrão) reconcilia o estado efetivo.

    Fase 10 (F10-D3): além do import + config vivo, aplica `apply_state` para
    descriptografar ativos / criptografar inativos. A UI usa `reconcile=false`
    e chama `/actions/apply` (SSE) para ter progresso.
    """
    result = await asyncio.to_thread(_import_sites_from_config)
    try:
        # Fase 2 do plano fix-abba: FS/DB síncronos fora do event loop.
        await asyncio.to_thread(_sync_live_config)
        result["config_synced"] = True
    except Exception:  # noqa: BLE001, S110
        # falha na sincronização de config não deve afetar o resultado do import
        pass

    # Import/sync é mutação: bump da geração + bandeira (plano §2.1) — um
    # sync durante um apply em curso era silenciosamente perdido. O finish
    # gen-aware do `apply_state` abaixo limpa a bandeira quando estável
    # (o set_reconcile_pending(False) manual saiu — docs/fix-reconciliate-trigger.md).
    from pwm.effective import set_reconcile_pending

    set_reconcile_pending(True)

    if reconcile:
        from pwm.effective import apply_state

        report = await asyncio.to_thread(apply_state, None, aes_key, False)
        result.update({
            "locked": report.locked,
            "unlocked": report.unlocked,
            "hidden": report.hidden,
            "shown": report.shown,
            "pending": report.pending,
            "failed": report.failed,
        })
    return result


def _status_snapshot(accept_language: str | None) -> dict:
    """Coleta o estado (DB/FS síncronos — roda fora do event loop)."""
    from pwm.effective import (
        apply_progress,
        get_pending,
        last_apply,
        reconcile_pending,
    )
    from pwm.firefoxpwa import cli_path

    apply = apply_progress()
    if apply and apply.get("message_key"):
        apply = {
            **apply,
            "message": localize(
                Progress(apply["message_key"], apply.get("params") or {}),
                resolve_lang(accept_language),
            ),
        }

    return {
        "reconcile_pending": reconcile_pending(),
        "pending": len(get_pending()),
        "firefoxpwa_ok": cli_path() is not None,
        "apply": apply,
        "last_apply": last_apply(),
    }


@router.get("/status")
async def get_status(
    request: Request, _: bytes = Depends(get_aes_key)
):
    """Estado resumido para a UI: reconciliação pendente + nº de pendências.

    `firefoxpwa_ok` expõe a dependência dura do manager (binário no PATH):
    sem ela Sync/Apply viram no-op silencioso. A UI usa para o banner.
    `apply`/`last_apply` (docs/uxui-enhance-loading-state.md §2.1) permitem
    reacender o indicador de progresso após F5/restart e mostrar falhas.
    """
    return await asyncio.to_thread(
        _status_snapshot, request.headers.get("accept-language")
    )
