"""Backup portátil de personas (docs/plans/personas-backup.md).

Envelope `pwm-personas` v1: manifesto de CRUD (personas + sites) com
vínculo opcional site→perfil para restore "recuperável". O namespace de
perfis tratado aqui é o REAL do firefoxpwa (`sites.profile_id` →
`data/real-profiles/<pid>.aes` + `~/.local/share/firefoxpwa/profiles/<pid>/`);
as visões derivadas `all`/`unassigned` (sem linha no DB) e os sites órfãos
ficam de fora — são domínio de sync/vault, não de backup de persona.

O import religa um site a um perfil existente apenas quando o dado local
está comprovado: dir plaintext → link direto; `.aes` → `decrypt_check`
com a chave da sessão/gate (exige unlock); sem dados/chave → skip
reportado, nunca sobrescrevendo vínculo local existente sem prova.
"""
from __future__ import annotations

import shutil
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pwm import config, profiles_io
from pwm.crypto import decrypt_check
from pwm.db import get_connection
from pwm.errors import PwmError
from pwm.logging_config import get_logger
from pwm.paths import InvalidPathError, safe_component

log = get_logger("personas")

EXPORT_FORMAT = "pwm-personas"
EXPORT_VERSION = 1
# Ids reservados: `all`/`temp-new` são legados sintéticos do DB; `unassigned`
# é a segunda visão derivada da UI (sites sem persona real). Nunca persistem.
RESERVED_PERSONA_IDS = ("all", "temp-new", "unassigned")


class PersonaError(PwmError, ValueError):
    """Envelope de persona inválido — o adapter converte em 400."""

    code = "personas.invalid_request"
    default_message = "Invalid persona data."


def ensure_persona_dir(persona_id: str) -> None:
    """Garante o diretório vazio da persona no store gerenciado."""
    persona_id = safe_component(persona_id, field="persona id")
    profiles_dir = config.PROFILES_DIR
    profiles_dir.mkdir(parents=True, exist_ok=True)
    (profiles_dir / persona_id).mkdir(exist_ok=True)


def retire_persona_artifacts(
    persona_id: str, *, vault_key: bytes | None = None
) -> list[Path]:
    """Retira artefatos de `PROFILES_DIR` de uma persona apagada.

    Diretório vazio some; diretório com dados ou `.aes` legado vira Cópia de
    Quarentena cifrada antes de sair do disco. Sem chave, os artefatos ficam
    intactos (nunca viram backup em texto claro). Retorna as cápsulas criadas.
    """
    persona_id = safe_component(persona_id, field="persona id")
    profiles_dir = config.PROFILES_DIR
    dir_path = profiles_dir / persona_id
    aes_path = profiles_dir / f"{persona_id}.aes"
    has_dir = dir_path.is_dir()
    has_aes = aes_path.exists()

    if has_dir and not any(dir_path.iterdir()):
        dir_path.rmdir()
        log.info("Empty persona profile dir removed: %s", persona_id)
        has_dir = False
    if not has_dir and not has_aes:
        return []
    if vault_key is None:
        log.warning(
            "Persona artifacts kept (no vault key to quarantine): %s",
            persona_id,
        )
        return []

    from pwm import quarantine

    sources: list[dict[str, object]] = []
    if has_aes:
        sources.append({
            "kind": "file",
            "root": "profiles",
            "path": f"{persona_id}.aes",
            "source": aes_path,
        })
    if has_dir:
        sources.append({
            "kind": "dir",
            "root": "profiles",
            "path": persona_id,
            "source": dir_path,
        })
    capsule = quarantine.create_capsule(
        vault_key,
        anomaly_type="deleted_persona",
        action="delete",
        entity_id=persona_id,
        entity_name=persona_id,
        origin="manual",
        impact="quarantined",
        path_sources=sources,
    )
    if has_aes:
        aes_path.unlink(missing_ok=True)
    if has_dir:
        shutil.rmtree(dir_path)
    log.info(
        "Persona profile artifacts quarantined: %s (%s)",
        persona_id, capsule["id"],
    )
    return [Path(capsule["path"])]


# --------------------------------------------------------------- export


def _profile_state(profile_id: str) -> str:
    """Estado do profile real no FS (pacote selado ⇒ locked)."""
    if profiles_io.archive_path(profile_id).exists():
        return "locked"
    if profiles_io.profile_path(profile_id).is_dir():
        return "decrypted"
    return "missing"


