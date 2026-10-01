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


# ------------------------------------- modal de sessão expirada (Parte C) ---

UI = Path(__file__).resolve().parents[1] / "ui"
AUTH_JS = UI / "stores" / "auth.js"
APP_JS = UI / "app.js"
EXPIRED_MODAL = UI / "components" / "SessionExpiredModal.js"
DASHBOARD_JS = UI / "components" / "Dashboard.js"
DASHBOARD_STORE = UI / "stores" / "dashboard.js"


def test_api_js_emits_session_expired_signal() -> None:
    """401 tem que ser detectável e anunciável ANTES do throw, tanto no
    request() quanto no streamSSE (o caminho que nem passa pelo emitLog)."""
    src = API_JS.read_text(encoding="utf-8")

    assert "export function onSessionExpired" in src, "barramento ausente"
    assert "maybeSessionExpired" in src, "helper ausente"
    # status preservado no erro lançado (401 vs 500 no catch do chamador)
    assert "err.status = status" in src
    # senha errada no login NÃO é expiração de sessão
    assert 'path.startsWith("/auth/login")' in src
    # streamSSE é um caminho paralelo: precisa do mesmo gatilho
    assert src.count("maybeSessionExpired(") >= 3


def test_auth_store_handles_session_expiry() -> None:
    src = AUTH_JS.read_text(encoding="utf-8")

    assert "onSessionExpired" in src, "store não assina o sinal"
    assert "sessionExpired" in src, "ref do modal ausente"
    assert "ackSessionExpired" in src, "handler do OK ausente"
    # o estado só vira login no OK, não na hora do 401
    assert "state.value = \"login\"" in src


def test_session_expired_modal_is_mounted_at_root() -> None:
    """Precisa viver na RAIZ (app.js), senão some junto com o Dashboard."""
    assert EXPIRED_MODAL.exists(), "SessionExpiredModal.js não criado"

    app_src = APP_JS.read_text(encoding="utf-8")
    assert "SessionExpiredModal" in app_src
    assert "<SessionExpiredModal />" in app_src

    html = (UI / "index.html").read_text(encoding="utf-8")
    assert "./components/SessionExpiredModal.js" in html


def test_session_expired_modal_texts() -> None:
    """Texto pedido pelo usuário (2026-09-29)."""
    src = EXPIRED_MODAL.read_text(encoding="utf-8")

    assert "Sua sessão expirou" in src
    assert "Por favor, entre novamente" in src
    assert "ackSessionExpired()" in src
    # sem dismiss no backdrop: só o OK fecha
    assert "@click.self" not in src


def test_firefoxpwa_banner_on_dashboard() -> None:
    comp = DASHBOARD_JS.read_text(encoding="utf-8")
    store = DASHBOARD_STORE.read_text(encoding="utf-8")

    assert "firefoxpwaOk" in comp, "banner ausente no Dashboard"
    assert "firefoxpwaOk" in store, "estado ausente no store"
    assert "firefoxpwa_ok" in store, "campo da /status não lido"


def test_error_log_entries_are_red() -> None:
    """G13: addLog de falha tem que sair vermelho, não verde."""
    store = DASHBOARD_STORE.read_text(encoding="utf-8")

    assert "function addLog(message, ok = true)" in store
    assert store.count(", false);") >= 10, "faltam call sites marcados como erro"


# ------------------------------------- foco automático nas telas de auth ----

LOGIN_VIEW = UI / "components" / "LoginView.js"
UNLOCK_VIEW = UI / "components" / "UnlockView.js"


def test_login_view_focuses_input_on_mount() -> None:
    """O input tem que ganhar foco no mount: a view é montada dinamicamente
    (troca de view), então `autofocus` sozinho não garante — e sem foco o
    Enter não dispara o submit do form."""
    src = LOGIN_VIEW.read_text(encoding="utf-8")

    assert "onMounted(() => field.value?.focus())" in src, "foco no mount ausente"
    assert 'ref="field"' in src, "template ref ausente"
    assert "autofocus" in src, "atributo autofocus ausente"
    # Enter = submit nativo do <form @submit.prevent>
    assert '@submit.prevent="submit"' in src
    assert 'type="submit"' in src
    # o ref precisa ser exposto pelo setup para o binding do template funcionar
    assert "return { auth, password, busy, submit, field };" in src


def test_unlock_view_focuses_input_on_mount() -> None:
    src = UNLOCK_VIEW.read_text(encoding="utf-8")

    assert "onMounted(() => field.value?.focus())" in src, "foco no mount ausente"
    assert 'ref="field"' in src, "template ref ausente"
    assert "autofocus" in src, "atributo autofocus ausente"
    assert '@submit.prevent="submit"' in src
    assert 'type="submit"' in src
    assert "return { auth, masterPassword, busy, phase, submit, field };" in src
