"""Erros de domínio com código estável para a borda HTTP."""
from __future__ import annotations

from typing import Any


class PwmError(Exception):
    """Erro de domínio com `code` estável e `params` de interpolação.

    A mensagem padrão continua em pt-BR para não alterar o CLI atual; a API
    ignora o texto e resolve o `code` no catálogo do idioma da requisição.
    """

    code = "internal.unexpected"
    default_message = "Erro inesperado."

    def __init__(
        self,
        message: str | None = None,
        *,
        code: str | None = None,
        params: dict[str, Any] | None = None,
        **extra: Any,
    ) -> None:
        self.code = code or type(self).code
        self.params = params or {}
        self.extra = extra
        super().__init__(message or type(self).default_message)
