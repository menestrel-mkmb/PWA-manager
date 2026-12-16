"""Tradução das mensagens de progresso do apply/lock.

Os produtores ainda emitem texto humano; este módulo é o ponto único que
mapeia o texto para uma chave estável do catálogo.
"""
from __future__ import annotations

import re
from typing import Any

from pwm.i18n import tr_map

# shortcut: mapeia o texto canônico en-US que effective/session emitem; trocar
# por eventos {key, params} quando os produtores forem refatorados.
_PATTERNS: tuple[tuple[re.Pattern[str], str, str], ...] = (
    (re.compile(r"^Encrypting (.+)\.\.\.$"), "progress.encrypting", "label"),
    (
        re.compile(r"^Decrypting (.+)\.\.\.$"),
        "progress.decrypting",
        "label",
    ),
    (
        re.compile(r"^Deadline reached — skipping (.+)$"),
        "progress.deadline_skipped",
        "label",
    ),
    (
        re.compile(r"^Changes detected — replanning \(round (\d+)\)\.\.\.$"),
        "progress.replanning",
        "round",
    ),
)

_EXACT = {
    "Starting reconciliation...": ("progress.starting", {}),
    "Changes detected — replanning...": (
        "progress.replanning_plain",
        {},
    ),
}


def progress_key(message: str) -> tuple[str, dict[str, Any]] | None:
    """Mapeia uma mensagem de progresso para (chave, params)."""
    for pattern, key, param in _PATTERNS:
        match = pattern.match(message)
        if match:
            return key, {param: match.group(1)}
    return _EXACT.get(message)


def localize_progress(message: str, lang: str | None) -> str:
    """Traduz uma mensagem de progresso; texto desconhecido passa intacto."""
    mapped = progress_key(message)
    if mapped is None:
        return message
    key, params = mapped
    return tr_map(key, lang, params)
