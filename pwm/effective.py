"""Estado efetivo do sistema: quais sites/profiles devem estar ativos.

Regra de negócio (Fase 6, decisão D3): um site está ativo se QUALQUER
persona habilitada o contém. A persona `all` é uma view auto-gerenciada e
NÃO entra no cálculo (senão nada nunca desativaria). A criptografia é por
profile real, então um profile só cai quando todos os seus sites caem.
"""
from collections.abc import Callable
from dataclasses import dataclass, field

from pwm.db import get_connection, get_runtime_state
from pwm.logging_config import get_logger

log = get_logger("effective")

INSTALL_MODE_KEY = "install_mode"
RECONCILE_KEY = "reconcile_pending"


def install_mode_active() -> bool:
    state = get_runtime_state(INSTALL_MODE_KEY)
    return bool(state and state.get("enabled"))


def set_reconcile_pending(pending: bool) -> None:
    """Sinaliza que o estado efetivo precisa ser reconciliado (F10-D4)."""
    from pwm.db import set_runtime_state

    set_runtime_state(RECONCILE_KEY, {"pending": pending})


def reconcile_pending() -> bool:
    state = get_runtime_state(RECONCILE_KEY)
    return bool(state and state.get("pending"))


def has_encrypted_active_profiles() -> bool:
    """True se algum perfil ATIVO está criptografado (boot sem chave)."""
    from pwm import profiles_io

    state = compute_effective_state()
    return any(
        profiles_io.archive_path(p).exists()
        and not profiles_io.profile_path(p).is_dir()
        for p in state.active_profiles
    )


@dataclass(frozen=True)
class EffectiveState:
    active_sites: frozenset[str]
    inactive_sites: frozenset[str]
    active_profiles: frozenset[str]
    inactive_profiles: frozenset[str]
    install_mode: bool
    site_profiles: dict[str, str] = field(default_factory=dict)
    site_names: dict[str, str] = field(default_factory=dict)


@dataclass
class ActionPlan:
    encrypt_profiles: list[str] = field(default_factory=list)
    decrypt_profiles: list[str] = field(default_factory=list)
    hide_sites: list[str] = field(default_factory=list)
    show_sites: list[str] = field(default_factory=list)


def compute_effective_state() -> EffectiveState:
    install_mode = install_mode_active()

    with get_connection() as conn:
        site_rows = conn.execute(
            "SELECT app_id, profile_id, name FROM sites"
        ).fetchall()
        site_profiles = {
            r["app_id"]: (r["profile_id"] or "") for r in site_rows
        }
        site_names = {r["app_id"]: r["name"] for r in site_rows}
        all_sites = set(site_profiles)

        if install_mode:
            active_sites = set(all_sites)
        else:
            # F12-D3: `all` continua fora do OU para sites com outras personas
            # (Fase 6/D3: se contasse, nada jamais desativaria), mas vale como
            # **balde de não atribuídos**: um site cuja ÚNICA persona é `all`
            # está ativo enquanto a `all` estiver habilitada. É o destino dos
            # sites instalados fora do manager (Fase 12) — sem essa regra eles
            # nasceriam inativos: ocultos, cifrados e com o `config.json` do
            # firefoxpwa suspenso.
            rows = conn.execute("""
                SELECT DISTINCT ps.app_id
                FROM persona_sites ps
                JOIN personas p ON p.id = ps.persona_id
                WHERE p.enabled = 1 AND p.id != 'all'
                UNION
                SELECT ps.app_id
                FROM persona_sites ps
                WHERE ps.persona_id = 'all'
                  AND NOT EXISTS (
                      SELECT 1 FROM persona_sites o
                      WHERE o.app_id = ps.app_id AND o.persona_id != 'all'
                  )
                  AND EXISTS (
                      SELECT 1 FROM personas WHERE id = 'all' AND enabled = 1
                  )
            """).fetchall()
            active_sites = {r["app_id"] for r in rows} & all_sites

    inactive_sites = all_sites - active_sites

    active_profiles = {
        site_profiles[a] for a in active_sites if site_profiles.get(a)
    }
    inactive_profiles = {
        site_profiles[i] for i in inactive_sites
        if site_profiles.get(i) and site_profiles[i] not in active_profiles
    }

    return EffectiveState(
        active_sites=frozenset(active_sites),
        inactive_sites=frozenset(inactive_sites),
        active_profiles=frozenset(active_profiles),
        inactive_profiles=frozenset(inactive_profiles),
        install_mode=install_mode,
        site_profiles=site_profiles,
        site_names=site_names,
    )


