"""Rotas de sistema: crypto-params, install-mode, sync e importação de sites."""
import asyncio
import base64
import json
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from adapter.dependencies import get_aes_key, get_session_id
from adapter.errors import ApiError
from pwm.config import get_settings
from pwm.db import get_connection, get_runtime_state, set_runtime_state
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


INSTALL_MODE_KEY = "install_mode"


def _read_install_mode() -> bool:
    state = get_runtime_state(INSTALL_MODE_KEY)
    return bool(state and state.get("enabled"))


# ------------------------------------------------------------------
# Background file-watcher: monitora config.json do firefoxpwa enquanto
# o modo instalação está ativo. Rode em asyncio.Task.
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
                    _last_mtime = stat.st_mtime
                    _last_size = stat.st_size
                    await asyncio.to_thread(_import_sites_from_config)
                    await asyncio.to_thread(_sync_live_config)
                    log.info("Watcher: config.json updated, sites imported")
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


@router.get("/settings/install-mode")
async def get_install_mode(_: bytes = Depends(get_aes_key)):
    return {"enabled": _read_install_mode()}


@router.post("/settings/install-mode")
async def set_install_mode(body: EnabledBody, aes_key: bytes = Depends(get_aes_key)):
    """Grava o flag e prepara a reconciliação — SEM rodar `apply_state` aqui.

    Antes o POST bloqueava minutos (criptografando/descriptografando tudo)
    sem nenhum indicador na UI e era clicável de novo no meio (duplo-clique do
    incidente de 2026-10-01). Agora a UI chama `POST` (rápido, feedback
    imediato no toggle) e em seguida `/actions/apply` (SSE, com progresso);
    `reconcile_pending` cobre o caso de a UI morrer entre os dois passos.
    docs/uxui-enhance-loading-state.md §0.1/§2.2.
    """
    set_runtime_state(INSTALL_MODE_KEY, {"enabled": body.enabled})
    if body.enabled:
        _start_watcher()
    else:
        _stop_watcher()
    # Sync completo nos dois sentidos: importa sites + sincroniza config vivo
    await asyncio.to_thread(_import_sites_from_config)
    await asyncio.to_thread(_sync_live_config)

    from pwm.effective import set_reconcile_pending

    set_reconcile_pending(True)
    return {"enabled": body.enabled, "reconcile_pending": True}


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
    """Lê config.json do firefoxpwa e popula tabela sites + persona 'All'.

    Cria estrutura de perfis completa que o sistema espera:
    - data/profiles/{persona_id}/  (diretório vazio para personas novas)
    - persona_sites junction table

    Fase 12: todo site órfão (sem persona) vai para a balde `all` — ou para
    uma persona TEMP ativa quando a `all` estiver desabilitada — e o
    config.complete.json é republicado na hora (integração seamless dos sites
    instalados com o manager desligado).

    Returns dict com estatísticas da importação.
    """
    from pwm import firefoxpwa
    from pwm.config import PROFILES_DIR

    config_path = _find_firefoxpwa_config()
    if not config_path or not config_path.exists():
        return {"error": "firefoxpwa config.json not found", "imported": 0}

    raw_sites = firefoxpwa.read_sites(config_path)
    imported = 0
    skipped = 0
    profiles_created = 0

    with get_connection() as conn:
        for site_id, site_data in raw_sites.items():
            # Extrai nome: config.name > manifest.name > manifest.short_name
            config_block = site_data.get("config", {})
            manifest_block = site_data.get("manifest", {})
            name = (
                config_block.get("name")
                or manifest_block.get("name")
                or manifest_block.get("short_name")
                or "Unnamed"
            )
            url = (
                config_block.get("document_url")
                or manifest_block.get("start_url")
                or ""
            )
            icon_url = config_block.get("icon_url") or ""
            profile_id = site_data.get("profile", "")

            # Pega primeiro ícone do manifest se não tiver icon_url
            if not icon_url and manifest_block.get("icons"):
                icon_url = manifest_block["icons"][0].get("src", "")

            # UPSERT atômico: evita corrida SELECT-then-INSERT entre o watcher
            # e o endpoint de sync importando ao mesmo tempo (UNIQUE violation)
            existing = conn.execute(
                "SELECT 1 FROM sites WHERE app_id = ?", (site_id,)
            ).fetchone()
            conn.execute(
                "INSERT INTO sites (app_id, profile_id, name, url, icon_url, source)"
                " VALUES (?, ?, ?, ?, ?, 'imported')"
                " ON CONFLICT(app_id) DO UPDATE SET"
                " name = excluded.name, url = excluded.url,"
                " icon_url = excluded.icon_url, profile_id = excluded.profile_id",
                (site_id, profile_id, name, url, icon_url),
            )
            if existing:
                skipped += 1
            else:
                imported += 1

        # Cria persona "All" se não existir (balde de não atribuídos)
        conn.execute(
            "INSERT OR IGNORE INTO personas (id, name, enabled, sort_order)"
            " VALUES ('all', 'All', 1, 0)"
        )

        # F12-D1: sites sem NENHUMA persona entram no balde `all`. A regra
        # antiga ("só se a `all` estiver vazia") era um tiro único: sites
        # instalados pelo firefoxpwa com o manager desligado ficavam sem casa
        # — fora do config.complete.json, inativos (ocultos/cifrados) e com a
        # entrada suspensa no config.json do firefoxpwa, virando `stale_site`.
        orphans = [
            r["app_id"]
            for r in conn.execute(
                "SELECT s.app_id FROM sites s"
                " WHERE NOT EXISTS (SELECT 1 FROM persona_sites ps"
                "                   WHERE ps.app_id = s.app_id)"
            ).fetchall()
        ]
        assigned = 0
        for sid in orphans:
            assigned += conn.execute(
                "INSERT OR IGNORE INTO persona_sites (persona_id, app_id)"
                " VALUES ('all', ?)",
                (sid,),
            ).rowcount

        # F12-D2: se a `all` estiver desabilitada, ela é um balde OFF — os
        # órfãos nasceriam inativos. Cria (ou reaproveita) uma persona TEMP
        # ativa para os sites novos serem integrados, não "errados".
        temp_persona: str | None = None
        all_row = conn.execute(
            "SELECT enabled FROM personas WHERE id = 'all'"
        ).fetchone()
        if orphans and all_row is not None and not all_row["enabled"]:
            conn.execute(
                "INSERT OR IGNORE INTO personas (id, name, enabled, sort_order)"
                " VALUES ('temp-new', 'Novos sites', 1, 9999)"
            )
            temp_persona = "temp-new"
            for sid in orphans:
                conn.execute(
                    "INSERT OR IGNORE INTO persona_sites (persona_id, app_id)"
                    " VALUES (?, ?)",
                    (temp_persona, sid),
                )

    # Cria estrutura de perfis para todas as personas
    # Se já existe .aes, NÃO cria o diretório (evita "ciclo interrompido")
    PROFILES_DIR.mkdir(parents=True, exist_ok=True)
    with get_connection() as conn:
        all_personas = [r["id"] for r in conn.execute("SELECT id FROM personas").fetchall()]

    for persona_id in all_personas:
        persona_dir = PROFILES_DIR / persona_id
        aes_path = PROFILES_DIR / f"{persona_id}.aes"
        if not persona_dir.exists() and not aes_path.exists():
            persona_dir.mkdir(parents=True, exist_ok=True)
            profiles_created += 1
        elif persona_dir.exists() and aes_path.exists():
            # Conflito: ambos existem → remove o diretório vazio
            import shutil
            if not any(persona_dir.iterdir()):  # diretório vazio
                shutil.rmtree(persona_dir)
                log.info("Removed conflicting empty directory: %s", persona_dir)

    # F12-D1: publica snapshot + config vivo junto com o import, para o site
    # recém-mapeado já nascer no config.complete.json (e não só no DB).
    if imported or assigned:
        try:
            from pwm.merge import publish_config

            publish_config()
        except Exception as e:  # noqa: BLE001 — nunca derruba o import
            log.warning("Failed to publish config.complete.json: %s", e)

    return {
        "imported": imported,
        "updated": skipped,
        "total_in_config": len(raw_sites),
        "profiles_created": profiles_created,
        "assigned": assigned,
        "temp_persona": temp_persona,
    }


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
