"""Estado persistido do relatório de auto-resolução e supressões.

Todo o estado mora em `runtime_state` (DB cifrado), portanto acompanha o
índice de quarentena quando o DB é compartilhado entre sistemas.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from pwm.db import get_runtime_state, set_runtime_state

REPORT_KEY = "recovery_auto_report"
FAILURES_KEY = "recovery_auto_failures"
SUPPRESS_KEY = "recovery_auto_suppressed"
REPORT_LIMIT = 100


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _items(key: str) -> list[dict[str, Any]]:
    state = get_runtime_state(key) or {}
    items = state.get("items", [])
    return list(items) if isinstance(items, list) else []


def _save(key: str, items: list[dict[str, Any]]) -> None:
    set_runtime_state(key, {"items": items})


def load_report_items() -> list[dict[str, Any]]:
    return _items(REPORT_KEY)


def pending_report_items() -> list[dict[str, Any]]:
    return [i for i in load_report_items() if not i.get("acknowledged_at")]


def add_report_item(
    *,
    anomaly_type: str,
    action: str,
    entity_id: str,
    entity_name: str = "",
    quarantine_id: str | None = None,
    impact: str = "",
) -> dict[str, Any]:
    items = load_report_items()
    item = {
        "id": uuid.uuid4().hex,
        "ts": _now(),
        "type": anomaly_type,
        "action": action,
        "entity_id": entity_id,
        "entity_name": entity_name,
        "quarantine_id": quarantine_id,
        "impact": impact,
        "acknowledged_at": None,
    }
    items.append(item)
    _save(REPORT_KEY, items[-REPORT_LIMIT:])
    return item


def acknowledge_report() -> int:
    """Marca todos os itens pendentes como lidos. Retorna quantos eram."""
    items = load_report_items()
    now = _now()
    count = 0
    for item in items:
        if not item.get("acknowledged_at"):
            item["acknowledged_at"] = now
            count += 1
    if count:
        _save(REPORT_KEY, items)
    return count


def record_failure(anomaly_type: str, entity_id: str, reason: str) -> None:
    items = [
        i for i in _items(FAILURES_KEY)
        if not (i.get("type") == anomaly_type and i.get("entity_id") == entity_id)
    ]
    items.append({
        "type": anomaly_type,
        "entity_id": entity_id,
        "reason": reason,
        "ts": _now(),
    })
    _save(FAILURES_KEY, items[-REPORT_LIMIT:])


def clear_failure(anomaly_type: str, entity_id: str) -> None:
    items = _items(FAILURES_KEY)
    kept = [
        i for i in items
        if not (i.get("type") == anomaly_type and i.get("entity_id") == entity_id)
    ]
    if len(kept) != len(items):
        _save(FAILURES_KEY, kept)


def failure_for(anomaly_type: str, entity_id: str) -> str | None:
    for item in _items(FAILURES_KEY):
        if item.get("type") == anomaly_type and item.get("entity_id") == entity_id:
            return str(item.get("reason") or "")
    return None


def _suppression_key(anomaly_type: str, entity_id: str) -> str:
    return f"{anomaly_type}:{entity_id}"


def suppress_auto(anomaly_type: str, entity_id: str) -> None:
    items = _items(SUPPRESS_KEY)
    key = _suppression_key(anomaly_type, entity_id)
    if not any(i.get("key") == key for i in items):
        items.append({"key": key, "type": anomaly_type, "entity_id": entity_id})
        _save(SUPPRESS_KEY, items)


def unsuppress_auto(anomaly_type: str, entity_id: str) -> None:
    key = _suppression_key(anomaly_type, entity_id)
    items = _items(SUPPRESS_KEY)
    kept = [i for i in items if i.get("key") != key]
    if len(kept) != len(items):
        _save(SUPPRESS_KEY, kept)


def is_auto_suppressed(anomaly_type: str, entity_id: str) -> bool:
    key = _suppression_key(anomaly_type, entity_id)
    return any(i.get("key") == key for i in _items(SUPPRESS_KEY))


def suppressed_items() -> set[tuple[str, str]]:
    return {
        (str(i.get("type") or ""), str(i.get("entity_id") or ""))
        for i in _items(SUPPRESS_KEY)
    }


def prune_suppressions(active: set[tuple[str, str]]) -> None:
    """Remove supressões de anomalias que já não existem."""
    items = _items(SUPPRESS_KEY)
    kept = [
        i for i in items
        if (str(i.get("type") or ""), str(i.get("entity_id") or "")) in active
    ]
    if len(kept) != len(items):
        _save(SUPPRESS_KEY, kept)
