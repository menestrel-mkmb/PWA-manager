"""Envelope único de erro da API, com mensagens localizadas."""
from __future__ import annotations

from typing import Any

from fastapi.responses import JSONResponse

from pwm.i18n import resolve_lang, tr_map


class ApiError(Exception):
    """Erro HTTP human-facing resolvido pelo catálogo de idioma."""

    def __init__(
        self,
        status_code: int,
        code: str,
        *,
        params: dict[str, Any] | None = None,
        hint_code: str | None = None,
        hint_params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        **extra: Any,
    ) -> None:
        self.status_code = status_code
        self.code = code
        self.params = params or {}
        self.hint_code = hint_code
        self.hint_params = hint_params or {}
        self.headers = headers or {}
        self.extra = extra
        super().__init__(code)


def error_detail(
    request,
    code: str,
    *,
    params: dict[str, Any] | None = None,
    hint_code: str | None = None,
    hint_params: dict[str, Any] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """Monta o `detail` localizado, preservando extras existentes."""
    lang = resolve_lang(
        request.headers.get("accept-language") if request is not None else None
    )
    values = params or {}
    detail: dict[str, Any] = {
        "code": code,
        "message": tr_map(code, lang, values),
        "params": values,
    }
    if hint_code:
        detail["hint"] = tr_map(hint_code, lang, hint_params or {})
    detail.update(extra)
    return detail


def error_response(
    request,
    status_code: int,
    code: str,
    *,
    params: dict[str, Any] | None = None,
    hint_code: str | None = None,
    hint_params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    **extra: Any,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={
            "detail": error_detail(
                request,
                code,
                params=params,
                hint_code=hint_code,
                hint_params=hint_params,
                **extra,
            )
        },
        headers=headers,
    )


def response_from_api_error(request, exc: ApiError) -> JSONResponse:
    return error_response(
        request,
        exc.status_code,
        exc.code,
        params=exc.params,
        hint_code=exc.hint_code,
        hint_params=exc.hint_params,
        headers=exc.headers,
        **exc.extra,
    )
