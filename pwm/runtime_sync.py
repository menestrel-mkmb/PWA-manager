"""Sincronização automática entre o runtime firefoxpwa e a tabela `sites`.

O runtime é a verdade sobre PWAs instalados; o DB guarda metadados e os
vínculos explícitos de persona (sites sem persona ficam sempre ativos). O
sync é bidirecional: novos PWAs entram, PWAs removidos externamente saem e
viram um evento no histórico recente (com suporte a reinstall). Suspensões
intencionais do catálogo (personas desativadas) são preservadas.
"""
from __future__ import annotations

import json
import secrets
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pwm.db import get_connection, get_runtime_state, set_runtime_state
from pwm.logging_config import get_logger

log = get_logger("runtime_sync")

EVENTS_KEY = "runtime_sync_events"
EVENTS_LIMIT = 30


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def load_events() -> list[dict]:
    state = get_runtime_state(EVENTS_KEY) or {}
    items = state.get("items", [])
    return list(items) if isinstance(items, list) else []


def save_events(items: list[dict]) -> None:
    set_runtime_state(EVENTS_KEY, {"items": items[-EVENTS_LIMIT:]})


def _append_events(new_events: list[dict]) -> None:
    if not new_events:
        return
    items = load_events()
    items.extend(new_events)
    save_events(items)


def _site_fields(site_id: str, site_data: dict) -> dict[str, Any]:
    config_block = site_data.get("config") or {}
    manifest_block = site_data.get("manifest") or {}
    name = (
        config_block.get("name")
        or manifest_block.get("name")
        or manifest_block.get("short_name")
        or "Unnamed"
    )
    url = config_block.get("document_url") or manifest_block.get("start_url") or ""
    icon_url = config_block.get("icon_url") or ""
    if not icon_url and manifest_block.get("icons"):
        icon_url = (manifest_block["icons"][0] or {}).get("src", "")
    return {
        "app_id": site_id,
        "profile_id": site_data.get("profile") or "",
        "name": name,
        "url": url,
        "icon_url": icon_url,
    }


def _read_runtime_sites(config_path: Path) -> dict | None:
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError) as e:
        log.warning("runtime sync: unreadable config %s: %s", config_path, e)
        return None
    if not isinstance(raw, dict):
        return None
    sites = raw.get("sites", {})
    return sites if isinstance(sites, dict) else None


