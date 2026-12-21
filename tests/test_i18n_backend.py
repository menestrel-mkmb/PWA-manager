"""Contratos básicos da i18n do backend."""
import json
import re
from importlib import resources
from pathlib import Path

from httpx import ASGITransport, AsyncClient
from starlette.requests import Request

from adapter.errors import error_detail
from adapter.routes.actions import _progress_payload
from pwm.i18n import available_languages, catalog, resolve_lang, tr
from pwm.progress import Progress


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
    assert resolve_lang("pt-BR;q=0") == "en-US"
    assert resolve_lang("pt-BR;q=0, en-US;q=0.5") == "en-US"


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


def _client(api_env, accept_language: str | None = None):
    from adapter.main import app

    headers = {}
    if accept_language:
        headers["Accept-Language"] = accept_language
    return AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers=headers,
    )


async def test_api_default_is_en_us(api_env):
    async with _client(api_env) as c:
        r = await c.post("/api/auth/login", json={"password": "wrong"})
    assert r.status_code == 401
    assert r.json()["detail"]["code"] == "auth.invalid_password"
    assert r.json()["detail"]["message"] == "Incorrect password"


async def test_api_explicit_pt_br(client):
    r = await client.post("/api/auth/login", json={"password": "wrong"})
    assert r.status_code == 401
    assert r.json()["detail"]["code"] == "auth.invalid_password"
    assert r.json()["detail"]["message"] == "Senha incorreta"


async def test_api_explicit_en_us(api_env):
    async with _client(api_env, "en-US") as c:
        r = await c.get("/api/nope")
    assert r.status_code == 404
    assert r.json()["detail"]["code"] == "request.not_found"
    assert r.json()["detail"]["message"] == "Resource not found."


async def test_api_validation_error_is_localized(api_env):
    async with _client(api_env) as c:
        r = await c.post("/api/auth/login", json={})
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "request.validation_error"
    assert r.json()["detail"]["message"] == "Invalid request."
    assert r.json()["detail"]["errors"]


def test_progress_payload_is_structured() -> None:
    en = _progress_payload(
        1, 2, Progress("progress.encrypting", {"label": "Trabalho"}), None, "en-US"
    )
    assert en["message_key"] == "progress.encrypting"
    assert en["params"] == {"label": "Trabalho"}
    assert en["message"] == "Encrypting Trabalho..."

    pt = _progress_payload(
        1, 2, Progress("progress.decrypting", {"label": "Trabalho"}), None, "pt-BR"
    )
    assert pt["message_key"] == "progress.decrypting"
    assert pt["message"] == "Descriptografando Trabalho..."

    starting = _progress_payload(
        0, 0, Progress("progress.starting"), None, "en-US"
    )
    assert starting["message_key"] == "progress.starting"
    assert starting["message"] == "Starting reconciliation..."

    replanning = _progress_payload(
        0, 0, Progress("progress.replanning_plain"), None, "en-US"
    )
    assert replanning["message_key"] == "progress.replanning_plain"
    assert replanning["message"] == "Changes detected — replanning..."

    # Texto legado (persistido antes do refactor) passa intacto.
    unknown = _progress_payload(0, 0, "custom", None, "en-US")
    assert "message_key" not in unknown
    assert unknown["message"] == "custom"


ROOT = Path(__file__).resolve().parents[1]


def test_frontend_sends_accept_language() -> None:
    api = (ROOT / "ui" / "lib" / "api.js").read_text(encoding="utf-8")
    core = (ROOT / "ui" / "lib" / "pwa-manager.js").read_text(encoding="utf-8")
    assert "Accept-Language" in api
    assert "locale.value" in api
    assert "options.headers" in core, "streamSSE não aceita headers adicionais"


def test_routes_do_not_raise_raw_http_exception() -> None:
    offenders = []
    for path in sorted((ROOT / "adapter" / "routes").glob("*.py")):
        src = path.read_text(encoding="utf-8")
        if "HTTPException" in src:
            offenders.append(path.name)
    assert not offenders, f"rotas ainda usam HTTPException: {offenders}"


def test_api_error_codes_exist_in_catalogs() -> None:
    codes = set()
    for path in sorted((ROOT / "adapter").rglob("*.py")):
        src = path.read_text(encoding="utf-8")
        codes.update(re.findall(
            r'ApiError\(\s*\d+\s*,\s*["\']([^"\']+)["\']', src, re.DOTALL
        ))
    for catalog_name in ("en-US", "pt-BR"):
        catalog_keys = set(catalog(catalog_name))
        missing = sorted(code for code in codes if code not in catalog_keys)
        assert not missing, f"códigos sem catálogo em {catalog_name}: {missing}"