def plan_actions(state: EffectiveState) -> ActionPlan:
    """Compara o estado desejado com o filesystem (idempotente, read-only)."""
    from pwm import profiles_io
    from pwm.desktop import SUFFIX_HIDDEN, SUFFIX_VISIBLE, find_desktop

    plan = ActionPlan()

    for pid in sorted(state.inactive_profiles):
        d = profiles_io.profile_path(pid)
        if d.is_dir():
            plan.encrypt_profiles.append(pid)

    for pid in sorted(state.active_profiles):
        aes = profiles_io.archive_path(pid)
        if aes.exists():
            plan.decrypt_profiles.append(pid)

    # `find_desktop` resolve o prefixo real FFPWA-<app_id>
    for app_id in sorted(state.inactive_sites):
        found = find_desktop(app_id)
        if found is not None and found.suffix == SUFFIX_VISIBLE:
            plan.hide_sites.append(app_id)

    for app_id in sorted(state.active_sites):
        found = find_desktop(app_id)
        if found is not None and found.suffix == SUFFIX_HIDDEN:
            plan.show_sites.append(app_id)

    return plan


# ------------------------------------------------------------------
# Fase 6: pendências (app em uso) + aplicação do plano
# ------------------------------------------------------------------

PENDING_KEY = "pending_lock"


@dataclass
class ApplyReport:
    locked: list[str] = field(default_factory=list)
    unlocked: list[str] = field(default_factory=list)
    hidden: list[str] = field(default_factory=list)
    shown: list[str] = field(default_factory=list)
    pending: list[dict] = field(default_factory=list)
    failed: list[dict] = field(default_factory=list)


def _get_raw_pending() -> list[dict]:
    """Itens persistidos, sem enriquecimento (uso interno de mutação)."""
    state = get_runtime_state(PENDING_KEY)
    return list(state.get("items", [])) if state else []


def get_pending() -> list[dict]:
    """Pendências com nome humano e estado de uso atualizados (F9-D5).

    Itens legados (gravados antes do Fase 8) não têm `label`/`apps`; aqui
    fazemos backfill a partir do DB para o UI/CLI nunca exibir o ULID da
    pasta. `in_use` é sempre recalculado (estado volátil).
    """
    from pwm import profiles_io

    items = _get_raw_pending()
    if not items:
        return []

    state = compute_effective_state()

    # F10-D6: perfil ATIVO não é pendência (não precisa ser criptografado).
    # Podar aqui evita pendências obsoletas após um lock total de shutdown.
    kept = [raw for raw in items if raw["id"] not in state.active_profiles]
    if len(kept) != len(items):
        _set_pending(kept)

    enriched: list[dict] = []
    for raw in kept:
        item = dict(raw)
        if not item.get("apps") or not item.get("label"):
            meta = _profile_meta(state, item["id"])
            item.setdefault("profile_id", item["id"])
            item["apps"] = meta["apps"]
            item["label"] = meta["label"]
        item["in_use"] = profiles_io.is_profile_in_use(item["id"])
        enriched.append(item)
    return enriched


def _set_pending(items: list[dict]) -> None:
    from pwm.db import set_runtime_state

    set_runtime_state(PENDING_KEY, {"items": items})


def _add_pending(
    kind: str,
    entity_id: str,
    app_id: str | None,
    reason: str,
    extra: dict | None = None,
) -> None:
    import datetime as _dt

    items = [
        i for i in _get_raw_pending()
        if not (i["kind"] == kind and i["id"] == entity_id)
    ]
    item = {
        "kind": kind,
        "id": entity_id,
        "app_id": app_id,
        "reason": reason,
        "since": _dt.datetime.now(_dt.UTC).isoformat(),
    }
    if extra:
        item.update(extra)
    items.append(item)
    _set_pending(items)


def _remove_pending(entity_id: str) -> None:
    _set_pending([i for i in _get_raw_pending() if i["id"] != entity_id])


def clear_pending() -> None:
    _set_pending([])


def _sites_for_profile(state: EffectiveState, profile_id: str) -> list[str]:
    return [
        app_id for app_id, pid in state.site_profiles.items() if pid == profile_id
    ]