def sync_runtime_sites(config_path: Path | None = None) -> dict[str, Any]:
    """Converge `sites` com o config.json do runtime.

    - novos PWAs: UPSERT em `sites` (sem persona => ativos), evento `added`;
    - removidos externamente: apaga `sites`/`persona_sites`/`desktop_files`,
      evento `removed` com metadados e vínculos de persona (para reinstall);
      perfis e pacotes selados NUNCA são apagados aqui;
    - suspensos pelo catálogo (`inactive_sites`) ou com launcher presente
      são preservados (suspensão intencional / rebuild do catálogo).
    """
    from pwm import catalog, firefoxpwa

    path = config_path or firefoxpwa.find_config_path()
    base: dict[str, Any] = {
        "imported": 0,
        "updated": 0,
        "removed": 0,
        "removed_ids": [],
        "added_ids": [],
        "total_in_config": 0,
        "changed": False,
    }
    if not path or not Path(path).exists():
        return {**base, "error": "firefoxpwa config.json not found"}
    raw_sites = _read_runtime_sites(Path(path))
    if raw_sites is None:
        return {**base, "error": "firefoxpwa config.json unreadable"}

    runtime = {sid: _site_fields(sid, data) for sid, data in raw_sites.items()}
    base["total_in_config"] = len(runtime)

    from pwm.effective import compute_effective_state

    inactive_expected = set(compute_effective_state().inactive_sites)
    # Lido ANTES das mutações: candidatos ausentes do runtime que não são
    # suspensão intencional nem têm launcher (uninstall externo real).
    with get_connection() as conn:
        db_rows = {
            r["app_id"]: {
                "app_id": r["app_id"],
                "profile_id": r["profile_id"] or "",
                "name": r["name"],
                "url": r["url"],
                "icon_url": r["icon_url"] or "",
            }
            for r in conn.execute(
                "SELECT app_id, profile_id, name, url, icon_url FROM sites"
            ).fetchall()
        }
    db_ids = set(db_rows)
    runtime_ids = set(runtime)
    new_ids = sorted(runtime_ids - db_ids)
    missing = db_ids - runtime_ids
    keep = (missing & inactive_expected) | catalog.restorable_sites(missing)
    removed_ids = sorted(missing - keep)

    events: list[dict] = []
    added_events: list[dict] = []
    existing_events = load_events()
    removed_by_app = {
        str(e.get("app_id")): e for e in existing_events
        if e.get("kind") == "removed" and not e.get("resolved")
    }
    restored_links = False
    with get_connection() as conn:
        known_personas = {
            str(r["id"])
            for r in conn.execute(
                "SELECT id FROM personas"
                " WHERE id NOT IN ('all', 'temp-new', 'unassigned')"
            ).fetchall()
        }
        for sid in sorted(runtime_ids):
            f = runtime[sid]
            old = db_rows.get(sid)
            if old is not None and all(
                old[k] == f[k]
                for k in ("profile_id", "name", "url", "icon_url")
            ):
                continue
            conn.execute(
                "INSERT INTO sites (app_id, profile_id, name, url, icon_url, source)"
                " VALUES (?, ?, ?, ?, ?, 'imported')"
                " ON CONFLICT(app_id) DO UPDATE SET"
                " profile_id = excluded.profile_id, name = excluded.name,"
                " url = excluded.url, icon_url = excluded.icon_url",
                (
                    sid, f["profile_id"], f["name"], f["url"], f["icon_url"],
                ),
            )
            if old is None:
                base["imported"] += 1
                base["added_ids"].append(sid)
                restored_personas: list[str] = []
                removed_event = removed_by_app.get(sid)
                if removed_event is not None:
                    for pid in removed_event.get("persona_ids", []):
                        if str(pid) in known_personas:
                            conn.execute(
                                "INSERT OR IGNORE INTO persona_sites"
                                " (persona_id, app_id) VALUES (?, ?)",
                                (pid, sid),
                            )
                            restored_personas.append(str(pid))
                    if restored_personas:
                        restored_links = True
                    removed_event["resolved"] = True
                    removed_event["reinstalled_app_id"] = sid
                    removed_event["resolved_at"] = _now()
                    removed_event["restored_persona_ids"] = restored_personas
                added_events.append({
                    "id": secrets.token_hex(6),
                    "kind": "added",
                    "ts": _now(),
                    "app_id": sid,
                    "name": f["name"],
                    "url": f["url"],
                    "icon_url": f["icon_url"],
                    "profile_id": f["profile_id"],
                    "persona_ids": restored_personas,
                })
            else:
                base["updated"] += 1
                base["changed"] = True
        for sid in removed_ids:
            old = db_rows[sid]
            persona_ids = [
                r["persona_id"]
                for r in conn.execute(
                    "SELECT persona_id FROM persona_sites WHERE app_id = ?"
                    " ORDER BY persona_id",
                    (sid,),
                ).fetchall()
            ]
            events.append({
                "id": secrets.token_hex(6),
                "kind": "removed",
                "ts": _now(),
                "app_id": sid,
                "name": old["name"],
                "url": old["url"],
                "icon_url": old["icon_url"],
                "profile_id": old["profile_id"],
                "persona_ids": persona_ids,
                "resolved": False,
            })
            conn.execute("DELETE FROM desktop_files WHERE app_id = ?", (sid,))
            conn.execute("DELETE FROM persona_sites WHERE app_id = ?", (sid,))
            conn.execute("DELETE FROM sites WHERE app_id = ?", (sid,))
            base["removed"] += 1
            base["removed_ids"].append(sid)

    if base["removed"] or any(
        e["kind"] == "added" for e in added_events
    ) or base["changed"]:
        base["changed"] = True
    if new_ids or removed_ids:
        base["changed"] = True
    save_events(existing_events + added_events + events)
    if restored_links:
        try:
            from pwm.effective import set_reconcile_pending

            set_reconcile_pending(True)
        except Exception as e:  # noqa: BLE001
            log.warning("Could not flag reconcile after persona restore: %s", e)

    if removed_ids:
        # Pendências de lock de um perfil que ficou sem sites não fazem mais sentido.
        try:
            from pwm import effective

            removed_profiles = {
                db_rows[sid]["profile_id"]
                for sid in removed_ids
                if db_rows[sid]["profile_id"]
            }
            if removed_profiles:
                with get_connection() as conn:
                    remaining = {
                        r["profile_id"]
                        for r in conn.execute(
                            "SELECT DISTINCT profile_id FROM sites"
                            " WHERE profile_id IS NOT NULL"
                        ).fetchall()
                    }
                stale_profiles = removed_profiles - remaining
                if stale_profiles:
                    raw = effective._get_raw_pending()
                    kept_pending = [
                        i for i in raw if i.get("id") not in stale_profiles
                    ]
                    if len(kept_pending) != len(raw):
                        effective._set_pending(kept_pending)
        except Exception as e:  # noqa: BLE001 — limpeza best-effort
            log.warning("pending cleanup after runtime removal failed: %s", e)

    if base["changed"]:
        try:
            from pwm.merge import publish_config

            publish_config()
        except Exception as e:  # noqa: BLE001 — import/sync nunca derruba
            log.warning("Failed to publish config after runtime sync: %s", e)
    return base