def export_personas(*, include_profiles: bool = False) -> dict:
    """Payload portátil das personas (não sensível: JSON puro).

    Conteúdo NÃO criptografado — serve para `pwm persona export`,
    `GET /api/personas/export` e o fluxo de backup do catálogo.
    `include_profiles` (backup completo) acrescenta os vínculos
    site→perfil com o estado computado no FS.
    """
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT id, name, enabled, sort_order FROM personas"
            " WHERE id NOT IN ('all', 'temp-new', 'unassigned') ORDER BY sort_order, name"
        ).fetchall()

        personas: list[dict] = []
        site_ids: set[str] = set()
        for r in rows:
            links = conn.execute(
                "SELECT app_id FROM persona_sites WHERE persona_id = ?",
                (r["id"],),
            ).fetchall()
            ids = [link["app_id"] for link in links]
            personas.append({
                "id": r["id"],
                "name": r["name"],
                "enabled": bool(r["enabled"]),
                "sort_order": r["sort_order"],
                "site_ids": ids,
            })
            site_ids.update(ids)

        sites: list[dict] = []
        profiles: list[dict] = []
        for app_id in sorted(site_ids):
            row = conn.execute(
                "SELECT app_id, name, url, icon_url, profile_id FROM sites"
                " WHERE app_id = ?",
                (app_id,),
            ).fetchone()
            if row is None:
                continue
            sites.append({
                "app_id": row["app_id"],
                "name": row["name"],
                "url": row["url"],
                "icon_url": row["icon_url"],
            })
            if include_profiles and (row["profile_id"] or ""):
                profiles.append({
                    "app_id": row["app_id"],
                    "profile_id": row["profile_id"],
                    "state": _profile_state(row["profile_id"]),
                })

    payload: dict[str, Any] = {
        "format": EXPORT_FORMAT,
        "version": EXPORT_VERSION,
        "exported_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "personas": personas,
        "sites": sites,
    }
    if include_profiles:
        payload["profiles"] = profiles
    return payload


# -------------------------------------------------------------- import


def _validate_site_entry(entry: Any, index: int) -> dict:
    """Valida UMA entrada de site do payload; erros apontam o índice."""
    if not isinstance(entry, dict):
        raise PersonaError(code="personas.site.invalid_object", params={"index": index})
    app_id = entry.get("app_id")
    if not isinstance(app_id, str) or not app_id.strip():
        raise PersonaError(
            code="personas.site.app_id_required", params={"index": index}
        )
    fields: dict[str, str] = {}
    for field in ("name", "url", "icon_url"):
        value = entry.get(field)
        if value is not None and not isinstance(value, str):
            raise PersonaError(
                code="personas.site.field_text",
                params={"index": index, "field": field},
            )
        fields[field] = (value or "").strip()
    return {"app_id": app_id.strip(), **fields}


def _validate_persona_entry(entry: Any, index: int) -> dict:
    """Valida UMA entrada de persona do payload."""
    if not isinstance(entry, dict):
        raise PersonaError(
            code="personas.persona.invalid_object", params={"index": index}
        )
    pid = entry.get("id")
    if pid is not None and not isinstance(pid, str):
        raise PersonaError(
            code="personas.persona.id_text", params={"index": index}
        )
    pid = (pid or "").strip()
    if pid in RESERVED_PERSONA_IDS:
        raise PersonaError(
            code="personas.persona.synthetic_all", params={"index": index}
        )
    if pid:
        try:
            pid = safe_component(pid, field="persona id")
        except InvalidPathError as e:
            raise PersonaError(
                code="personas.persona.id_invalid", params={"index": index}
            ) from e
    name = entry.get("name")
    if not isinstance(name, str) or not name.strip():
        raise PersonaError(
            code="personas.persona.name_required", params={"index": index}
        )
    enabled = entry.get("enabled")
    if enabled is not None and not isinstance(enabled, bool):
        raise PersonaError(
            code="personas.persona.enabled_boolean", params={"index": index}
        )
    order = entry.get("sort_order")
    if order is not None and (isinstance(order, bool) or not isinstance(order, int)):
        raise PersonaError(
            code="personas.persona.sort_integer", params={"index": index}
        )
    site_ids = entry.get("site_ids") or []
    if not isinstance(site_ids, list) or not all(isinstance(s, str) for s in site_ids):
        raise PersonaError(
            code="personas.persona.site_ids_list", params={"index": index}
        )
    return {
        "id": pid,
        "name": name.strip(),
        "enabled": bool(enabled) if enabled is not None else False,
        "sort_order": order,
        "site_ids": [s.strip() for s in site_ids if s.strip()],
    }