def _profile_meta(state: EffectiveState, profile_id: str) -> dict:
    """Metadados legíveis de um profile pendente (Fase 8, decisão F8-D3).

    Carrega `label` (nomes humanos dos PWAs) + `apps` para a UI exibir o que
    o usuário precisa fechar, sem expor o ULID da pasta.
    """
    apps = _sites_for_profile(state, profile_id)
    entries = [
        {"app_id": a, "name": state.site_names.get(a, a) or a} for a in apps
    ]
    names = [e["name"] for e in entries]
    return {
        "profile_id": profile_id,
        "apps": entries,
        "label": ", ".join(names) if names else profile_id,
    }


def apply_state(
    state: EffectiveState | None = None,
    vault_key: bytes | None = None,
    force: bool = False,
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> ApplyReport:
    """Executa o plano efetivo: cripto dos profiles reais + visibilidade .desktop.

    Decisão D4 (Fase 8, F8-D2): app em uso adia SOMENTE a criptografia; a
    entrada de menu é ocultada imediatamente. Pendências carregam nome
    humano (F8-D3) e `pwm retry`/botão da UI reaplicam depois.

    Fase 10 (F10-D7): `progress_cb(done, total, msg)` reporta o avanço de
    descriptografia/criptografia para o SSE da UI.

    Fase 11 (F11-D1): a operação inteira roda sob `profile_ops()` — toggle,
    SSE /actions/apply, retry e shutdown não podem empacotar/apagar o mesmo
    profile em paralelo (era a causa da perda de cookies/logins).
    """
    from pwm import profiles_io
    from pwm.desktop import toggle_visibility
    from pwm.oplock import profile_ops

    state = state or compute_effective_state()
    report = ApplyReport()

    with profile_ops():
        inactive_ids = sorted(state.inactive_profiles)
        active_ids = sorted(state.active_profiles)
        total = len(inactive_ids) + len(active_ids)
        done = 0

        def _progress(message: str) -> None:
            nonlocal done
            if progress_cb:
                progress_cb(done, total, message)
            done += 1

        # Em modo instalação inactive_profiles/inactive_sites são vazios, então
        # o plano naturalmente só descriptografa/exibe tudo (sem early-return).

        # 1. Criptografa profiles inativos (com pendência se em uso)
        if vault_key is not None:
            from pwm.session import lock_profile

            for pid in inactive_ids:
                _progress(f"Criptografando {pid}...")
                if not profiles_io.profile_path(pid).is_dir():
                    continue
                try:
                    res = lock_profile(pid, vault_key, force=force)
                except Exception as e:  # noqa: BLE001 — reporta por perfil
                    report.failed.append({"id": pid, "error": str(e)})
                    continue
                if res.status == "locked":
                    report.locked.append(pid)
                    _remove_pending(pid)
                elif res.status in ("pending", "conflict"):
                    meta = _profile_meta(state, pid)
                    _add_pending("profile", pid, None, res.reason, extra=meta)
                    report.pending.append({"id": pid, "reason": res.reason, **meta})

            for pid in active_ids:
                _progress(f"Descriptografando {pid}...")
                try:
                    from pwm.session import unlock_profile

                    res = unlock_profile(pid, vault_key)
                    if res.status == "unlocked":
                        report.unlocked.append(pid)
                    _remove_pending(pid)
                except Exception as e:  # noqa: BLE001
                    report.failed.append({"id": pid, "error": str(e)})

        # 2. Visibilidade .desktop (oculta SEMPRE — decisão D4: mesmo em uso)
        for app_id in state.inactive_sites:
            try:
                result = toggle_visibility(app_id, hide=True)
                report.hidden.append(app_id)
                _ = result
            except FileNotFoundError:
                pass  # site sem .desktop instalado: nada a ocultar
            except Exception as e:  # noqa: BLE001
                report.failed.append({"id": app_id, "error": str(e)})

        for app_id in state.active_sites:
            try:
                toggle_visibility(app_id, hide=False)
                report.shown.append(app_id)
            except FileNotFoundError:
                pass
            except Exception as e:  # noqa: BLE001
                report.failed.append({"id": app_id, "error": str(e)})

        # 3. Catalog lock (F9-D1): reflete inativos no catálogo do firefoxpwa,
        #    fazendo a lista do Firefox PWA/CLI convergir e impedindo que um PWA
        #    suspenso recrie uma pasta vazia ao ser lançado.
        try:
            from pwm import catalog

            catalog.apply_catalog(state.inactive_sites)
        except Exception as e:  # noqa: BLE001 — catálogo é best-effort
            report.failed.append({"id": "catalog", "error": str(e)})

    log.info(
        "apply_state: %d locked, %d unlocked, %d hidden, %d shown, %d pending",
        len(report.locked), len(report.unlocked),
        len(report.hidden), len(report.shown), len(report.pending),
    )
    return report



def retry_pending(vault_key: bytes | None = None, force: bool = False) -> ApplyReport:
    """Reavalia pendências após o usuário fechar o app."""
    if not _get_raw_pending():
        return ApplyReport()
    return apply_state(compute_effective_state(), vault_key, force=force)


def lock_all(
    vault_key: bytes,
    force: bool = False,
    progress_cb: Callable[[int, int, str], None] | None = None,
    deadline_seconds: float | None = None,
) -> dict:
    """Encerramento de sessão: criptografa TODOS os profiles reais e oculta o menu.

    Fase 11 (F11-D1): delega para `_lock_all_locked` sob `profile_ops()` — não
    pode rodar junto com um `apply_state`/toggle sobre os mesmos profiles.
    """
    from pwm.oplock import profile_ops

    with profile_ops():
        return _lock_all_locked(vault_key, force, progress_cb, deadline_seconds)


def _lock_all_locked(
    vault_key: bytes,
    force: bool = False,
    progress_cb: Callable[[int, int, str], None] | None = None,
    deadline_seconds: float | None = None,
) -> dict:
    """Corpo do lock global (caller segura `profile_ops()`).

    Compatível com o payload do SSE (`encrypted`/`failed`/`skipped`). Apps em
    uso viram `skipped` (motivo `in_use`) e entram em `pending_lock`.
    """
    import time

    from pwm.db import managed_profile_ids
    from pwm.desktop import SUFFIX_VISIBLE, find_desktop, toggle_visibility
    from pwm.session import lock_profile

    results: dict[str, list] = {"encrypted": [], "failed": [], "skipped": []}
    state = compute_effective_state()
    clear_pending()

    ids = sorted(managed_profile_ids())
    total = len(ids)
    start = time.monotonic()

    for i, pid in enumerate(ids):
        if deadline_seconds is not None and time.monotonic() - start > deadline_seconds:
            results["skipped"].append({"id": pid, "reason": "deadline"})
            if progress_cb:
                progress_cb(i, total, f"Deadline atingido — pulando {pid}")
            continue

        if progress_cb:
            progress_cb(i, total, f"Criptografando {pid}...")
        try:
            res = lock_profile(pid, vault_key, force=force)
        except Exception as e:  # noqa: BLE001 — batch: reporta por perfil
            results["failed"].append({"id": pid, "error": str(e)})
            continue

        if res.status == "locked":
            results["encrypted"].append(pid)
        elif res.status == "pending":
            results["skipped"].append({"id": pid, "reason": "in_use"})
            _add_pending("profile", pid, None, res.reason, extra=_profile_meta(state, pid))
        elif res.status == "conflict":
            results["skipped"].append({"id": pid, "reason": "archive_exists"})
            _add_pending("profile", pid, None, res.reason, extra=_profile_meta(state, pid))

    # Oculta TODAS as entradas de menu (decisão D4: mesmo as de profiles em uso)
    for app_id, pid in state.site_profiles.items():
        found = find_desktop(app_id)
        if found is None or found.suffix != SUFFIX_VISIBLE:
            continue
        try:
            toggle_visibility(app_id, hide=True)
        except Exception as e:  # noqa: BLE001
            results["failed"].append({"id": app_id, "error": str(e)})

    # Catalog lock total (F9-D1): todos os sites saem do catálogo do firefoxpwa
    try:
        from pwm import catalog

        catalog.apply_catalog(state.site_profiles.keys())
    except Exception as e:  # noqa: BLE001 — catálogo é best-effort
        results["failed"].append({"id": "catalog", "error": str(e)})

    log.info(
        "lock_all: %d criptografados, %d falhas, %d pulados",
        len(results["encrypted"]), len(results["failed"]), len(results["skipped"]),
    )
    return results