def dismiss_event(event_id: str) -> dict:
    """Remove o evento do histórico; nunca toca em perfil/pacote selado."""
    items = load_events()
    kept = [e for e in items if e.get("id") != event_id]
    if len(kept) == len(items):
        raise FileNotFoundError(f"Event {event_id} not found")
    save_events(kept)
    return {"dismissed": event_id}


def _run_site_install(event: dict) -> str:
    """Executa `firefoxpwa site install` no perfil original; retorna o app_id."""
    import shutil
    import subprocess

    exe = shutil.which("firefoxpwa")
    if not exe:
        raise RuntimeError("firefoxpwa missing")
    url = (event.get("url") or "").strip()
    if not url.startswith(("http://", "https://")):
        raise ValueError("event has no installable URL")
    argv = [
        exe, "site", "install",
        "--document-url", url,
        "--name", event.get("name") or url,
        "--start-url", url,
    ]
    profile = (event.get("profile_id") or "").strip()
    if profile:
        argv += ["--profile", profile]
    if event.get("icon_url"):
        argv += ["--icon-url", event["icon_url"]]
    p = subprocess.run(
        argv, capture_output=True, text=True, timeout=120, check=False
    )
    if p.returncode != 0:
        raise RuntimeError(
            (p.stderr or p.stdout or "firefoxpwa site install failed").strip()
        )
    import re

    m = re.search(r"Web app installed:\s*([A-Z0-9]+)", p.stdout or "")
    if not m:
        raise RuntimeError("firefoxpwa did not report the installed app id")
    return m.group(1)


def reinstall_event(event_id: str) -> dict:
    """Reinstala o PWA removido no mesmo perfil e restaura vínculos de persona."""
    items = load_events()
    event = next((e for e in items if e.get("id") == event_id), None)
    if event is None or event.get("kind") != "removed":
        raise FileNotFoundError(f"Removal event {event_id} not found")
    app_id = _run_site_install(event)
    sync = sync_runtime_sites()
    if sync.get("error"):
        raise RuntimeError(sync["error"])
    persona_ids = [
        p for p in event.get("persona_ids", [])
        if p not in ("all", "temp-new", "unassigned")
    ]
    restored: list[str] = []
    if persona_ids:
        with get_connection() as conn:
            known = {
                r["id"]
                for r in conn.execute("SELECT id FROM personas").fetchall()
            }
            for pid in persona_ids:
                if pid not in known:
                    continue
                conn.execute(
                    "INSERT OR IGNORE INTO persona_sites (persona_id, app_id)"
                    " VALUES (?, ?)",
                    (pid, app_id),
                )
                restored.append(pid)
        if restored:
            from pwm.effective import set_reconcile_pending
            from pwm.merge import publish_config

            publish_config()
            set_reconcile_pending(True)
            sync["changed"] = True
    # Relê o histórico: `sync_runtime_sites()` acabou de anexar o evento
    # `added` do novo app_id e ele não pode ser perdido pelo save.
    latest = load_events()
    target = next((e for e in latest if e.get("id") == event_id), None)
    if target is None:
        target = dict(event)
        latest.append(target)
    target["resolved"] = True
    target["reinstalled_app_id"] = app_id
    target["reinstalled_at"] = _now()
    save_events(latest)
    return {
        "status": "reinstalled",
        "app_id": app_id,
        "profile_id": event.get("profile_id") or "",
        "personas": restored,
    }
