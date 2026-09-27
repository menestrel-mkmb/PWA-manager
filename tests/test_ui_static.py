"""Guard da origem da API na UI (docs/runtime-production.md F1.1).

A UI precisa falar **same-origin** com o adapter: a instância pode rodar em
qualquer `PWM_PORT` (multi-user / porta alternativa). Um fallback fixo para
`127.0.0.1:8765` faria a UI de um usuário falar com a instância de OUTRO
usuário na 8765.
"""
from pathlib import Path

API_JS = Path(__file__).resolve().parents[1] / "ui" / "lib" / "api.js"


def test_api_js_runtime_is_same_origin() -> None:
    src = API_JS.read_text(encoding="utf-8")

    assert 'window.location.port === "5173"' in src, (
        "fallback de dev (Vite :5173) ausente"
    )
    assert '"/api"' in src, "BASE_URL precisa ser same-origin"
    # Porta de produção fixa = bug de isolamento entre instâncias
    assert '=== "8765"' not in src, "checagem de porta fixa de produção no api.js"

    # A única URL absoluta é a do branch do Vite dev (nunca em runtime)
    assert src.count("http://127.0.0.1:8765/api") == 1
    assert src.index('window.location.port === "5173"') < src.index(
        "http://127.0.0.1:8765/api"
    )
