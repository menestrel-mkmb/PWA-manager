"""Scripts declarativos da aba Scripts (docs/scripts-tab.md).

Cada script é um título + descrição + lista de prefs `{key, value}` aplicadas
ao `user.js`. A fonte da verdade é o arquivo no disco (D4): o status é lido
do `user.js` de cada site e toda mutação é idempotente.

Alvos (D1): perfis reais dos sites + linha fixa do template do firefoxpwa.
Indisponíveis (D2): perfil cifrado/ausente são pulados com razão. Perfil em
USO não bloqueia mais (docs/refactor-async-life-cycles.md, §2.3): `user.js` só
é lido na inicialização do Firefox, então gravar com o PWA aberto é seguro —
o efeito chega no reinício. O status expõe `in_use` só para a UI avisar.
"""
from __future__ import annotations

import json
import secrets
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pwm import external, profiles_io
from pwm.db import get_connection
from pwm.errors import PwmError
from pwm.logging_config import get_logger
from pwm.oplock import profile_ops
from pwm.userjs import (
    STATUS_MISSING,
    STATUS_NO_FILE,
    find_conflicts,
    remove_prefs,
    render_pref_value,
    set_prefs,
    status_prefs,
)

log = get_logger("scripts")

# Pseudo-alvo fixo da aba (linha "Template — perfis novos")
TEMPLATE_TARGET = "__template__"


class ScriptError(PwmError, ValueError):
    """Dados de script inválidos — o adapter converte em 400."""

    code = "scripts.invalid_request"
    default_message = "Dados de script inválidos."


class ScriptNotFound(PwmError, LookupError):
    """Script inexistente — o adapter converte em 404."""

    code = "scripts.not_found"
    default_message = "Script não encontrado."


# ------------------------------------------------------------------ CRUD


def normalize_prefs(prefs: Any) -> list[dict]:
    """Valida/normaliza a lista de prefs de um script (bool | int | str)."""
    if not isinstance(prefs, list) or not prefs:
        raise ScriptError(code="scripts.prefs.required")
    out: list[dict] = []
    seen: set[str] = set()
    for i, item in enumerate(prefs, start=1):
        if not isinstance(item, dict):
            raise ScriptError(
                code="scripts.pref.invalid_object", params={"index": i}
            )
        key = item.get("key")
        value = item.get("value")
        if not isinstance(key, str) or not key.strip():
            raise ScriptError(
                code="scripts.pref.empty_key", params={"index": i}
            )
        key = key.strip()
        if key in seen:
            raise ScriptError(
                code="scripts.pref.duplicate_key", params={"key": key}
            )
        seen.add(key)
        if not isinstance(value, (bool, int, str)):
            raise ScriptError(
                code="scripts.pref.invalid_value", params={"key": key}
            )
        try:
            render_pref_value(value)
        except TypeError as e:
            raise ScriptError(
                code="scripts.pref.render_failed", params={"key": key}
            ) from e
        out.append({"key": key, "value": value})
    return out


def _to_script(row: Any) -> dict:
    return {
        "id": row["id"],
        "title": row["title"],
        "description": row["description"],
        "prefs": json.loads(row["prefs"]),
        "sort_order": row["sort_order"],
    }


def _prefs_map(script: dict) -> dict[str, Any]:
    return {p["key"]: p["value"] for p in script["prefs"]}


