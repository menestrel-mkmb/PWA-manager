"""Perfis reais do runtime firefoxpwa: visão de Perfis e extração dedicada.

A fonte da verdade é o `config.json` do firefoxpwa (chaves `profiles` e
`sites`). Extrair um PWA cria um perfil novo pelo CLI do runtime e move o
MESMO `app_id` para ele no catálogo/config; nenhum dado do perfil antigo é
copiado (o PWA começa com sessão limpa). O perfil antigo e seu conteúdo
ficam intactos.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pwm import catalog, config, firefoxpwa, profiles_io
from pwm.db import get_connection
from pwm.logging_config import get_logger
from pwm.oplock import INTERACTIVE_OPS_TIMEOUT, profile_ops

log = get_logger("runtime_profiles")

BACKUP_SUBDIR = "runtime-profiles"
_CREATED_RE = re.compile(r"Profile created:\s*([0-9A-Z]{26})")


class RuntimeProfileError(Exception):
    """Erro de domínio mapeado para 400/404/409 nas rotas."""

    def __init__(
        self,
        code: str,
        *,
        status: int = 400,
        params: dict[str, Any] | None = None,
    ) -> None:
        self.code = code
        self.status = status
        self.params = params or {}
        super().__init__(code)


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _config_path() -> Path:
    path = firefoxpwa.find_config_path()
    if not path or not path.exists():
        raise RuntimeProfileError("runtime_profiles.config_missing", status=409)
    return path


def _read_raw(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise RuntimeProfileError(
            "runtime_profiles.config_unreadable", status=409
        ) from e
    if not isinstance(data, dict):
        raise RuntimeProfileError("runtime_profiles.config_unreadable", status=409)
    return data


def _site_view(app_id: str, entry: Any) -> dict[str, Any]:
    entry_d = _as_dict(entry)
    cfg = _as_dict(entry_d.get("config"))
    manifest = _as_dict(entry_d.get("manifest"))
    name = (
        cfg.get("name")
        or manifest.get("name")
        or manifest.get("short_name")
        or app_id
    )
    url = (
        cfg.get("document_url")
        or cfg.get("start_url")
        or manifest.get("start_url")
        or ""
    )
    return {"app_id": app_id, "name": name, "url": url}


def _sites_by_profile(data: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    sites = _as_dict(data.get("sites"))
    by_profile: dict[str, list[dict[str, Any]]] = {}
    for app_id, entry in sites.items():
        pid = str(_as_dict(entry).get("profile") or "")
        by_profile.setdefault(pid, []).append(_site_view(app_id, entry))
    for items in by_profile.values():
        items.sort(key=lambda s: (str(s["name"]).casefold(), s["app_id"]))
    return by_profile


def list_profiles() -> list[dict[str, Any]]:
    """Perfis reais do runtime, com contagem/lista de PWAs e badges."""
    data = _read_raw(_config_path())
    profiles = _as_dict(data.get("profiles"))
    by_profile = _sites_by_profile(data)
    profile_ids = list(profiles)
    profile_ids.extend(pid for pid in sorted(by_profile) if pid not in profiles)
    out: list[dict[str, Any]] = []
    for pid in profile_ids:
        meta = _as_dict(profiles.get(pid))
        items = by_profile.get(pid, [])
        is_default = pid == catalog.DEFAULT_PROFILE_ID
        out.append({
            "profile_id": pid,
            "name": meta.get("name") or ("Default" if is_default else pid),
            "description": meta.get("description"),
            "is_default": is_default,
            "shared": len(items) > 1,
            "site_count": len(items),
            "sites": items,
        })
    out.sort(
        key=lambda p: (
            not p["is_default"],
            str(p["name"]).casefold(),
            p["profile_id"],
        )
    )
    return out


def _backup_config(path: Path, app_id: str) -> Path:
    root = config.BACKUP_DIR / BACKUP_SUBDIR
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    dest = root / f"{app_id}-{ts}-{secrets.token_hex(2)}.json"
    shutil.copy2(path, dest)
    os.chmod(dest, 0o600)
    catalog.backup_catalog(path)  # backup integral restaurável do catálogo
    return dest


def _restore_config(path: Path, backup: Path) -> None:
    try:
        catalog.save_catalog(json.loads(backup.read_text(encoding="utf-8")), path)
        log.warning("runtime_profiles: config restored from %s", backup)
    except Exception as e:  # noqa: BLE001 — rollback best-effort
        log.error("runtime_profiles: failed to restore config: %s", e)


def _run_profile_create(name: str, path: Path) -> str:
    """Cria um perfil NOVO vazio pelo CLI do firefoxpwa; retorna o id."""
    exe = firefoxpwa.cli_path()
    if not exe:
        raise RuntimeProfileError("runtime_profiles.cli_missing", status=409)
    env = os.environ.copy()
    # O CLI deriva o data dir de XDG_DATA_HOME; alinhe-o ao config.json
    # quando o caminho segue o layout padrão (<XDG_DATA_HOME>/firefoxpwa).
    if path.name == "config.json" and path.parent.name == "firefoxpwa":
        env["XDG_DATA_HOME"] = str(path.parent.parent)
    before = set(_as_dict(_read_raw(path).get("profiles")))
    try:
        proc = subprocess.run(
            [exe, "profile", "create", f"--name={name}"],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise RuntimeProfileError(
            "runtime_profiles.cli_failed", status=409, params={"error": str(e)}
        ) from e
    if proc.returncode != 0:
        detail = (
            proc.stderr or proc.stdout or "firefoxpwa profile create failed"
        ).strip()
        raise RuntimeProfileError(
            "runtime_profiles.cli_failed",
            status=409,
            params={"error": detail[:300]},
        )
    after_profiles = _as_dict(_read_raw(path).get("profiles"))
    new_ids = set(after_profiles) - before
    m = _CREATED_RE.search(proc.stdout or "")
    if m and m.group(1) in after_profiles:
        return m.group(1)
    if len(new_ids) == 1:
        return next(iter(new_ids))
    raise RuntimeProfileError(
        "runtime_profiles.cli_failed",
        status=409,
        params={"error": "new profile id not found"},
    )


def extract_site_profile(app_id: str, name: str | None = None) -> dict[str, Any]:
    """Move um PWA (mesmo app_id) para um perfil dedicado recém-criado.

    Sem cópia de dados: o perfil antigo fica intacto; o novo nasce vazio.
    Exige o perfil de origem fechado (in_use → 409).
    """
    with profile_ops(timeout=INTERACTIVE_OPS_TIMEOUT):
        path = _config_path()
        data = _read_raw(path)
        sites = _as_dict(data.get("sites"))
        site = sites.get(app_id)
        if not isinstance(site, dict):
            raise RuntimeProfileError("runtime_profiles.site_not_found", status=404)
        old_pid = str(site.get("profile") or "")
        by_profile = _sites_by_profile(data)
        source_count = len(by_profile.get(old_pid, []))
        if old_pid and old_pid != catalog.DEFAULT_PROFILE_ID and source_count <= 1:
            raise RuntimeProfileError(
                "runtime_profiles.already_dedicated", status=409
            )
        if old_pid and profiles_io.is_profile_in_use(old_pid):
            raise RuntimeProfileError(
                "runtime_profiles.in_use", status=409, params={"profile": old_pid}
            )
        new_name = (name or "").strip() or _site_view(app_id, site)["name"]
        backup = _backup_config(path, app_id)
        try:
            new_pid = _run_profile_create(new_name, path)
            data = _read_raw(path)
            profiles = _as_dict(data.get("profiles"))
            if new_pid not in profiles:
                raise RuntimeProfileError(
                    "runtime_profiles.cli_failed",
                    status=409,
                    params={"error": "new profile missing from config"},
                )
            sites = _as_dict(data.get("sites"))
            site = sites.get(app_id)
            if not isinstance(site, dict):
                raise RuntimeProfileError(
                    "runtime_profiles.site_not_found", status=404
                )
            site["profile"] = new_pid
            old_meta = _as_dict(profiles.get(old_pid))
            old_sites = old_meta.get("sites")
            if isinstance(old_sites, list):
                old_meta["sites"] = [s for s in old_sites if s != app_id]
            new_meta = _as_dict(profiles.get(new_pid))
            new_sites = new_meta.get("sites")
            new_list = new_sites if isinstance(new_sites, list) else []
            if app_id not in new_list:
                new_list.append(app_id)
            new_meta["sites"] = new_list
            profiles[new_pid] = new_meta
            catalog.save_catalog(data, path)
            with get_connection() as conn:
                moved = conn.execute(
                    "UPDATE sites SET profile_id = ? WHERE app_id = ?",
                    (new_pid, app_id),
                ).rowcount
        except Exception:
            _restore_config(path, backup)
            raise
        log.info(
            "runtime profile extracted: %s %s -> %s (%s)",
            app_id, old_pid, new_pid, new_name,
        )
        return {
            "status": "extracted",
            "app_id": app_id,
            "profile_id": new_pid,
            "name": new_name,
            "source_profile_id": old_pid,
            "source_shared": source_count > 1,
            "backup": str(backup),
            "db_updated": moved > 0,
        }