def _validate_profile_entry(entry: Any, index: int) -> dict:
    """Valida UMA entrada de vínculo site→perfil."""
    if not isinstance(entry, dict):
        raise PersonaError(
            code="personas.profile.invalid_object", params={"index": index}
        )
    app_id = entry.get("app_id")
    profile_id = entry.get("profile_id")
    if not isinstance(app_id, str) or not app_id.strip():
        raise PersonaError(
            code="personas.profile.app_id_required", params={"index": index}
        )
    if not isinstance(profile_id, str) or not profile_id.strip():
        raise PersonaError(
            code="personas.profile.profile_id_required", params={"index": index}
        )
    try:
        profile_id = safe_component(profile_id.strip(), field="profile id")
    except InvalidPathError as e:
        raise PersonaError(
            code="personas.profile.profile_id_invalid", params={"index": index}
        ) from e
    return {"app_id": app_id.strip(), "profile_id": profile_id}


def _link_profile(app_id: str, profile_id: str, key: bytes | None) -> bool:
    """Tenta religar `app_id` ao profile real existente; True se religado."""
    has_dir = profiles_io.profile_path(profile_id).is_dir()
    has_archive = profiles_io.archive_path(profile_id).exists()
    if not has_dir and not has_archive:
        log.info("Link skipped (no local data): %s -> %s", app_id, profile_id)
        return False
    if has_archive:
        if key is None:
            log.warning(
                "Link skipped (no session key): %s -> %s", app_id, profile_id
            )
            return False
        try:
            decrypt_check(profiles_io.archive_path(profile_id), key)
        except Exception as e:  # noqa: BLE001 — prova binária: abre ou não
            log.warning("Link skipped (key does not open %s): %s", profile_id, e)
            return False
    with get_connection() as conn:
        conn.execute(
            "UPDATE sites SET profile_id = ? WHERE app_id = ?",
            (profile_id, app_id),
        )
    return True


