"""Scripts declarativos da aba Scripts (docs/scripts-tab.md).

Cada script é um título + descrição + lista de prefs `{key, value}` aplicadas
ao `user.js`. A fonte da verdade é o arquivo no disco (D4): o status é lido
do `user.js` de cada site e toda mutação é idempotente.

Alvos (D1): perfis reais dos sites + linha fixa do template do firefoxpwa.
Indisponíveis (D2): perfil cifrado/ausente/em uso são pulados com razão.
"""
from __future__ import annotations

import json
import secrets
from typing import Any

from pwm import external, profiles_io
from pwm.db import get_connection
from pwm.logging_config import get_logger
from pwm.oplock import profile_ops
from pwm.userjs import (
    STATUS_MISSING,
    STATUS_NO_FILE,
    remove_prefs,
    render_pref_value,
    set_prefs,
    status_prefs,
)

log = get_logger("scripts")

# Pseudo-alvo fixo da aba (linha "Template — perfis novos")
TEMPLATE_TARGET = "__template__"


class ScriptError(ValueError):
    """Dados de script inválidos — o adapter converte em 400."""


# ------------------------------------------------------------------ CRUD


def normalize_prefs(prefs: Any) -> list[dict]:
    """Valida/normaliza a lista de prefs de um script (bool | int | str)."""
    if not isinstance(prefs, list) or not prefs:
        raise ScriptError("Informe ao menos uma pref")
    out: list[dict] = []
    seen: set[str] = set()
    for i, item in enumerate(prefs, start=1):
        if not isinstance(item, dict):
            raise ScriptError(f"Pref #{i}: esperado objeto {{key, value}}")
        key = item.get("key")
        value = item.get("value")
        if not isinstance(key, str) or not key.strip():
            raise ScriptError(f"Pref #{i}: chave vazia")
        key = key.strip()
        if key in seen:
            raise ScriptError(f"Chave duplicada: {key}")
        seen.add(key)
        if not isinstance(value, (bool, int, str)):
            raise ScriptError(
                f"Pref '{key}': valor deve ser texto, número inteiro ou booleano"
            )
        try:
            render_pref_value(value)
        except TypeError as e:
            raise ScriptError(f"Pref '{key}': {e}") from e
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
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM scripts ORDER BY sort_order, title"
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
        raise LookupError(f"Script '{script_id}' não encontrado")
    return script


def create_script(title: str, description: str, prefs: Any) -> dict:
    title = (title or "").strip()
    if not title:
        raise ScriptError("Título é obrigatório")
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
        raise ScriptError("Título é obrigatório")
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


# ------------------------------------------------------------------ status


def site_status(profile_id: str, prefs: dict[str, Any]) -> tuple[str, str]:
    """`(status, reason)` de um site. Motivo de indisponível em pt-BR."""
    if not profile_id:
        return "unavailable", "sem profile"
    d = profiles_io.profile_path(profile_id)
    if not d.is_dir():
        if profiles_io.archive_path(profile_id).exists():
            return "unavailable", "criptografado"
        return "unavailable", "perfil ausente"
    if profiles_io.is_profile_in_use(profile_id):
        return "unavailable", "em uso"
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
    motivo em pt-BR (criptografado/em uso/…). Idempotente: alvo já no estado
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
                log.warning("%s falhou em %s: %s", verb, row["name"], e)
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
