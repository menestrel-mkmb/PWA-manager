"""Contratos básicos da i18n do backend."""
import json
from importlib import resources

from starlette.requests import Request

from adapter.errors import error_detail
from pwm.i18n import available_languages, catalog, resolve_lang, tr


def _request(accept_language: str | None = None) -> Request:
    headers = []
    if accept_language:
        headers.append((b"accept-language", accept_language.encode()))
    return Request({"type": "http", "headers": headers})


def test_resolve_lang_defaults_and_fallback() -> None:
    assert resolve_lang(None) == "en-US"
    assert resolve_lang("") == "en-US"
    assert resolve_lang("en-US") == "en-US"
    assert resolve_lang("pt-BR") == "pt-BR"
    assert resolve_lang("pt-PT") == "pt-BR"
    assert resolve_lang("fr-FR, en;q=0.8") == "en-US"
    assert resolve_lang("fr-FR") == "en-US"
    assert resolve_lang("pt-BR;q=0.5, en-US;q=0.9") == "en-US"


def test_catalogs_have_same_keys() -> None:
    assert set(available_languages()) >= {"en-US", "pt-BR"}
    assert set(catalog("en-US")) == set(catalog("pt-BR"))


def test_tr_falls_back_to_en_us_and_interpolates() -> None:
    assert tr("request.not_found", "pt-BR") == "Recurso não encontrado."
    assert tr("request.not_found", "en-US") == "Resource not found."
    # chave inexistente no idioma pedido cai no en-US
    assert tr("request.not_found", "fr-FR") == "Resource not found."
    # chave inexistente em ambos devolve o código
    assert tr("missing.code", "pt-BR") == "missing.code"
    assert tr("missing.code", "en-US") == "missing.code"
    assert tr("request.http_error", "en-US") == "Request failed."


def test_error_detail_is_structured_and_localized() -> None:
    en = error_detail(_request("en-US"), "request.not_found")
    pt = error_detail(_request("pt-BR"), "request.not_found")
    default = error_detail(_request(), "request.not_found")

    assert en["code"] == "request.not_found"
    assert en["message"] == "Resource not found."
    assert en["params"] == {}
    assert pt["message"] == "Recurso não encontrado."
    assert default["message"] == "Resource not found."


def test_error_detail_preserves_extras_and_hint() -> None:
    detail = error_detail(
        _request("en-US"),
        "vault.precondition_failed",
        reason="encrypted_profiles",
        hint_code="vault.precondition.encrypted_profiles.hint",
    )
    assert detail["reason"] == "encrypted_profiles"
    assert "hint" in detail


def test_locale_files_are_package_data() -> None:
    files = resources.files("pwm.locales")
    for name in ("en-us.json", "pt-br.json"):
        assert files.joinpath(name).is_file()
        json.loads(files.joinpath(name).read_text(encoding="utf-8"))