def list_scripts() -> list[dict]:
    """Lista A→Z por título (case-insensitive); `sort_order` é legacy."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM scripts ORDER BY title COLLATE NOCASE, sort_order"
        ).fetchall()
    return [_to_script(r) for r in rows]


def get_script(script_id: str) -> dict | None:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM scripts WHERE id = ?", (script_id,)
        ).fetchone()
    return _to_script(row) if row else None


def all_site_ids() -> list[str]:
    with get_connection() as conn:
        return [
            r["app_id"]
            for r in conn.execute(
                "SELECT app_id FROM sites ORDER BY name COLLATE NOCASE"
            ).fetchall()
        ]


def _require(script_id: str) -> dict:
    script = get_script(script_id)
    if script is None:
        raise ScriptNotFound(params={"id": script_id})
    return script


def create_script(title: str, description: str, prefs: Any) -> dict:
    title = (title or "").strip()
    if not title:
        raise ScriptError(code="scripts.title_required")
    clean = normalize_prefs(prefs)
    script_id = secrets.token_hex(6)
    with get_connection() as conn:
        next_order = conn.execute(
            "SELECT COALESCE(MAX(sort_order) + 1, 1) FROM scripts"
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO scripts (id, title, description, prefs, sort_order)"
            " VALUES (?, ?, ?, ?, ?)",
            (script_id, title, (description or "").strip(), json.dumps(clean), next_order),
        )
    return _require(script_id)


def update_script(
    script_id: str,
    title: str,
    description: str,
    prefs: Any,
) -> dict:
    _require(script_id)
    title = (title or "").strip()
    if not title:
        raise ScriptError(code="scripts.title_required")
    clean = normalize_prefs(prefs)
    with get_connection() as conn:
        conn.execute(
            "UPDATE scripts SET title = ?, description = ?, prefs = ?,"
            " updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (title, (description or "").strip(), json.dumps(clean), script_id),
        )
    return _require(script_id)


def delete_script(script_id: str) -> bool:
    _require(script_id)
    with get_connection() as conn:
        cur = conn.execute("DELETE FROM scripts WHERE id = ?", (script_id,))
        deleted = cur.rowcount > 0
    return deleted


# --------------------------------------------------------- export/import (v1.1)

EXPORT_FORMAT = "pwm-scripts"
EXPORT_VERSION = 1


def export_scripts() -> dict:
    """Payload portátil da lista (E1 de docs/scripts-tab-enhanced.md).

    Conteúdo NÃO sensível: JSON puro, sem criptografia — serve para
    `pwm script export`, `GET /api/scripts/export` e o bundle rescue.
    """
    return {
        "format": EXPORT_FORMAT,
        "version": EXPORT_VERSION,
        "exported_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "scripts": list_scripts(),
    }


def _validate_import_entry(entry: Any, index: int) -> dict:
    """Valida UMA entrada do payload; erros apontam o índice (`Entrada #N`)."""
    if not isinstance(entry, dict):
        raise ScriptError(
            code="scripts.entry.invalid_object", params={"index": index}
        )
    if not isinstance(entry.get("title"), str) or not entry["title"].strip():
        raise ScriptError(
            code="scripts.entry.title_required", params={"index": index}
        )
    try:
        prefs = normalize_prefs(entry.get("prefs"))
    except ScriptError as e:
        raise ScriptError(
            code="scripts.entry.prefs_invalid", params={"index": index}
        ) from e
    sid = entry.get("id")
    if sid is not None and not isinstance(sid, str):
        raise ScriptError(
            code="scripts.entry.id_text", params={"index": index}
        )
    description = entry.get("description", "")
    if not isinstance(description, str):
        raise ScriptError(
            code="scripts.entry.description_text", params={"index": index}
        )
    order = entry.get("sort_order")
    if order is not None and (isinstance(order, bool) or not isinstance(order, int)):
        raise ScriptError(
            code="scripts.entry.sort_integer", params={"index": index}
        )
    return {
        "id": (sid or "").strip(),
        "title": entry["title"].strip(),
        "description": description.strip(),
        "prefs": prefs,
        "sort_order": order,
    }


def import_scripts(payload: Any, *, replace: bool = False) -> dict:
    """Merge (upsert por id) ou replace da lista a partir do payload JSON.

    - merge (default): entradas existentes são sobrescritas pelo id, as
      demais permanecem intactas;
    - `replace=True`: os não listados são removidos (seeds saem se o arquivo
      não os trouxer — E7);
    - id duplicado NO arquivo → `ScriptError` (export nunca gera; arquivo
      editado à mão é erro do usuário, último não deve "vencer" em silêncio).

    Retorna `{created, updated, removed}`.
    """
    if not isinstance(payload, dict):
        raise ScriptError(code="scripts.payload.invalid")
    if payload.get("format") != EXPORT_FORMAT:
        raise ScriptError(
            code="scripts.format_unknown",
            params={"format": payload.get("format")},
        )
    if payload.get("version") != EXPORT_VERSION:
        raise ScriptError(
            code="scripts.version_unsupported",
            params={"version": payload.get("version")},
        )
    raw = payload.get("scripts")
    if not isinstance(raw, list):
        raise ScriptError(code="scripts.payload.scripts_missing")

    entries = [_validate_import_entry(e, i) for i, e in enumerate(raw, start=1)]

    created = updated = removed = 0
    with get_connection() as conn:
        existing = {
            r["id"] for r in conn.execute("SELECT id FROM scripts").fetchall()
        }
        next_order = conn.execute(
            "SELECT COALESCE(MAX(sort_order) + 1, 1) FROM scripts"
        ).fetchone()[0]
        # Passo 1 (só leitura): resolve ids e rejeita duplicatas ANTES de
        # qualquer escrita (get_connection autocomita por statement).
        seen: set[str] = set()
        plan: list[tuple[str, dict, int]] = []
        for entry in entries:
            sid = entry["id"]
            if not sid:
                while True:
                    sid = secrets.token_hex(6)
                    if sid not in existing and sid not in seen:
                        break
            if sid in seen:
                raise ScriptError(
                    code="scripts.id.duplicate", params={"id": sid}
                )
            seen.add(sid)
            order = entry["sort_order"]
            if order is None:
                order = next_order
                next_order += 1
            plan.append((sid, entry, order))
        # Passo 2: upsert
        for sid, entry, order in plan:
            conn.execute(
                "INSERT INTO scripts (id, title, description, prefs, sort_order)"
                " VALUES (?, ?, ?, ?, ?)"
                " ON CONFLICT(id) DO UPDATE SET"
                " title = excluded.title,"
                " description = excluded.description,"
                " prefs = excluded.prefs,"
                " sort_order = excluded.sort_order,"
                " updated_at = CURRENT_TIMESTAMP",
                (sid, entry["title"], entry["description"],
                 json.dumps(entry["prefs"]), order),
            )
            if sid in existing:
                updated += 1
            else:
                created += 1
        if replace:
            if seen:
                placeholders = ",".join("?" * len(seen))
                cur = conn.execute(
                    f"DELETE FROM scripts WHERE id NOT IN ({placeholders})",
                    sorted(seen),
                )
            else:
                cur = conn.execute("DELETE FROM scripts")
            removed = cur.rowcount

    log.info(
        "Import de scripts (%s): %d criado(s), %d atualizado(s), %d removido(s)",
        "replace" if replace else "merge", created, updated, removed,
    )
    return {"created": created, "updated": updated, "removed": removed}


# ------------------------------------------------------------------ status


def site_status(profile_id: str, prefs: dict[str, Any]) -> tuple[str, str]:
    """`(status, reason)` de um site. Motivo de indisponível em pt-BR.

    Perfil em uso NÃO é indisponível (docs/refactor-async-life-cycles.md,
    §2.3): a escrita em `user.js` é segura com o PWA aberto.
    """
    if not profile_id:
        return "unavailable", "sem profile"
    d = profiles_io.profile_path(profile_id)
    if not d.is_dir():
        if profiles_io.archive_path(profile_id).exists():
            return "unavailable", "criptografado"
        return "unavailable", "perfil ausente"
    st = status_prefs(d / "user.js", prefs)
    return (STATUS_MISSING if st == STATUS_NO_FILE else st), ""


def template_status(prefs: dict[str, Any]) -> dict:
    t = external.template_dir()
    if t is None:
        return {"status": "unavailable", "reason": "sem template"}
    st = status_prefs(t / "user.js", prefs)
    return {"status": STATUS_MISSING if st == STATUS_NO_FILE else st, "reason": ""}


def script_status(script: dict) -> dict:
    """Status do script em TODOS os sites + o template (linha fixa da aba)."""
    prefs = _prefs_map(script)
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT app_id, name, profile_id FROM sites"
            " ORDER BY name COLLATE NOCASE"
        ).fetchall()
    items = []
    for r in rows:
        status, reason = site_status(r["profile_id"], prefs)
        items.append({
            "app_id": r["app_id"],
            "name": r["name"],
            "profile_id": r["profile_id"],
            "status": status,
            "reason": reason,
            "in_use": bool(
                r["profile_id"]
                and profiles_io.is_profile_in_use(r["profile_id"])
            ),
        })
    return {"items": items, "template": template_status(prefs)}


# ------------------------------------------------------------------ mutação


def _mutate(
    script: dict,
    app_ids: list[str],
    include_template: bool,
    *,
    add: bool,
) -> dict:
    """Aplica (ou remove) as prefs do script nos alvos selecionados.

    Retorna `{applied, skipped, failed, template}` — cada skipped tem o
    motivo em pt-BR (cifrado/ausente/…). Idempotente: alvo já no estado
    desejado é contado como aplicado sem tocar nos bytes.
    """
    prefs = _prefs_map(script)
    verb = "Aplicando" if add else "Removendo"
    external.assert_writable(profiles_io.REAL_PROFILES_DIR)

    result: dict[str, Any] = {"applied": [], "skipped": [], "failed": [], "template": None}
    if not app_ids and not include_template:
        return result

    with get_connection() as conn:
        rows = {}
        if app_ids:
            placeholders = ",".join("?" * len(app_ids))
            for r in conn.execute(
                f"SELECT app_id, name, profile_id FROM sites"
                f" WHERE app_id IN ({placeholders})",
                list(app_ids),
            ).fetchall():
                rows[r["app_id"]] = r

    with profile_ops():
        for app_id in app_ids:
            row = rows.get(app_id)
            if row is None:
                result["skipped"].append({"id": app_id, "reason": "site desconhecido"})
                continue
            status, reason = site_status(row["profile_id"], prefs)
            if status == "unavailable":
                result["skipped"].append({"id": app_id, "reason": reason})
                continue
            path = profiles_io.profile_path(row["profile_id"]) / "user.js"
            try:
                if add:
                    set_prefs(path, prefs)
                else:
                    remove_prefs(path, set(prefs))
                result["applied"].append(app_id)
            except Exception as e:  # noqa: BLE001 — batch: um falho não derruba os demais
                log.warning("%s falhou em %s: %s", verb, row["app_id"], e)
                result["failed"].append({"id": app_id, "error": str(e)})

        if include_template:
            t = external.template_dir()
            if t is None:
                result["template"] = {"status": "skipped", "reason": "sem template"}
            else:
                try:
                    external.assert_writable(t)
                    if add:
                        set_prefs(t / "user.js", prefs)
                    else:
                        remove_prefs(t / "user.js", set(prefs))
                    result["template"] = {"status": "ok"}
                except Exception as e:  # noqa: BLE001
                    log.warning("%s falhou no template: %s", verb, e)
                    result["template"] = {"status": "failed", "reason": str(e)}

    log.info(
        "%s script '%s': %d ok, %d pulado(s), %d falha(s)",
        verb, script["title"], len(result["applied"]),
        len(result["skipped"]), len(result["failed"]),
    )
    return result


def apply_script(
    script: dict, app_ids: list[str], include_template: bool = False
) -> dict:
    return _mutate(script, app_ids, include_template, add=True)


def remove_from_script(
    script: dict, app_ids: list[str], include_template: bool = False
) -> dict:
    return _mutate(script, app_ids, include_template, add=False)


# ------------------------------------------------------------------ doctor


def doctor(profile: str | None = None) -> list[dict]:
    """Varre TODAS as chaves de `user.js` procurando conflitos (B1 do v2).

    Só disco (perfis reais + template), sem DB e sem rede. `profile` filtra
    por ULID do perfil (template fica de fora). Retorna
    `[{where, conflicts: [{key, occurrences}]}]` — lista vazia = limpo.
    """
    entries: list[tuple[str, Path]] = []
    root = profiles_io.REAL_PROFILES_DIR
    if root.is_dir():
        for d in sorted(root.iterdir()):
            if d.is_dir() and (profile is None or d.name == profile):
                entries.append((d.name, d / "user.js"))
    if profile is None:
        t = external.template_dir()
        if t is not None:
            entries.append((TEMPLATE_TARGET, t / "user.js"))
    report: list[dict] = []
    for where, user_js in entries:
        conflicts = find_conflicts(user_js)
        if conflicts:
            report.append({"where": where, "conflicts": conflicts})
    return report