def import_personas(
    payload: Any,
    *,
    replace: bool = False,
    key: bytes | None = None,
    protected_ids: set[str] | None = None,
) -> dict:
    """Merge (upsert por id) ou replace do manifesto de personas.

    - merge (default): personas existentes são sobrescritas pelo id, as
      demais permanecem intactas;
    - `replace=True`: personas não listadas são removidas (linhas sintéticas
      legadas `all`/`temp-new` são ignoradas; `protected_ids` preserva ids
      explícitos; sites nunca são removidos);
    - id duplicado NO arquivo → `PersonaError` (export nunca gera; arquivo
      editado à mão é erro do usuário, último não deve "vencer" em
      silêncio);
    - `key`: chave da sessão para verificar `.aes` dos vínculos; ausente,
      vínculos a `.aes` são pulados (dir plaintext religa sem chave).

    Retorna `{created, updated, removed, sites_created, sites_updated,
    linked, unlinked}`.
    """
    if not isinstance(payload, dict):
        raise PersonaError(code="personas.payload.invalid")
    if payload.get("format") != EXPORT_FORMAT:
        raise PersonaError(
            code="personas.format_unknown",
            params={"format": payload.get("format")},
        )
    if payload.get("version") != EXPORT_VERSION:
        raise PersonaError(
            code="personas.version_unsupported",
            params={"version": payload.get("version")},
        )
    raw_personas = payload.get("personas")
    if not isinstance(raw_personas, list):
        raise PersonaError(code="personas.payload.personas_missing")
    raw_sites = payload.get("sites")
    if not isinstance(raw_sites, list):
        raise PersonaError(code="personas.payload.sites_missing")
    raw_profiles = payload.get("profiles") or []
    if not isinstance(raw_profiles, list):
        raise PersonaError(code="personas.payload.profiles_invalid")

    personas = [
        _validate_persona_entry(e, i) for i, e in enumerate(raw_personas, start=1)
    ]
    sites = [_validate_site_entry(e, i) for i, e in enumerate(raw_sites, start=1)]
    profiles = [
        _validate_profile_entry(e, i) for i, e in enumerate(raw_profiles, start=1)
    ]

    site_map: dict[str, dict] = {}
    for s in sites:
        if s["app_id"] in site_map:
            raise PersonaError(
                code="personas.site.duplicate",
                params={"app_id": s["app_id"]},
            )
        site_map[s["app_id"]] = s

    created = updated = removed = 0
    sites_created = sites_updated = 0

    with get_connection() as conn:
        existing_personas = {
            r["id"] for r in conn.execute("SELECT id FROM personas").fetchall()
        }
        existing_sites = {
            r["app_id"] for r in conn.execute("SELECT app_id FROM sites").fetchall()
        }
        next_order = conn.execute(
            "SELECT COALESCE(MAX(sort_order) + 1, 1) FROM personas"
        ).fetchone()[0]

        # Passo 1 (só leitura): resolve ids, rejeita duplicatas e refs
        # desconhecidas ANTES de qualquer escrita (get_connection autocomita
        # por statement — mesmo plano de import_scripts).
        seen: set[str] = set()
        plan: list[tuple[str, dict, int]] = []
        for entry in personas:
            pid = entry["id"]
            if not pid:
                while True:
                    pid = uuid.uuid4().hex[:8]
                    if pid not in existing_personas and pid not in seen:
                        break
            if pid in seen:
                raise PersonaError(
                    code="personas.id.duplicate", params={"id": pid}
                )
            seen.add(pid)
            order = entry["sort_order"]
            if order is None:
                order = next_order
                next_order += 1
            for app_id in entry["site_ids"]:
                if app_id not in site_map and app_id not in existing_sites:
                    raise PersonaError(
                        code="personas.persona.unknown_site",
                        params={"name": entry["name"], "app_id": app_id},
                    )
            plan.append((pid, entry, order))
        for p in profiles:
            if p["app_id"] not in site_map and p["app_id"] not in existing_sites:
                raise PersonaError(
                    code="personas.profile.unknown_site",
                    params={"app_id": p["app_id"]},
                )

        # Passo 2: sites — upsert; em conflito só metadados descritivos
        # mudam (nunca profile_id/source: o vínculo local é sagrado até a
        # Passo 6 comprovar o dado).
        for s in sites:
            if s["app_id"] in existing_sites:
                conn.execute(
                    "UPDATE sites SET name = ?, url = ?, icon_url = ?"
                    " WHERE app_id = ?",
                    (s["name"], s["url"], s["icon_url"], s["app_id"]),
                )
                sites_updated += 1
            else:
                conn.execute(
                    "INSERT INTO sites (app_id, profile_id, name, url, icon_url,"
                    " source) VALUES (?, '', ?, ?, ?, 'imported')",
                    (s["app_id"], s["name"], s["url"], s["icon_url"]),
                )
                sites_created += 1

        # Passo 3: personas — upsert por id + substituição dos vínculos
        for pid, entry, order in plan:
            conn.execute(
                "INSERT INTO personas (id, name, enabled, sort_order)"
                " VALUES (?, ?, ?, ?)"
                " ON CONFLICT(id) DO UPDATE SET name = excluded.name,"
                " enabled = excluded.enabled, sort_order = excluded.sort_order,"
                " updated_at = CURRENT_TIMESTAMP",
                (pid, entry["name"], int(entry["enabled"]), order),
            )
            if pid in existing_personas:
                updated += 1
            else:
                created += 1
            conn.execute("DELETE FROM persona_sites WHERE persona_id = ?", (pid,))
            for app_id in entry["site_ids"]:
                conn.execute(
                    "INSERT OR IGNORE INTO persona_sites (persona_id, app_id)"
                    " VALUES (?, ?)",
                    (pid, app_id),
                )

        # Passo 5: replace — remove personas não listadas (protege `all`;
        # sites nunca saem). `persona_sites` manual porque o FK cascade
        # não está ligado (mesma lição de delete_persona).
        removed_ids: list[str] = []
        if replace:
            keep = sorted(seen | set(protected_ids or ()))
            removed_ids = sorted(existing_personas - set(keep))
            placeholders = ",".join("?" * len(keep))
            cur = conn.execute(
                f"DELETE FROM personas WHERE id NOT IN ({placeholders})", keep
            )
            removed = cur.rowcount
            conn.execute("DELETE FROM persona_sites WHERE persona_id NOT IN"
                         " (SELECT id FROM personas)")

    for pid in removed_ids:
        try:
            retire_persona_artifacts(pid, vault_key=key)
        except (OSError, ValueError) as e:
            log.warning("Persona artifacts not retired (%s): %s", pid, e)

    # Passo 6: vínculos de perfil (fora do bloco: envolve FS + decrypt_check
    # em streaming — pode demorar e nunca deve segurar a conexão).
    linked = 0
    unlinked = 0
    for pid, _entry, _order in plan:
        try:
            ensure_persona_dir(pid)
        except OSError as e:
            log.warning("Persona profile dir not created (%s): %s", pid, e)

    for p in profiles:
        if _link_profile(p["app_id"], p["profile_id"], key):
            linked += 1
        else:
            unlinked += 1

    log.info(
        "Persona import (%s): %d created, %d updated, %d removed,"
        " %d new site(s), %d link(s), %d unlinked",
        "replace" if replace else "merge",
        created, updated, removed, sites_created, linked, unlinked,
    )
    return {
        "created": created,
        "updated": updated,
        "removed": removed,
        "sites_created": sites_created,
        "sites_updated": sites_updated,
        "linked": linked,
        "unlinked": unlinked,
    }
