"""Eventos estruturados de progresso do apply/lock e sua localização.

Os produtores emitem `Progress(key, params)`; a tradução acontece aqui com
`tr_map` no idioma da requisição/CLI. Texto cru é aceito apenas para
marcadores antigos persistidos no DB.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from pwm.i18n import tr_map


@dataclass(frozen=True)
class Progress:
    key: str
    params: dict[str, Any] = field(default_factory=dict)


def localize(event: Progress | str, lang: str | None) -> str:
    """Traduz um evento; texto legado passa intacto."""
    if isinstance(event, str):
        return event
    return tr_map(event.key, lang, event.params)
