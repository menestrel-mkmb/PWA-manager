"""Tradução do backend por código estável.

Códigos são sempre em inglês e slug-safe. Mensagens humanas são resolvidas
pelo catálogo do idioma da requisição; `en-US` é o default e o fallback.
"""
from __future__ import annotations

import json
import re
from functools import cache
from importlib import resources
from typing import Any

DEFAULT_LANG = "en-US"
DEFAULT_LOCALE = "en-us"
_LOCALE_PACKAGE = "pwm.locales"
_PARAM = re.compile(r"\{(\w+)\}")


def normalize_lang(value: str | None) -> str | None:
    """Normaliza um token BCP-47 para um catálogo suportado."""
    if not value:
        return None
    token = value.strip().lower().replace("_", "-")
    if not token:
        return None
    if token == "pt" or token.startswith("pt-"):
        return "pt-BR"
    if token == "en" or token.startswith("en-"):
        return "en-US"
    return None


def _split_accept_language(header: str) -> list[tuple[float, str]]:
    choices: list[tuple[float, str]] = []
    for part in header.split(","):
        pieces = [piece.strip() for piece in part.split(";")]
        if not pieces or not pieces[0]:
            continue
        quality = 1.0
        for piece in pieces[1:]:
            if piece.lower().startswith("q="):
                try:
                    quality = float(piece[2:])
                except ValueError:
                    quality = 0.0
        lang = normalize_lang(pieces[0])
        if lang and quality > 0:
            choices.append((quality, lang))
    return choices


def resolve_lang(accept_language: str | None) -> str:
    """Resolve `Accept-Language` para um idioma suportado.

    Sem header, header inválido ou apenas idiomas desconhecidos → `en-US`.
    """
    if not accept_language:
        return DEFAULT_LANG
    choices = _split_accept_language(accept_language)
    if not choices:
        return DEFAULT_LANG
    choices.sort(key=lambda item: item[0], reverse=True)
    return choices[0][1]


@cache
def catalog(lang: str) -> dict[str, str]:
    """Carrega (e cacheia) o catálogo de um idioma."""
    normalized = normalize_lang(lang) or DEFAULT_LANG
    filename = normalized.lower().replace("-", "-") + ".json"
    try:
        raw = (
            resources.files(_LOCALE_PACKAGE)
            .joinpath(filename)
            .read_text(encoding="utf-8")
        )
    except (FileNotFoundError, ModuleNotFoundError):
        return {}
    return json.loads(raw)


@cache
def available_languages() -> tuple[str, ...]:
    """Lista os idiomas disponíveis por arquivos `*.json` no pacote."""
    try:
        entries = resources.files(_LOCALE_PACKAGE).iterdir()
    except (FileNotFoundError, ModuleNotFoundError):
        return (DEFAULT_LANG,)
    languages = []
    for entry in entries:
        if not entry.name.endswith(".json"):
            continue
        normalized = normalize_lang(entry.name.removesuffix(".json"))
        if normalized:
            languages.append(normalized)
    if DEFAULT_LANG not in languages:
        languages.append(DEFAULT_LANG)
    return tuple(sorted(set(languages)))


def _interpolate(message: str, params: dict[str, Any]) -> str:
    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        return str(params[name]) if name in params else match.group(0)

    return _PARAM.sub(replace, message)


def tr_map(key: str, lang: str | None, params: dict[str, Any] | None) -> str:
    """Variante de `tr` que recebe os parâmetros como dicionário."""
    active = normalize_lang(lang) or DEFAULT_LANG
    message = catalog(active).get(key)
    if message is None and active != DEFAULT_LANG:
        message = catalog(DEFAULT_LANG).get(key)
    if message is None:
        return key
    return _interpolate(message, params or {})


def tr(key: str, lang: str | None = None, **params: Any) -> str:
    """Traduz `key` para `lang`; cai silenciosamente para `en-US`."""
    return tr_map(key, lang, params)


def tr_for_request(request, code: str, params: dict[str, Any] | None = None) -> str:
    """Traduz usando o `Accept-Language` de uma `Request` do FastAPI."""
    header = request.headers.get("accept-language") if request is not None else None
    return tr_map(code, resolve_lang(header), params)
