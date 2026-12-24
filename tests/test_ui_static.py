"""Guard da origem da API na UI (docs/runtime-production.md F1.1).

A UI precisa falar **same-origin** com o adapter: a instância pode rodar em
qualquer `PWM_PORT` (multi-user / porta alternativa). Um fallback fixo para
`127.0.0.1:8765` faria a UI de um usuário falar com a instância de OUTRO
usuário na 8765.
"""
import json
import re
from pathlib import Path

import pytest

API_JS = Path(__file__).resolve().parents[1] / "ui" / "lib" / "api.js"
PWA_MANAGER_JS = API_JS.parent / "pwa-manager.js"


def _client_sources() -> str:
    """api.js (casca, guarda de origem) + núcleo transportável (Fase F).

    O contrato de fluxo (401/expiração/err.status) migrou para o núcleo
    `ui/lib/pwa-manager.js`; os guards valem sobre a união dos dois.
    """
    return API_JS.read_text(encoding="utf-8") + PWA_MANAGER_JS.read_text(
        encoding="utf-8"
    )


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
ACTION_LOG = UI / "components" / "ActionLog.js"


def test_api_js_emits_session_expired_signal() -> None:
    """401 tem que ser detectável e anunciável ANTES do throw, tanto no
    request() quanto no streamSSE (o caminho que nem passa pelo emitLog)."""
    api_src = API_JS.read_text(encoding="utf-8")
    assert "export function onSessionExpired" in api_src, "barramento ausente"

    src = _client_sources()
    assert "maybeSessionExpired" in src, "helper ausente"
    # status preservado no erro lançado (401 vs 500 no catch do chamador)
    assert "err.status = status" in src
    # senha errada no login NÃO é expiração de sessão
    assert 'path.startsWith("/auth/login")' in src
    # streamSSE é um caminho paralelo: precisa do mesmo gatilho
    assert src.count("maybeSessionExpired(") >= 3


def test_password_proof_401_is_not_session_expiry() -> None:
    """Rev. 2026-11-03 (§2.5): 401 das provas de senha é ramo do wizard.

    Match exato: /status, /backup e /verify-backup NÃO entram na isenção —
    sessão morta neles continua abrindo o modal de expiração.
    """
    src = API_JS.read_text(encoding="utf-8")

    assert "PASSWORD_PROOF_PATHS" in src, "isenção das provas de senha ausente"
    for path in (
        "/vault/password-switch/verify-master",
        "/vault/password-switch/verify-admin",
        "/vault/admin-password",
        "/vault/password-switch",
    ):
        assert f'"{path}"' in src, f"prova {path} fora da isenção"
    assert "isLoginPath: isProofPath" in src, "filtro não chega ao cliente"

    proof_block = src[src.index("PASSWORD_PROOF_PATHS"):src.index("const client")]
    for path in (
        "/vault/password-switch/status",
        "/vault/password-switch/backup",
        "/vault/password-switch/verify-backup",
    ):
        assert path not in proof_block, f"{path} não pode ser isento"
    assert ".has(path)" in src, "isenção por prefixo expiraria /status"


def test_pwa_manager_core_has_no_spa_assumptions() -> None:
    """Fase F (D-i): o núcleo é puro — sem window/DOM/baseUrl; todo IO passa
    pelo contrato { resolve, fetch } do transport."""
    src = PWA_MANAGER_JS.read_text(encoding="utf-8")

    assert "createPwmClient" in src, "fábrica do cliente ausente"
    assert "transport.resolve" in src and "transport.fetch" in src, (
        "IO fora do contrato de transport"
    )
    for spa in ("window.", "document.", "localStorage", "new EventSource"):
        assert spa not in src, f"suposição de SPA no núcleo: {spa}"
    # transports existem e cumprem o contrato
    for name in ("transport-browser.js", "transport-node.js"):
        t = (API_JS.parent / name).read_text(encoding="utf-8")
        assert "resolve:" in t or "resolve(" in t, f"{name} sem resolve"
        assert "fetch" in t, f"{name} sem fetch"


def test_auth_store_handles_session_expiry() -> None:
    src = AUTH_JS.read_text(encoding="utf-8")

    assert "onSessionExpired" in src, "store não assina o sinal"
    assert "sessionExpired" in src, "ref do modal ausente"
    assert "ackSessionExpired" in src, "handler do OK ausente"
    # o estado só vira login no OK, não na hora do 401
    assert "state.value = \"login\"" in src


def test_auth_store_schedules_proactive_expiry() -> None:
    """ES-D3/D2 (docs/plans/expire-session.md): timer no browser, Dashboard
    desmontado e stores limpas — o aviso não pode depender de uma requisição."""
    src = AUTH_JS.read_text(encoding="utf-8")

    assert "scheduleExpiry" in src, "nenhum timer de expiração agendado"
    assert "checkSession" in src, "checagem com o servidor ausente"
    assert "visibilitychange" in src, "retorno à aba não revalida"
    assert "useDashboardStore().reset()" in src, "store não é limpa ao expirar"
    assert 'case "expired": return null' in src, "Dashboard continuaria montado"

    store = DASHBOARD_STORE.read_text(encoding="utf-8")
    assert "function reset()" in store, "reset() ausente na store"
    assert "reset," in store, "reset() não exportado"

    core = PWA_MANAGER_JS.read_text(encoding="utf-8")
    assert "status === 403" in core, "403 de chave ausente não expira a sessão"


def test_session_expired_modal_is_mounted_at_root() -> None:
    """Precisa viver na RAIZ (app.js), senão some junto com o Dashboard."""
    assert EXPIRED_MODAL.exists(), "SessionExpiredModal.js não criado"

    app_src = APP_JS.read_text(encoding="utf-8")
    assert "SessionExpiredModal" in app_src
    assert "<SessionExpiredModal />" in app_src

    html = (UI / "index.html").read_text(encoding="utf-8")
    assert "./components/SessionExpiredModal.js" in html


def test_session_expired_modal_texts() -> None:
    """Textos pedidos pelo usuário (2026-09-29), agora via catálogo."""
    src = EXPIRED_MODAL.read_text(encoding="utf-8")

    assert 't("sessionExpired.message")' in src
    assert 't("sessionExpired.pleaseLogin")' in src
    assert "ackSessionExpired()" in src
    # sem dismiss no backdrop: só o OK fecha
    assert "@click.self" not in src
    assert _locale("pt-br.json")["sessionExpired.message"] == "Sua sessão expirou"
    assert _locale("en-us.json")["sessionExpired.message"] == "Your session expired"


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
    assert "return { auth, password, busy, submit, field, attemptedLen, t };" in src


def test_unlock_view_focuses_input_on_mount() -> None:
    src = UNLOCK_VIEW.read_text(encoding="utf-8")

    assert "onMounted(() => field.value?.focus())" in src, "foco no mount ausente"
    assert 'ref="field"' in src, "template ref ausente"
    assert "autofocus" in src, "atributo autofocus ausente"
    assert '@submit.prevent="submit"' in src
    assert 'type="submit"' in src
    # o ref precisa ser exposto pelo setup para o binding do template funcionar
    assert "auth, masterPassword, busy, phase, submit, field," in src


# ------------- indicadores de reconciliação + aba Resultante (plano UX) ------

RESULTANTE_VIEW = UI / "components" / "ResultanteView.js"
PENDING_ACTIONS = UI / "components" / "PendingActions.js"
PENDING_PANEL = UI / "components" / "PendingPanel.js"


def test_install_mode_toggle_removed() -> None:
    """O modo instalação explícito saiu: sincronização é automática."""
    assert not (UI / "components" / "InstallModeToggle.js").exists()
    dash = DASHBOARD_JS.read_text(encoding="utf-8")
    store = DASHBOARD_STORE.read_text(encoding="utf-8")
    assert "InstallModeToggle" not in dash
    assert '"/settings/install-mode"' not in store
    assert "function setInstallMode" not in store


def test_persona_edit_released_and_install_edit_guard_removed() -> None:
    """Persona ativa é editável e o modo instalação não é bloqueado pela
    edição (docs/refactor-async-life-cycles.md, §2.1/§2.2)."""
    store = DASHBOARD_STORE.read_text(encoding="utf-8")
    sidebar = (UI / "components" / "PersonaSidebar.js").read_text(encoding="utf-8")

    assert "Desative a persona" not in store, "restrição de persona ativa de volta"
    assert "Saia do modo de edição antes de entrar no modo instalação" not in store
    # botão "Editar apps" visível para personas ativas (o `disabled:` de estilo
    # da linha continua gated por !p.enabled — é só aparência)
    assert "editingId !== p.id && !p.enabled" not in sidebar


def test_resultante_view_sections_without_install_mode() -> None:
    """Sub-abas e labels da conferência (sem modo instalação)."""
    src = RESULTANTE_VIEW.read_text(encoding="utf-8")

    assert 't("resultante.currentState")' in src
    assert 't("resultante.pendingEncrypt"' in src
    assert 't("resultante.pendingDecrypt"' in src
    assert "store.installMode" not in src, "resquício de modo instalação"
    assert "v-if=\"sub === 'estado' && v\"" in src
    assert 't("resultante.nonePending")' in src
    assert 't("resultante.noPersona")' in src, "badge de órfão ausente"


def test_pending_actions_extracted_and_shared() -> None:
    """Cooldown SIGTERM/SIGKILL vive só no PendingActions (compartilhado)."""
    actions = PENDING_ACTIONS.read_text(encoding="utf-8")
    panel = PENDING_PANEL.read_text(encoding="utf-8")
    view = RESULTANTE_VIEW.read_text(encoding="utf-8")

    assert "COOLDOWN_SECONDS" in actions, "cooldown não extraído"
    assert "Forçar fechar" in actions
    assert "Tentar novamente" in actions
    assert "PendingActions" in panel, "PendingPanel não usa o componente"
    assert "PendingActions" in view, "Resultante não usa o componente"
    assert "COOLDOWN_SECONDS" not in panel, "cooldown duplicado no modal"
    # 'Ver todas' também leva à página Estado Atual de Personas (§3.2)
    assert 'store.personaPage = "estado"' in panel
    assert 'store.mainTab = "personas"' in panel


def test_dashboard_has_personas_resultante_tabs() -> None:
    """Aba Personas + página Estado Atual (docs/sidebar-reimagined.md, D2):
    a barra de abas engloba sidebar + contêiner e a aba "Estado Atual" virou
    uma PÁGINA da seção Personas (entrada no menu lateral)."""
    src = DASHBOARD_JS.read_text(encoding="utf-8")
    side = (UI / "components" / "PersonaSidebar.js").read_text(encoding="utf-8")

    assert "ResultanteView" in src, "página Resultante não montada"
    assert 't("nav.personas")' in src, "aba Personas ausente"
    assert ">Estado Atual</button>" not in src, (
        "a aba Estado Atual deveria virar página de Personas"
    )
    assert "store.personaPage === 'estado'" in src, (
        "switch da página Estado Atual ausente"
    )
    assert "store.loadResultante()" in src, "refresh ao abrir a página ausente"
    # a barra de abas some no modo edição (guarda de edição preservada)
    assert "v-if=\"store.currentMode !== 'edit'\"" in src
    # a abas vive ACIMA do .body: engloba menu lateral + contêiner (D1)
    assert src.index("nav-tabs") < src.index('class="body"'), (
        "a barra de abas deve englobar sidebar + contêiner"
    )
    # entrada fixa "Estado atual" no menu lateral de personas
    assert "selectEstadoAtual" in side, "entrada 'Estado atual' ausente na sidebar"
    assert 't("nav.currentState")' in side


def test_store_polls_status_and_loads_effective_state() -> None:
    """Decisão 2: apply externo (F5/restart) reacende o indicador via /status."""
    store = DASHBOARD_STORE.read_text(encoding="utf-8")

    assert 'Api.get("/effective/state")' in store, "loadResultante ausente"
    assert "function startExternalPolling" in store
    assert "phase: \"externo\"" in store, "fase externa do indicador ausente"
    assert "}, 2500);" in store, "polling de 2,5s ausente"
    assert "function stopExternalPolling" in store
    # POST rápido + runApply com título customizado (toggle/persona/sites)
    assert "function runApply(opts = {})" in store
    assert "await runApply({" in store
    # marcador lido no load()
    assert "st.apply" in store


# ------------- senha única: login + unlock em um passo (misc-one-pass) ------

def test_auth_store_auto_unlock_one_password() -> None:
    """docs/misc-one-pass-tp-rule-them-all.md: auto-unlock pós-login com a
    mesma senha; falha (409/401) cai na tela de unlock dedicada."""
    src = AUTH_JS.read_text(encoding="utf-8")

    # login tenta o unlock automático com a MESMA senha (confirmed=false)
    assert "postDerivedKey(password, false)" in src, "auto-unlock ausente"
    # confirmação explícita da tela de unlock (única capaz de criar o sentinel)
    assert "postDerivedKey(masterPassword, true" in src, "unlock explícito ausente"
    assert "confirmed," in src, "campo confirmed não vai no payload"
    # sem sentinel / senha divergente → estado "unlock" com a msg do servidor
    assert 'state.value = "unlock"' in src
    # pós-unlock compartilhado (recovery ou dashboard)
    assert "function finishUnlock()" in src
    # "Voltar" limpa a mensagem da tentativa anterior (não vaza pro login)
    assert "backToLogin" in src


def test_unlock_view_renders_server_message_and_back() -> None:
    """A mensagem de primeira execução (409) chega pelo errorMessage do store."""
    src = UNLOCK_VIEW.read_text(encoding="utf-8")

    assert "auth.errorMessage" in src, "mensagem do servidor não renderizada"
    assert "auth.backToLogin()" in src, "Voltar não limpa o estado"


# ------------- diálogos internos vs nativos do navegador (styled-modals) ----

DIALOG_STORE = UI / "stores" / "dialog.js"
DIALOG_MODAL = UI / "components" / "DialogModal.js"
RECOVERY_VIEW = UI / "components" / "RecoveryView.js"
# Nativo = chamada SEM objeto antes (dlg.alert( não conta; window.prompt é
# pego à parte). É essa chamada nu que dispara o aviso de "bloquear caixas
# de diálogos adicionais" do navegador.
NATIVE_DIALOG = re.compile(r"(?<![\w.])(alert|confirm|prompt)\(")


def test_dialog_modal_mounted_at_root() -> None:
    """DialogModal na RAIZ: precisa funcionar no Recovery e no Dashboard."""
    src = APP_JS.read_text(encoding="utf-8")

    assert 'import DialogModal from "./components/DialogModal.js"' in src
    assert "<DialogModal />" in src


def test_dialog_store_promise_api() -> None:
    src = DIALOG_STORE.read_text(encoding="utf-8")

    for fn in ("function alert", "function confirm", "function prompt",
               "function accept", "function cancel"):
        assert fn in src, f"{fn} ausente"
    assert "new Promise" in src, "a API precisa devolver Promise"
    # alert só fecha no OK (não cancela no Esc/backdrop)
    assert 'if (mode.value === "alert") return;' in src


def test_no_native_dialogs_at_migrated_call_sites() -> None:
    for rel in ("stores/dashboard.js", "components/RecoveryView.js",
                "components/LockOnLogoutToggle.js"):
        src = (UI / rel).read_text(encoding="utf-8")
        assert not NATIVE_DIALOG.search(src), f"diálogo nativo em {rel}"

    # ...e as chamadas migradas usam a store interna
    dash = DASHBOARD_STORE.read_text(encoding="utf-8")
    assert "useDialogStore().confirm(" in dash, "deletePersona não migrou"
    rec = RECOVERY_VIEW.read_text(encoding="utf-8")
    assert "dialog.prompt(" in rec, "prompt de relink não migrou"
    assert "dialog.alert(" in rec, "alerts de falha não migraram"
    lock = (UI / "components" / "LockOnLogoutToggle.js").read_text(encoding="utf-8")
    assert "pushToast" in lock, "erro do toggle deve virar toast (estilo InstallMode)"


def test_no_window_dialogs_anywhere() -> None:
    files = [
        APP_JS, AUTH_JS, DIALOG_STORE, DIALOG_MODAL,
        *sorted((UI / "components").glob("*.js")),
        *sorted((UI / "stores").glob("*.js")),
        *sorted((UI / "lib").glob("*.js")),
    ]
    for f in files:
        src = f.read_text(encoding="utf-8")
        for native in ("window.prompt", "window.alert", "window.confirm"):
            assert native not in src, f"{native} em {f.name}"


# ------------------------------------------ aba Scripts (scripts-tab) -------

SCRIPTS_VIEW = UI / "components" / "ScriptsView.js"


def test_dashboard_has_scripts_tab() -> None:
    """3ª aba no nav-tabs + cadeia v-if/v-else montando o ScriptsView."""
    src = DASHBOARD_JS.read_text(encoding="utf-8")

    assert "ScriptsView" in src, "aba Scripts não montada"
    assert 't("nav.scripts")' in src, "aba Scripts ausente no nav-tabs"
    assert "selectTab('scripts')" in src
    assert "store.loadScripts()" in src, "refresh ao abrir a aba ausente"
    # guarda de modo edição preservada
    assert 'v-if="store.currentMode !== \'edit\'"' in src
    html = (UI / "index.html").read_text(encoding="utf-8")
    assert "./components/ScriptsView.js" in html


def test_scripts_view_wired_to_store() -> None:
    view = SCRIPTS_VIEW.read_text(encoding="utf-8")
    store = DASHBOARD_STORE.read_text(encoding="utf-8")

    assert "useDashboardStore()" in view
    for fn in (
        "function loadScripts",
        "function loadScriptStatus",
        "function applyScript",
        "function removeScript",
        "function createScript",
        "function updateScript",
        "function deleteScript",
    ):
        assert fn in store, f"{fn} ausente na store"
    assert 'Api.get("/scripts")' in store
    # D1: linha fixa do template fora do checkbox em lote
    assert 't("scripts.templateTitle")' in view
    assert 't("scripts.templateAdd")' in view
    assert 't("scripts.addSelected"' in view
    assert 't("scripts.removeSelected"' in view
    # modal próprio, sem diálogo nativo
    assert "pwm-modal" in view
    assert not NATIVE_DIALOG.search(view), "diálogo nativo em ScriptsView.js"
    # confirmação de exclusão pela store interna
    assert "useDialogStore().confirm(" in store


def test_scripts_view_orients_unavailable_targets() -> None:
    """D2: cifrado/ausente são pulados; perfil em uso é gravado com aviso
    de que o efeito chega no reinício (docs/refactor-async-life-cycles.md, §2.3)."""
    view = SCRIPTS_VIEW.read_text(encoding="utf-8")

    assert 't("scripts.inUse")' in view
    assert 't("scripts.inUseWarning"' in view
    assert "serão pulados" not in view, "em uso voltou a ser skip"
    # guarda anti-reentrada: botões travam com activity em andamento
    assert ':disabled="running' in view


def test_scripts_v11_cards_and_portability_ui() -> None:
    """v1.1: grade de cards -> detalhe; export/import JSON em Configuração →
    Importar/Exportar; sem diálogos nativos."""
    view = SCRIPTS_VIEW.read_text(encoding="utf-8")
    config = CONFIG_DATA.read_text(encoding="utf-8")
    store = DASHBOARD_STORE.read_text(encoding="utf-8")
    html = (UI / "index.html").read_text(encoding="utf-8")

    # grid de cards (E6): sem seleção = catálogo, clique = detalhe
    assert "script-card" in view, "card de script ausente"
    assert "row-cols" in view, "grid responsivo ausente"
    assert 't("common.back")' in view, "volta do detalhe ausente"
    assert "closeScriptDetail" in view and "function closeScriptDetail" in store

    # export/import JSON (E4/E5) vivem em Configuração → Importar/Exportar
    assert 't("data.scriptsExport")' in config and 't("data.scriptsImport")' in config
    assert "store.exportScripts()" in config
    assert "pickScripts" in config and "onScriptsFile" in config
    assert 'type="file"' in config, "input de arquivo do import ausente"
    assert 't("scripts.invalidJson")' in config
    assert 't("scripts.invalidExport")' in config
    assert 't("scripts.importConfirm"' in config
    assert "store.importScripts(" in config
    for fn in ("function exportScripts", "function importScripts"):
        assert fn in store, f"{fn} ausente na store"
    assert 'Api.get("/scripts/export")' in store
    assert 'Api.post("/scripts/import"' in store
    # E5: a UI nunca envia replace (destrutivo só via CLI)
    assert "replace: false" in store
    # controles de backup saíram do catálogo de Scripts
    for gone in ('t("scripts.export")', 't("scripts.import")',
                 't("scripts.importJson")', 'type="file"',
                 "store.exportScripts", "store.importScripts"):
        assert gone not in view, f"controle de backup ainda em ScriptsView: {gone}"

    # modal próprio e sem diálogo nativo preservados
    assert "pwm-modal" in view
    assert not NATIVE_DIALOG.search(view), "diálogo nativo em ScriptsView.js"

    # CSS do card
    assert ".script-card" in html


def test_scripts_v2_conflict_indication() -> None:
    """v2/B: badge 'conflito' por site + 'conflito detectado' no aplicar."""
    view = SCRIPTS_VIEW.read_text(encoding="utf-8")

    assert 't("scripts.conflictDetected")' in view, "aviso junto do aplicar ausente"
    assert 'divergent: "scripts.status.divergent"' in view, "label do badge por site ausente"
    assert "conflictSelected" in view, "computed conflictSelected ausente"
    # seleção em lote (marcar todos) passa pelo mesmo computed
    assert "conflictSelected" in view.split("Adicionar aos selecionados")[0]
    assert not NATIVE_DIALOG.search(view)


# ------------------------------------------ aba Add-ons (docs/addon-tab.md) ---

ADDONS_VIEW = UI / "components" / "AddonsView.js"


def test_dashboard_has_addons_tab() -> None:
    """Aba Add-ons no nav-tabs + cadeia v-if/v-else montando o AddonsView."""
    src = DASHBOARD_JS.read_text(encoding="utf-8")

    assert "AddonsView" in src, "aba Add-ons não montada"
    assert 't("nav.addons")' in src, "aba Add-ons ausente no nav-tabs"
    assert "selectTab('addons')" in src
    assert "store.loadAddons()" in src, "refresh ao abrir a aba ausente"
    html = (UI / "index.html").read_text(encoding="utf-8")
    assert "./components/AddonsView.js" in html


def test_addons_view_wired_to_store() -> None:
    view = ADDONS_VIEW.read_text(encoding="utf-8")
    store = DASHBOARD_STORE.read_text(encoding="utf-8")

    assert "useDashboardStore()" in view
    for fn in (
        "function loadAddons",
        "function captureAddon",
        "function applyAddons",
        "function installAddons",
        "function uninstallAddons",
        "function verifyAddon",
        "function rollbackAddon",
        "function downloadAddonEnvelope",
    ):
        assert fn in store, f"{fn} ausente na store"
    assert 'Api.get("/addons")' in store
    assert 'Api.post("/addons/capture"' in store
    assert 'Api.post("/addons/apply"' in store
    assert 'Api.post("/addons/install"' in store
    assert 'Api.post("/addons/uninstall"' in store
    assert 'Api.post("/addons/verify"' in store
    assert 'Api.post("/addons/rollback"' in store

    # docs/addons-ui-v2.md F1/D12: slot de config é POR add-on — trocar zera
    assert "addonCapture.value = null" in store

    # captura (D2: POR LINHA no grupo 1) + download/upload do envelope
    assert 't("addons.capture")' in view
    assert 't("addons.downloadJson")' in view
    assert 't("addons.loadJson")' in view
    assert "pwm-addon-" in store  # nome do arquivo baixado

    # hover explicativo (pedido do usuário 2026-10-13): linha inteira +
    # botão de download sem config
    assert "addons.downloadJsonEmpty" in view
    assert 't("addons.hint.storeMissingRow")' in view
    assert 't("addons.hint.inUseRow")' in view
    assert 't("addons.hint.storagelessRow")' in view
    assert "storageless" in view

    # add-on sem storage vira controlo só de instalação (2026-10-13):
    # import/export/captura ocultos no detalhe e nas linhas
    assert "isStorageless" in view

    # docs/addons-ui-v2.md: dois grupos + ações condicionais (D1/D4/D7)
    assert "groupInstalled" in view and "groupNew" in view
    assert 't("addons.groupInstalled"' in view
    assert 't("addons.groupNew"' in view

    # docs/addons-ui-v2.md §0/D14: os dois modos de instalação (o seed sai
    # da UI; "Injetar add-on com config" fica escondido até a fase config)
    assert "function runDialogInstall" in store
    assert "function installAddonsSilent" in store
    assert "function refreshInstallStatus" in store
    assert "function cancelPendingInstall" in store
    assert 'Api.post("/addons/install-status"' not in store
    assert '_postTolerant("/addons/install-status"' in store
    assert '_postTolerant("/addons/install-cancel"' in store
    assert 'Api.get("/settings/addon-install")' in store
    assert 'Api.post("/settings/addon-install"' in store
    assert 'mode: "dialog"' in store and 'mode: "silent"' in store
    assert 't("addons.installSelected"' in view
    assert 't("addons.dialog.registerPolicy")' in view
    assert 't("addons.cancelPending")' in view
    assert 't("addons.injectSelected"' in view
    assert (
        "Injetar add-on com config" not in view.replace(
            "Injetar add-on com config", ""
        )
    ) if False else (
        'Injetar add-on com config nos selecionados' not in view
    )  # escondido até a fase de config (D14; comentário §0 é aceitável)

    # modal de consentimento do modo silencioso (texto do usuário, verbatim)
    pt = _locale("pt-br.json")
    for key in (
        "addons.silentWarning",
        "addons.consent.understand",
        "addons.consent.cancel",
    ):
        assert key in view, f"texto do modal ausente: {key}"
    assert "bloatware" in pt["addons.silentWarning"].lower()

    assert 't("addons.configCaptured"' in view  # indicador (D3)
    assert "Importar nos selecionados" not in view  # lote único removido
    assert "stage0Backup" in view and "seededInSession" in view  # stage 0 (D8)
    assert "verifyAddon(item" not in view and "doVerify" not in view  # D9

    # badges de estado por perfil
    assert "verified" in view and "rolled-back" in view and "never" in view

    # confirmações pela dialog store (zero diálogo nativo)
    assert "useDialogStore()" in view
    assert "dialog.confirm(" in view
    assert not NATIVE_DIALOG.search(view), "diálogo nativo em AddonsView.js"

    # guarda anti-reentrada
    assert ':disabled="running' in view


def test_addons_view_no_underscore_prefixed_template_props() -> None:
    """Regressão: props de setup começando com `_` não são expostas ao
    template do Vue (runtime compila o template — `_label` → ReferenceError
    e a tela inteira fica vazia). Nenhum identificador `_xxx` pode ser
    usado dentro do template."""
    view = ADDONS_VIEW.read_text(encoding="utf-8")
    template = view.split("template: `")[1]
    assert "_label" not in template, "identificador interno `_` invisível ao template"
    assert "profileLabel" in template


def test_addons_cards_catalog_ui() -> None:
    """Etapa 8 (docs/scripts-tab-enhanced-v2.md): catálogo de cards ->
    detalhe com Voltar; seleção na store; o dropdown secundário do detalhe
    foi deprecado pelo menu lateral inteligente (docs/sidebar-reimagined.md,
    D6)."""
    view = ADDONS_VIEW.read_text(encoding="utf-8")
    store = DASHBOARD_STORE.read_text(encoding="utf-8")
    html = (UI / "index.html").read_text(encoding="utf-8")

    # catálogo (sem seleção) -> clique no card -> detalhe (espelho de E6)
    assert "addon-card" in view, "card de add-on ausente"
    assert "row-cols" in view, "grid responsivo ausente"
    assert "cardSummary" in view, "linha de resumo do card ausente"
    assert 't("common.back")' in view, "volta do detalhe ausente"
    assert "closeAddonDetail" in view and "function closeAddonDetail" in store

    # seleção vive na store (espelho de selectedScriptId/closeScriptDetail)
    assert "selectedAddonId" in store
    assert "store.selectedAddonId" in view

    # dropdown do detalhe deprecado: a troca é pelo menu lateral (D6)
    assert "form-select" not in view, "dropdown secundário do detalhe voltou"

    # estado vazio + CSS do card
    assert "addons.empty" in view
    assert ".addon-card" in html

    assert not NATIVE_DIALOG.search(view), "diálogo nativo em AddonsView.js"


# ------------------ sidebar inteligente (docs/sidebar-reimagined.md) --------

SCRIPTS_SIDEBAR = UI / "components" / "ScriptsSidebar.js"
ADDONS_SIDEBAR = UI / "components" / "AddonsSidebar.js"


def test_smart_sidebar_switches_by_section() -> None:
    """D1/D5: a barra de abas engloba sidebar + contêiner e o menu lateral
    muda de lista por seção, com entrada fixa de página inicial."""
    src = DASHBOARD_JS.read_text(encoding="utf-8")
    store = DASHBOARD_STORE.read_text(encoding="utf-8")
    html = (UI / "index.html").read_text(encoding="utf-8")

    # troca de componente de sidebar por seção
    for comp in ("PersonaSidebar", "ScriptsSidebar", "AddonsSidebar"):
        assert f"<{comp} v-" in src, f"troca de sidebar por seção ausente ({comp})"
        assert f"./components/{comp}.js" in html, f"{comp} fora do index.html"

    # modelo de estado: seção + página dentro de Personas (D2/D3)
    assert 'const mainTab = ref("personas")' in store, "mainTab não virou seção"
    # normalize-ui (D9): home da seção Personas = catálogo
    assert 'const personaPage = ref("catalogo")' in store, "personaPage ausente"
    for fn in ("function selectEstadoAtual", "function selectPersonaCatalog",
               "function selectScript", "function selectAddon"):
        assert fn in store, f"{fn} ausente na store"

    # entrada fixa "Catálogo" = página inicial das seções Scripts/Add-ons
    scripts_side = SCRIPTS_SIDEBAR.read_text(encoding="utf-8")
    addons_side = ADDONS_SIDEBAR.read_text(encoding="utf-8")
    assert "Catálogo" in scripts_side and "closeScriptDetail" in scripts_side
    assert "Catálogo" in addons_side and "closeAddonDetail" in addons_side
    # lista = mesmos itens do catálogo, apontando para a MESMA ref da store
    assert "store.selectScript(" in scripts_side
    assert "store.selectAddon(" in addons_side
    # normalize-ui: os 3 wrappers montam a EntitySidebar (índice A→z)
    entity_side = (UI / "components" / "EntitySidebar.js").read_text(encoding="utf-8")
    for side in (scripts_side, addons_side):
        assert "EntitySidebar" in side, "wrapper não usa a sidebar genérica"
        assert "sortedScripts" in side or "sortedAddons" in side, (
            "lista dinâmica fora de ordem A→z"
        )
    assert "ActivityIndicator" in entity_side, (
        "ActivityIndicator saiu das sidebars sem ir para a EntitySidebar"
    )


def test_persona_toggles_move_to_section_toolbar() -> None:
    """Cifra ao sair e modo de instalação vivem em Configuração → Geral."""
    src = DASHBOARD_JS.read_text(encoding="utf-8")
    general = (UI / "components" / "ConfigGeneralView.js").read_text(encoding="utf-8")
    personas = PERSONAS_VIEW.read_text(encoding="utf-8")

    assert "InstallModeToggle" not in src, "toggle de instalação ainda presente"
    assert "LockOnLogoutToggle" not in src, "toggle de cifra ainda no Dashboard"
    assert "LockOnLogoutToggle" not in personas, "toggle de cifra ainda em Personas"
    assert "<LockOnLogoutToggle />" in general, "toggle de cifra fora de Geral"
    assert "function toggleMode(" in general, "seletor de modo fora de Geral"
    assert "toggleMode" not in _addons_view_src(), "seletor de modo ainda em Add-ons"


# ------------------- layout: <details> do grupo 2 (Incidente §0, bug de
# espremimento) — .app-row precisa quebrar linha e empurrar o <details>
# para a 2ª linha ---------------------------------------------------------------


def test_app_row_wraps_details_to_second_line() -> None:
    import re

    html = (UI / "index.html").read_text(encoding="utf-8")
    m = re.search(r"\.app-row\s*\{[^}]*\}", html)
    assert m, "regra .app-row ausente em index.html"
    assert "flex-wrap: wrap" in m.group(0), (
        ".app-row sem flex-wrap: o <details> w-100 espreme os botões"
    )
    assert re.search(r"\.app-row\s*>\s*details\s*\{[^}]*flex-basis: 100%", html), (
        "<details> filho de .app-row sem flex-basis 100% (2ª linha)"
    )

    # AddonsView: os dois <details> do grupo 2 continuam w-100
    view = (UI / "components" / "AddonsView.js").read_text(encoding="utf-8")
    assert view.count('class="small text-secondary w-100"') == 2


def test_dialog_install_manual_fallback_toast() -> None:
    """Pós-Incidente: a fila avisa o fallback manual quando a janela não
    abrir (via contém start-url) e só celebra o launch puro sem reserva."""
    src = DASHBOARD_STORE.read_text(encoding="utf-8")
    assert 'r.via || "").includes("start-url")' in src.replace("(", "").replace(
        '(r.via || "").includes', '(r.via || "").includes'
    ) or 'includes("start-url")' in src, "branch de reserva ausente"
    assert "addons.toast.openedManual" in src, "toast do fallback manual ausente"
    assert "addons.log.openedReserve" in src, "log do launch+start-url ausente"
    # mensagem antiga (prejudicada pelo incidente) não deve voltar
    assert "Sem display no serviço" not in src


# ----------------- ciclo de consentimento regenerativo (docs/addons-ui-v2.md
# "Bug do ciclo de consentimento" — limpeza de localStorage não pode
# silenciar o modal nem deixar modo silencioso sem consentimento) ---------


def _dashboard_store_src() -> str:
    return DASHBOARD_STORE.read_text(encoding="utf-8")


def _addons_view_src() -> str:
    return (UI / "components" / "AddonsView.js").read_text(encoding="utf-8")


def test_addon_install_mode_backend_source_of_truth() -> None:
    """Modo/consentimento vivem no backend (runtime_state), não em localStorage."""
    src = _dashboard_store_src()
    assert "function syncAddonInstallMode(" in src, "helper ausente"
    assert "async function syncAddonInstallMode" in src
    assert 'Api.get("/settings/addon-install")' in src
    assert 'Api.post("/settings/addon-install"' in src
    assert "localStorage" not in src.split("addonInstallMode = ref", 1)[1][:1200]
    assert "syncAddonInstallMode," in src, "helper não exportado da store"


def test_addon_mode_synced_at_login_and_before_decisions() -> None:
    """load() busca o modo do backend; toggle/consent releem antes de decidir."""
    store = _dashboard_store_src()
    load_body = store.split("async function load()", 1)[1][:1200]
    assert 'Api.get("/settings/addon-install")' in load_body

    view = (UI / "components" / "ConfigGeneralView.js").read_text(encoding="utf-8")
    consent_body = view.split("async function consentSilent()", 1)[1].split(
        "async function toggleMode(", 1
    )[0]
    assert "await store.syncAddonInstallMode()" in consent_body
    assert consent_body.index("await store.syncAddonInstallMode()") < consent_body.index(
        "if (store.silentConsent)"
    )

    toggle_body = view.split("async function toggleMode(", 1)[1].split(
        "onMounted(", 1
    )[0]
    assert "await store.syncAddonInstallMode()" in toggle_body
    assert toggle_body.index("await store.syncAddonInstallMode()") < toggle_body.index(
        "if (mode === store.addonInstallMode)"
    )
    # o detalhe de add-ons também relê o estado antes do consentimento
    addons = _addons_view_src()
    assert "await store.syncAddonInstallMode()" in addons


def test_silent_mode_only_set_after_consent_path() -> None:
    """'Silenciosa' só é ativado depois de consentSilent — nunca sem aviso."""
    hits = []
    for path in UI.rglob("*.js"):
        src = path.read_text(encoding="utf-8")
        if 'setAddonInstallMode("silent")' in src:
            hits.append(path.name)
    assert hits == ["ConfigGeneralView.js"], f"caminhos suspeitos: {hits}"
    src = (UI / "components" / "ConfigGeneralView.js").read_text(encoding="utf-8")
    assert "if (await consentSilent())" in src
    assert src.index("if (await consentSilent())") < src.index(
        'setAddonInstallMode("silent")'
    )


def test_remove_policy_button_and_action() -> None:
    """"Remover policy AMO": ação global em 4 pontos (cabeçalho+linha do
    grupo Instalado, cabeçalho+linha do grupo Não instalado), todos
    condicionados a policyActive; confirmação deixa o efeito GLOBAL
    explícito; store com a rota /addons/policy-remove."""
    view = _addons_view_src()
    # 4 pontos de exibição (pedido do usuário 2026-10-09 noite)
    assert view.count('@click="removePolicyEntry"') == 4, (
        "esperava 4 botões (cabeçalho+linha × 2 grupos)"
    )
    assert view.count('v-if="policyActive"') == 4, (
        "todos os botões condicionados à entrada viva"
    )
    # cabeçalho do grupo 1 (lote) vem antes da primeira linha
    # (template p/ ignorar o label do confirm no setup)
    tmpl = view.split("template: `", 1)[1]
    g1_header = tmpl.index('t("addons.injectSelected"')
    assert g1_header < tmpl.index('t("addons.dialog.removePolicy")'), (
        "botão de lote do grupo instalado ausente"
    )
    # ação é global — confirmação avisa (policy é por runtime, não por perfil)
    assert "AÇÃO GLOBAL" in _locale("pt-br.json")["addons.confirm.removePolicy"]
    # detalhe sempre sincroniza policy_active (abre sem row awaiting também)
    assert "policyActive.value = !!(r && r.policy_active)" in view

    store = _dashboard_store_src()
    assert "async function removeAddonPolicy(" in store
    assert '"/addons/policy-remove"' in store
    assert "addons.toast.policyRemovedKeep" in store  # toast honesto: não desinstala


# ------------- normalização de UI entre entidades (normalize-ui) --------------

CATALOG_VIEW = UI / "components" / "CatalogView.js"
ENTITY_SIDEBAR = UI / "components" / "EntitySidebar.js"
PERSONAS_VIEW = UI / "components" / "PersonasView.js"
CONFIG_DATA = UI / "components" / "ConfigDataView.js"
APP_CHECKLIST = UI / "components" / "AppChecklist.js"
DIALOG_STORE_SRC = UI / "stores" / "dialog.js"


def test_catalog_view_chrome_and_slots() -> None:
    """D5: componente genérico = [header: título + contador + tools + ações]
    → separador → zona dinâmica (slot default) + estado vazio com CTA."""
    src = CATALOG_VIEW.read_text(encoding="utf-8")
    html = (UI / "index.html").read_text(encoding="utf-8")

    for prop in ("title", "count", "empty", "icon", "emptyText"):
        assert prop in src, f"prop '{prop}' ausente no CatalogView"
    for slot in ("tools", "actions", "empty"):
        assert f'<slot name="{slot}">' in src, f"slot '{slot}' ausente"
    assert "<slot v-else></slot>" in src, "zona dinâmica (slot default) ausente"
    assert "catalog-separator" in src, "separador do catálogo ausente"
    assert ".catalog-separator" in html, "CSS do separador ausente"
    # precedência: header → separador → zona dinâmica
    assert src.index("catalog-header") < src.index("catalog-separator") < src.index(
        "<slot v-else></slot>"
    ), "ordem chrome → separador → lista violada"


def test_entity_sidebar_shared_by_all_sidebars() -> None:
    """Sidebar genérica: header → entradas fixas → separador → zona dinâmica
    + ActivityIndicator; os 3 wrappers montam o mesmo componente."""
    src = ENTITY_SIDEBAR.read_text(encoding="utf-8")
    html = (UI / "index.html").read_text(encoding="utf-8")

    for slot in ('<slot name="header">', '<slot name="fixed">', "<slot></slot>"):
        assert slot in src, f"slot ausente: {slot}"
    assert "entity-separator" in src, "separador da sidebar ausente"
    assert ".entity-separator" in html, "CSS do separador da sidebar ausente"
    assert "ActivityIndicator" in src, "indicador de atividade saiu da sidebar"

    for comp in ("PersonaSidebar", "ScriptsSidebar", "AddonsSidebar"):
        side = (UI / "components" / f"{comp}.js").read_text(encoding="utf-8")
        assert "<EntitySidebar>" in side, f"{comp} não usa a sidebar genérica"


def test_personas_catalog_view() -> None:
    """D3/D4/D9: página de catálogo com Novo (dialog.prompt), duas visões
    derivadas e cards reais A→z com checkbox (D1) — clique abre a página
    interna."""
    src = PERSONAS_VIEW.read_text(encoding="utf-8")
    dash = DASHBOARD_JS.read_text(encoding="utf-8")
    html = (UI / "index.html").read_text(encoding="utf-8")

    # montagem: catálogo é a home da seção (D9)
    assert "<PersonasView" in dash, "PersonasView não montada no Dashboard"
    assert "personaPage === 'catalogo'" in dash, "rota do catálogo ausente"
    assert "./components/PersonasView.js" in html, "PersonasView fora do index.html"

    # chrome: CatalogView com Novo (D4); backup vive em Configuração → Importar/Exportar
    assert "<CatalogView" in src, "não usa o catálogo genérico"
    assert "LockOnLogoutToggle" not in src, "toggle cifra ao sair ainda no catálogo"
    assert "InstallModeToggle" not in src, "toggle de instalação ainda no catálogo"
    assert 't("personas.all")' in src, "rótulo Todos/All ausente"
    assert 't("personas.unassigned")' in src, "rótulo Sem persona ausente"
    assert 't("personas.new")' in src, "botão Novo ausente"
    assert "dialog.prompt(" in src, "criação de persona não passa pelo prompt"
    for gone in ("store.exportPersonas", "store.importPersonas",
                 'type="file"', "personas.export"):
        assert gone not in src, f"backup ainda no catálogo de personas: {gone}"

    # zona dinâmica: 2 visões derivadas + personas reais A→z (D1)
    assert ".persona-card" in html, "CSS do card de persona ausente"
    assert "realPersonas" in src, "lista de personas fora de ordem A→z"
    assert "allPersona" in src and "unassignedPersona" in src
    assert "togglePersona" in src, "checkbox de ativar/desativar no card ausente"
    assert "store.selectPersona(" in src, "clique não entra na página interna"
    assert not NATIVE_DIALOG.search(src), "diálogo nativo em PersonasView.js"


def test_dynamic_persona_views_labeled_and_visible() -> None:
    """All/Todos (todos os sites) e Sem persona (pendentes) são visões
    derivadas distintas, sem linha no DB, no catálogo e na sidebar."""
    catalog = PERSONAS_VIEW.read_text(encoding="utf-8")
    sidebar = (UI / "components" / "PersonaSidebar.js").read_text(encoding="utf-8")
    store = DASHBOARD_STORE.read_text(encoding="utf-8")
    for src in (catalog, sidebar):
        assert 't("personas.all")' in src, "visão Todos/All sem rótulo"
        assert 't("personas.unassigned")' in src, "visão Sem persona sem rótulo"
        assert "allPersona" in src and "unassignedPersona" in src, (
            "visões derivadas fora do seletor"
        )
        assert "realPersonas" in src, "lista de personas reais misturada às visões"
    assert 'v-if="all"' in catalog, "card Todos/All não renderizado"
    assert 'v-if="unassigned"' in catalog, "card Sem persona não renderizado"
    assert "bi-collection" in catalog and "bi-person-dash" in catalog
    assert "bi-collection" in sidebar and "bi-person-dash" in sidebar
    for marker in ('p.id === "all"', 'p.id === "unassigned"'):
        assert marker in store, f"visão derivada ausente na store: {marker}"

    pt = _locale("pt-br.json")
    en = _locale("en-us.json")
    assert pt["personas.all"] == "Todos"
    assert en["personas.all"] == "All"
    assert pt["personas.unassigned"] == "Sem persona"
    assert en["personas.unassigned"] == "No persona"
    assert pt["personas.allTitle"] == "Todos os sites (All)"
    assert en["personas.allTitle"] == "All sites (All)"
    assert "todos" in pt["personas.allDescription"].lower()
    assert "all" in en["personas.allDescription"].lower()
    assert "sem persona" in pt["personas.unassignedDescription"].lower()
    assert "without" in en["personas.unassignedDescription"].lower()


def test_personas_backup_actions() -> None:
    """Backup portátil de personas (docs/plans/personas-backup.md) vive em
    Configuração → Importar/Exportar: store exportPersonas/importPersonas +
    file input escondido."""
    src = PERSONAS_VIEW.read_text(encoding="utf-8")
    config = CONFIG_DATA.read_text(encoding="utf-8")
    dash = DASHBOARD_STORE.read_text(encoding="utf-8")

    # store: export baixa o envelope; import faz merge e recarrega
    assert "async function exportPersonas(includeProfiles)" in dash
    assert "`/personas/export${qs}`" in dash, "export não bate na rota certa"
    assert "async function importPersonas(payload)" in dash
    assert 'Api.post("/personas/import", payload)' in dash
    assert "exportPersonas, importPersonas," in dash, "funções não expostas no store"
    assert "_downloadJson" in dash, "helper de download ausente"

    # Configuração → Importar/Exportar: duas opções de export + import por arquivo
    assert 't("data.personasExportOnly")' in config
    assert 't("data.personasExportFull")' in config
    assert 't("data.personasImport")' in config
    assert "store.exportPersonas(false)" in config, "opção Somente personas ausente"
    assert "store.exportPersonas(true)" in config, "opção Completo (com perfis) ausente"
    assert config.count('type="file"') == 2, "file inputs de import ausentes"
    assert "onPersonasFile" in config, "handler de leitura do arquivo ausente"
    assert "pickPersonas" in config, "gatilho do file input ausente"
    assert 't("personas.importInvalid"' in config
    assert 't("personas.importDialogTitle")' in config
    assert "store.importPersonas(" in config
    assert not NATIVE_DIALOG.search(config), "diálogo nativo em ConfigDataView.js"

    # catálogo de personas mantém só o Novo
    assert "store.exportPersonas" not in src and "store.importPersonas" not in src
    assert 'type="file"' not in src


def test_persona_sidebar_lost_crud_actions() -> None:
    """D6: sidebar só com Catálogo · Estado atual · Todos/All · Sem persona →
    separador → personas reais (checkbox de toggle). CRUD na página interna."""
    src = (UI / "components" / "PersonaSidebar.js").read_text(encoding="utf-8")

    for entry in ("selectPersonaCatalog", "selectEstadoAtual"):
        assert entry in src, f"entrada fixa ausente: {entry}"
    assert "Catálogo" in src and "Estado atual" in src
    assert "selectPersona(" in src, "clique na persona abre a página interna"
    assert "togglePersona" in src, "checkbox de ativar/desativar removida (D1)"
    assert "realPersonas" in src, "personas reais misturadas às visões derivadas"
    assert 't("personas.all")' in src and 't("personas.unassigned")' in src
    # ações removidas (D6/D7): ficam na página interna
    assert "Nova persona" not in src, "input de criação ainda na sidebar"
    assert "startRename" not in src, "rename inline ainda na sidebar"
    assert "enterEditMode" not in src, "ícone de edição ainda na sidebar"
    assert "deletePersona" not in src, "ícone de excluir ainda na sidebar"


def test_persona_detail_page_actions() -> None:
    """D7/D8: página interna tem ativar/desativar + renomear/editar/excluir;
    edição usa seções com botões adicionar/remover sobre o buffer local."""
    src = APP_CHECKLIST.read_text(encoding="utf-8")
    store = _dashboard_store_src()

    # D7: ações no header da página (ocultas nas visões derivadas)
    assert "togglePersona" in src, "switch ativar/desativar ausente"
    assert "isVirtualPersona" in src and "isVirtual" in src
    assert 't("personas.all")' in src and 't("personas.unassigned")' in src
    assert "!isVirtual" in src, "ações de edição ainda aparecem nas visões derivadas"
    assert "renameCurrent" in src, "ação renomear ausente"
    assert "dialog.prompt(" in src, "renomear não passa pelo prompt"
    assert "enterEditMode" in src, "ação editar ausente"
    assert "deletePersona" in src, "ação excluir ausente"
    assert 't("common.save")' in src and 't("common.cancel")' in src, (
        "fluxo de edição incompleto"
    )

    # D8: seções explícitas com botões, em vez de checkboxes
    assert 't("appChecklist.inPersona")' in src
    assert 't("appChecklist.outPersona")' in src, "seções da edição ausentes"
    assert 't("appChecklist.addToPersona")' in src, "botão adicionar ausente"
    assert 't("appChecklist.removeFromPersona")' in src, "botão remover ausente"
    assert "inPersona" in src and "outPersona" in src, "computeds das seções ausentes"

    # D2: persistência só no salvar (buffer local)
    assert "localSiteIds" in src
    assert "store.savePersonaSites(" in src
    assert 'v-model="localSiteIds"' not in src, "checkbox voltou para a edição"

    assert not NATIVE_DIALOG.search(src), "diálogo nativo em AppChecklist.js"

    # navegação do CRUD (Fase 2 da store)
    assert 'personaPage.value = "lista"' in store, "criar não navega ao detalhe"
    assert 'personaPage.value = "catalogo"' in store, (
        "excluir não volta ao catálogo"
    )


def test_scripts_and_addons_share_catalog_view() -> None:
    """D5: Scripts e Add-ons montam o mesmo catálogo genérico e listam em
    ordem A→z (sortedScripts / sortedAddons na store)."""
    scripts = SCRIPTS_VIEW.read_text(encoding="utf-8")
    addons = ADDONS_VIEW.read_text(encoding="utf-8")
    store = _dashboard_store_src()

    for view, label in ((scripts, "Scripts"), (addons, "Add-ons")):
        assert "<CatalogView" in view, f"{label} fora do catálogo genérico"
        assert "catalog-header" not in view, f"{label} reimplementou o chrome"
    assert "sortedScripts" in scripts, "scripts fora de ordem A→z"
    assert "sortedAddons" in addons, "add-ons fora de ordem A→z"
    assert "const sortedScripts = computed(" in store
    assert "const sortedAddons = computed(" in store
    # ação Novo continua no header (slot actions); backup migrou para Configuração
    assert 'name="actions"' in CATALOG_VIEW.read_text(encoding="utf-8")
    assert 't("scripts.new")' in scripts
    assert 't("scripts.export")' not in scripts and 't("scripts.import")' not in scripts


def test_persona_toggles_toolbar_only_in_edit_mode() -> None:
    """Não há mais toolbar global de toggles no Dashboard (foram para Geral)."""
    src = DASHBOARD_JS.read_text(encoding="utf-8")

    assert "LockOnLogoutToggle" not in src
    assert "InstallModeToggle" not in src
    assert "store.currentMode === 'edit'" in src


# ----------------------------- web-first-run: onboarding + segurança UI ----

def test_onboarding_wired_in_app_and_auth() -> None:
    """Fase C: SetupView registrada, bootstrap disparado no mount e a FSM
    expõe os estados bootstrap/setup (matriz S1–S9)."""
    app = APP_JS.read_text(encoding="utf-8")
    assert "SetupView" in app, "SetupView fora do app.js"
    assert "auth.bootstrap()" in app, "bootstrap não disparado no mount"

    auth = AUTH_JS.read_text(encoding="utf-8")
    for state in ("bootstrap", "setup"):
        assert f'"{state}"' in auth, f"estado {state} ausente na FSM"
    assert "POST /setup/bootstrap".replace("POST ", "") in auth or \
        "/setup/bootstrap" in auth, "rota de bootstrap ausente"


def test_setup_view_contract() -> None:
    """SetupView: senha única pré-marcada, medidor de força, restore com
    cara-crachá de salt, guias bloqueadas sem 'continuar' e o aviso/bloqueio
    de perfis criptografados (§4.4 do cycle-v3)."""
    setup = (UI / "components" / "SetupView.js").read_text(encoding="utf-8")
    strength = (UI / "lib" / "strength.js").read_text(encoding="utf-8")

    assert "scorePassword" in setup, "medidor fora da SetupView"
    assert "scorePassword" in strength, "módulo de força ausente"
    assert "samePassword = ref(true)" in setup, "checkbox não pré-marcado"
    assert "PasswordPairFields" in setup, "formulário compartilhado ausente"
    assert "/setup/initialize" in setup and "/setup/admin-password" in setup
    assert "/setup/inspect" in setup and "/setup/restore-backup" in setup
    # salt_fp = 8 primeiros bytes em hex (pwm/vault.py) — "cara-crachá"
    assert "slice(0, 8)" in setup, "cara-crachá de salt ausente"
    # bloqueio S5/S6 nunca oferece continuação
    assert "setup.blocked" in setup and "guide" in setup

    # §4.4: qualquer .aes bloqueia a criação da mestra; admin_reset só avisa.
    pt = _locale("pt-br.json")
    assert "Perfis criptografados detectados" in pt["setup.encryptedProfiles"]
    assert "encryptedProfiles" in setup and "aesTotal" in setup, (
        "detecção de .aes fora da SetupView"
    )
    assert "tab === 'password' && !encryptedProfiles" in setup, (
        "formulário de criação não é bloqueado pelos .aes"
    )
    assert "mode === 'admin_reset'" in setup, "reset de admin sumiu"
    assert "setup.adminReset.hashOnly" in setup, (
        "admin_reset não avisa que só mexe no hash"
    )


def test_security_tab_hosts_password_switch_wizard() -> None:
    """D-4/D-8: Configuração → Trocar senhas monta o wizard que fala com
    /vault/password-switch (SSE) e deriva a chave nova no browser.
    Saga (change-master-password-cycle): backup forçado + verificação
    antes do POST, com backup_id obrigatório no corpo."""
    dash = DASHBOARD_JS.read_text(encoding="utf-8")
    wizard = (UI / "components" / "ChangePasswordWizard.js").read_text(encoding="utf-8")
    sidebar = (UI / "components" / "ConfigSidebar.js").read_text(encoding="utf-8")

    assert "ChangePasswordWizard" in dash, "wizard fora do Dashboard"
    assert "store.configPage === 'senhas'" in dash, "Trocar senhas ausente"
    assert "selectTab('config')" in dash, "aba Configuração ausente"
    assert "config.general" in sidebar and "config.profiles" in sidebar
    assert "config.passwords" in sidebar
    assert "/vault/password-switch" in wizard, "rota SSE ausente"
    assert "/vault/password-switch/backup" in wizard, "saga step 1 ausente"
    assert "/vault/password-switch/verify-backup" in wizard, "saga step 2 ausente"
    assert "backup_id" in wizard, "backup_id não vai no POST do switch"
    assert "reauth_required" in wizard, "fluxo de re-login pós-troca ausente"
    assert "deriveKey" in wizard, "chave nova não vem do browser"
    assert "preconditions" in wizard, "pré-condições (409) ignoradas"
    assert "PasswordPairFields" in wizard, (
        "formulário compartilhado com o setup ausente"
    )
    strength = (UI / "lib" / "strength.js").read_text(encoding="utf-8")
    assert "passwordRequirements" in strength, "checklist fora do módulo de força"

    # ciclo v3 (§4): provas reais, formulário único e atalho só-admin.
    assert "/vault/password-switch/verify-master" in wizard, (
        "prova da mestra ATUAL (sentinel) ausente"
    )
    assert "/vault/password-switch/verify-admin" in wizard, (
        "prova do admin ATUAL (bcrypt) ausente"
    )
    assert "/vault/admin-password" in wizard, "troca do admin ausente"
    assert "old_aes_key_b64" in wizard, "prompt da mestra antiga não vai no POST"
    pt = _locale("pt-br.json")
    assert "security.replicated" in wizard, "banner de senha única ausente"
    assert "senha única detectada" in pt["security.replicated"].lower()
    assert "security.divergent" in wizard, "aviso de divergência ausente"
    assert "DIFERENTE" in pt["security.divergent"]
    assert "obrigatórias nesta troca" in pt["security.divergent"], (
        "estado divergente não exige as duas atuais"
    )
    assert "decision" not in wizard and "chooseScope" not in wizard, (
        "radio mestra/admin/ambas ainda no caminho principal"
    )
    assert 'value="both"' not in wizard, "decisão três-vias ainda no template"
    assert "continueFlow" in wizard and "startAdminOnly" in wizard, (
        "caminho principal/atalho só-admin ausentes"
    )
    assert "security.adminOnly" in wizard, "atalho só-admin ausente"
    assert "samePassword" in wizard and "sameAsCurrent" in wizard, (
        "checkbox/estado atual do par novo ausentes"
    )
    assert "security.new.samePassword" in wizard, (
        "checkbox fora do formulário da troca"
    )
    assert "trimPasswordEdges" in wizard, "trim de \\r\\n ausente (F2)"

    # §11 (plano change-master-password-cycle-v2): remediação NO painel de
    # bloqueio — 2 botões com gating do status, sem CLI nem console.
    assert "encrypted_profiles" in wizard, "âncora do bloco de remediação ausente"
    assert "security.remedy.decryptAll" in wizard, "botão A ausente"
    assert "security.remedy.restoreLegacy" in wizard, "botão B ausente"
    assert "/personas/enable-all" in wizard, "enable-all (backend do A) ausente"
    assert "/actions/restore" in wizard, "restore-all (backend do B) ausente"
    assert "rem?.can_decrypt_all" in wizard, "gating do botão A ausente"
    assert "rem?.can_restore_legacy" in wizard, "gating do botão B ausente"
    assert "decryptAll" in wizard and "restoreLegacy" in wizard, (
        "ações dos botões ausentes"
    )
    assert "useDashboardStore" in wizard, "store do dashboard (runApply) não importado"


def test_password_switch_admin_first_and_two_new_password_pages() -> None:
    """Ajustes do owner: provas atuais admin→mestra (como o login) e novas
    senhas em páginas separadas admin→mestra quando independentes."""
    wizard = (UI / "components" / "ChangePasswordWizard.js").read_text(
        encoding="utf-8",
    )
    pt = _locale("pt-br.json")
    en = _locale("en-us.json")

    # Prova atual: admin primeiro; auto-tenta a mesma senha na mestra.
    admin_block = wizard.split("async function verifyAdmin()", 1)[1].split(
        "// Caminho principal", 1
    )[0]
    assert "/vault/password-switch/verify-admin" in admin_block
    assert "/vault/password-switch/verify-master" in admin_block
    assert "if (e.status === 409)" in admin_block
    assert "noAdmin.value = true" in admin_block
    assert "divergent.value = true" in admin_block
    assert "samePassword.value = false" in admin_block
    assert 'oldKeyB64 = ""' in admin_block
    assert "curMaster.value = adminPwd" in admin_block
    assert "adminOk.value = true" in admin_block

    senhas = wizard.split("currentPhase === 'senhas'")[1].split(
        "Passo: backup", 1
    )[0]
    normal_senhas = senhas.split("<template v-else>", 1)[1]
    assert normal_senhas.index("security.currentAdmin") < normal_senhas.index(
        "security.currentMaster"
    ), "ordem admin→mestra violada na prova atual"
    assert 'v-if="!noAdmin"' in senhas
    assert "verifyAdmin" in senhas and "verifyMaster" in senhas
    assert "alert alert-warning" in senhas and 't("security.divergent")' in senhas
    assert "security.adminVerified" in senhas
    assert "masterOk && (adminOk || noAdmin)" in wizard
    assert "if (!(masterOk.value && (adminOk.value || noAdmin.value))) return;" in wizard
    assert "function startAdminOnly() {\n            if (!adminOk.value) return;" in wizard
    assert 'v-if="resumeMode"' in senhas

    # Novas senhas: páginas separadas admin → mestra no par independente.
    assert 'const newPage = ref("admin")' in wizard
    assert "twoNewPages" in wizard and "onMasterNewPage" in wizard
    for fn in ("goMasterNew", "backToAdminNew", "onNewSubmit"):
        assert f"function {fn}()" in wizard
    nova = wizard.split("currentPhase === 'nova'")[1].split(
        "<!-- Confirmação", 1
    )[0]
    assert '<template v-if="twoNewPages">' in nova
    assert '<template v-if="onMasterNewPage">' in nova
    assert nova.index("onMasterNewPage") < nova.index("security.new.adminPassword")
    assert 't("security.continue")' in nova
    assert 't("common.back")' in nova and "backToAdminNew" in nova
    assert '<button v-if="!confirmed" type="button"' in nova, (
        "Voltar de navegação da página mestra duplicado na confirmação"
    )
    assert "function backToAdminNew() {\n            newPage.value = \"admin\";\n            confirmed.value = false;\n        }" in wizard
    assert "security.new.samePassword" in nova
    assert "security.new.singlePassword" in nova
    assert "security.new.adminPassword" in nova
    assert "security.new.masterPassword" in nova
    assert "security.new.independentHint" in nova
    assert "sameAsCurrent" in nova
    assert "adminOnly" in wizard and "noAdmin" in wizard
    reset = wizard.split("function resetCurrentProof()", 1)[1].split(
        "async function submit()", 1
    )[0]
    assert 'newPage.value = "admin"' in reset
    submit_block = wizard.split("async function submit()", 1)[1].split(
        "function backToLogin()", 1
    )[0]
    assert submit_block.count('newPage.value = "admin"') >= 2

    assert pt["security.divergent"] == (
        "Senha de administrador correta — a senha mestra é DIFERENTE. "
        "Informe-a: as duas são obrigatórias nesta troca."
    )
    assert en["security.divergent"] == (
        "Administrator password is correct — the master password is DIFFERENT. "
        "Enter it: both are required for this switch."
    )
    assert pt["security.new.singlePassword"] == (
        "Nova senha única (administrador e mestra)"
    )
    assert en["security.new.singlePassword"] == (
        "New single password (administrator and master)"
    )
    assert pt["security.adminVerified"] == "Senha de administrador verificada"
    assert en["security.adminVerified"] == "Administrator password verified"


def test_password_switch_derives_from_new_and_proves_replicated_admin() -> None:
    """§2.1/§2.2/§2.3 (rev. 2026-11-03): a chave nova não pode sair da
    mestra ATUAL; o admin replicado é provado pelo mesmo string da mestra;
    falha parcial avisa que o admin já mudou."""
    wizard = (UI / "components" / "ChangePasswordWizard.js").read_text(
        encoding="utf-8",
    )

    assert "resumeMode.value ? curMaster.value : newM.value" in wizard, (
        "chave nova ainda derivada da senha ATUAL"
    )
    assert "replicated.value ? curMaster.value : curAdmin.value" in wizard, (
        "admin replicado ainda envia current_admin_password vazio"
    )
    assert "adminChanged" in wizard, "sucesso não sinaliza admin trocada"
    assert "JÁ foi trocada" not in wizard, (
        "copy antiga de falha parcial ainda afirma admin trocada"
    )
    assert "security.failure.notComplete" in wizard, (
        "falha v4 não informa que a admin foi restaurada"
    )
    assert "admin foi restaurada" in _locale("pt-br.json")["security.failure.notComplete"]
    assert "resetCurrentProof" in wizard, (
        "reset do wizard ausente"
    )


def test_password_switch_backup_refs_are_exposed_and_reset() -> None:
    """P0 do passo de backup (2026-12-11): `backup`/`verified` são usados no
    template, mas ficavam fora do return do setup() — o passo "verificar"
    estourava em `backup.dir` e a tela ficava vazia. O novo backup também
    precisa invalidar a verificação anterior."""
    wizard = (UI / "components" / "ChangePasswordWizard.js").read_text(
        encoding="utf-8",
    )
    return_block = wizard.split("return {", 1)[1].split("\n        };", 1)[0]

    assert "backup, verified" in return_block, (
        "refs do passo de backup fora do return do setup()"
    )
    assert "backup?.dir" in wizard, (
        "template do passo 'verificar' ainda acessa backup.dir sem guarda"
    )
    assert "verified.value = null" in wizard, (
        "novo backup não invalida a verificação anterior"
    )
    assert "backup.value = null" in wizard, (
        "reset do wizard não limpa o backup anterior"
    )


def test_v4_maintenance_session_backup_and_recovery_ui() -> None:
    """v4: gate de sessão, aviso de sites, latest/stale e recuperação."""
    wizard = (UI / "components" / "ChangePasswordWizard.js").read_text(
        encoding="utf-8",
    )
    auth = (UI / "stores" / "auth.js").read_text(encoding="utf-8")

    for token in ("renewSession", "/auth/renew", "remainingSeconds"):
        assert token in auth, f"renovação de sessão ausente: {token}"
    for token in (
        "renewalRequired",
        "security.renewal.title",
        "security.renewal.remaining",
        "unlinkedSites",
        "acknowledgeUnlinked",
        "acknowledged_unlinked_ids",
        "/vault/password-switch/restore/preview",
        "/vault/password-switch/restore",
        "/vault/password-switch/discard",
        "/vault/password-switch/resume",
        "RESTAURAR",
        "DESCARTAR",
        "maintenanceState",
    ):
        assert token in wizard, f"contrato v4 ausente no wizard: {token}"


def test_password_form_shared_by_setup_and_switch() -> None:
    """§4.1/2.5: setup e troca usam a MESMA fonte de formulário (1 ou 2
    pares, medidor e checklist); só o wizard prova as senhas atuais antes."""
    setup = (UI / "components" / "SetupView.js").read_text(encoding="utf-8")
    wizard = (UI / "components" / "ChangePasswordWizard.js").read_text(
        encoding="utf-8",
    )
    pair = (UI / "components" / "PasswordPairFields.js").read_text(
        encoding="utf-8",
    )
    strength = (UI / "lib" / "strength.js").read_text(encoding="utf-8")

    assert "PasswordPairFields" in setup and "PasswordPairFields" in wizard, (
        "formulário de criação não é compartilhado"
    )
    for token in ("passwordRequirements", "scorePassword", "PasswordRequirements"):
        assert token in pair, f"regra {token} fora da fonte única"
    assert "passwordRequirements" in strength, "checklist fora do módulo de força"

    # 1 par unificado × 2 pares independentes nos dois fluxos.
    assert 'v-if="samePassword"' in setup and "v-else" in setup
    assert 'v-if="unify"' in wizard and "v-else" in wizard
    assert 'v-model="adminPwd"' in setup and 'v-model:second="adminPwd2"' in setup
    assert 'v-model="masterPwd"' in setup and 'v-model:second="masterPwd2"' in setup
    assert 'v-model="newA"' in wizard and 'v-model:second="newA2"' in wizard
    assert 'v-model="newM"' in wizard and 'v-model:second="newM2"' in wizard
    assert "setup.samePassword" in setup, "label do setup fora do catálogo"
    assert "security.new.samePassword" in wizard, (
        "checkbox divergente entre os fluxos"
    )
    pt = _locale("pt-br.json")
    assert pt["security.new.samePassword"] == pt["setup.samePassword"], (
        "checkbox divergente entre os fluxos"
    )


def test_auth_honest_login_and_trim() -> None:
    """F1/F2/F3 (plano change-master-password-cycle-v2 §6): login honesto no
    duplo gate (admin ok, mestra divergente), trim de \\r\\n nas pontas e
    diagnóstico de contagem no 401."""
    crypto = (UI / "lib" / "crypto.js").read_text(encoding="utf-8")
    auth = (UI / "stores" / "auth.js").read_text(encoding="utf-8")
    login = (UI / "components" / "LoginView.js").read_text(encoding="utf-8")
    unlock = (UI / "components" / "UnlockView.js").read_text(encoding="utf-8")
    setup = (UI / "components" / "SetupView.js").read_text(encoding="utf-8")

    assert "trimPasswordEdges" in crypto, "helper de trim ausente"
    assert "/^[\\r\\n]+|[\\r\\n]+$/" in crypto, (
        "trim só de quebras de linha — NUNCA espaços"
    )
    assert "trimPasswordEdges(password.value)" in login, "login sem trim (F2)"
    assert "trimPasswordEdges(masterPassword.value)" in unlock, "unlock sem trim (F2)"
    assert "trimPasswordEdges" in setup, "setup sem trim (F2)"

    assert "login.masterDifferent" in auth, (
        "login honesto (F1): admin ok + mestra divergente tem que dizer"
    )
    assert "senha mestre é diferente" in _locale("pt-br.json")["login.masterDifferent"]
    assert "e.status === 401" in auth, "F1 deve distinguir 401 de outras falhas"

    assert "attemptedLen" in login and "attemptedLen" in unlock, (
        "diagnóstico de contagem no 401 ausente (F3)"
    )


def test_auth_error_tone_warning_for_divergent_master() -> None:
    """Aviso laranja no login quando admin OK e mestra diferente; senha de
    admin errada/outros erros continuam vermelhos."""
    auth = AUTH_JS.read_text(encoding="utf-8")
    unlock = UNLOCK_VIEW.read_text(encoding="utf-8")
    login = (UI / "components" / "LoginView.js").read_text(encoding="utf-8")

    assert 'const errorTone = ref("danger")' in auth
    assert "errorTone, currentView" in auth
    login_block = auth.split("async function login(password)", 1)[1].split(
        "async function postDerivedKey", 1
    )[0]
    assert "errorTone.value = \"warning\"" in login_block
    assert "errorTone.value = \"danger\"" in login_block
    assert "if (e.status === 401)" in login_block
    assert 't("login.masterDifferent")' in login_block
    # resets relevantes
    for fn in ("backToLogin", "ackSessionExpired", "onLockComplete"):
        block = auth.split(f"function {fn}()", 1)[1].split("}", 1)[0]
        assert 'errorTone.value = "danger"' in block, f"{fn} não resetou o tom"
    unlock_block = auth.split("async function unlock(", 1)[1].split(
        "function enterLockingMode", 1
    )[0]
    assert unlock_block.count('errorTone.value = "danger"') >= 2

    assert "auth.errorTone === 'warning' ? 'alert-warning' : 'alert-danger'" in unlock
    assert "auth.errorTone === 'warning' ? 'alert-warning' : 'alert-danger'" in login
    assert "attemptHint" in unlock


def test_responsive_tokens_targets_safe_area_and_motion() -> None:
    """responsive-ui D10/D11 + tema Nord: viewport-fit, tokens, alvos ≥44px,
    foco visível, reduced motion e helpers de safe-area."""
    html = (UI / "index.html").read_text(encoding="utf-8")
    theme = (UI / "theme.css").read_text(encoding="utf-8")

    assert "viewport-fit=cover" in html
    for token in (
        "env(safe-area-inset-top",
        "env(safe-area-inset-bottom",
        "env(safe-area-inset-left",
    ):
        assert token in html, f"token ausente: {token}"
    assert '<link href="./theme.css" rel="stylesheet">' in html
    assert (
        html.index("./vendor/bootstrap.min.css")
        < html.index("./theme.css")
        < html.index("<style>")
    ), "theme.css precisa ficar entre o Bootstrap e o CSS de layout"
    assert "--bg: #2e3440" in theme and "--bg: #eceff4" in theme
    assert "--border-control: #929aaa" in theme
    assert "--border-control: #4c566a" in theme
    assert ":focus-visible" in html
    assert "outline: 3px solid var(--focus-ring)" in html
    assert "outline-offset: 2px" in html
    assert "prefers-reduced-motion: reduce" in html
    assert "transition-duration: 0.01ms !important" in html
    assert ".btn:disabled" in html and "background-color: transparent !important" in html
    assert "min-height: 44px" in html
    assert ".persona-item { min-height: 44px; }" in html
    assert ".card-check-hit, .row-check-hit" in html
    assert "min-width: 44px; min-height: 44px;" in html
    assert ".safe-bottom" in html


def test_responsive_shell_two_modes_and_actions_sheet() -> None:
    """responsive-ui D1–D5: shell desktop/compacto, AppActions única por
    breakpoint, taskbar/rail, sheet acessível e subnavegação inline."""
    dash = DASHBOARD_JS.read_text(encoding="utf-8")
    actions = (UI / "components" / "AppActions.js").read_text(encoding="utf-8")
    persona_side = (UI / "components" / "PersonaSidebar.js").read_text(encoding="utf-8")
    html = (UI / "index.html").read_text(encoding="utf-8")

    assert 'window.matchMedia("(max-width: 1023.98px)")' in dash
    assert "addEventListener(\"change\"" in dash and "removeEventListener(\"change\"" in dash
    assert "onUnmounted" in dash
    assert '<AppActions variant="header" />' in dash
    assert '<AppActions v-if="isCompact && actionsOpen" variant="sheet"' in dash
    assert "compact-appbar" in dash and "compact-nav" in dash
    assert "selectTab('personas')" in dash and "selectTab('config')" in dash
    assert "aria-current" in dash
    assert "aria-controls=\"pwm-actions-sheet\"" in dash
    assert ":aria-expanded=\"actionsOpen" in dash
    assert "store.selectPersonaCatalog()" in dash and "store.selectEstadoAtual()" in dash
    assert "store.installMode" not in dash
    assert "selectPersonaCatalog" in persona_side and "selectEstadoAtual" in persona_side
    assert 'v-if="!isCompact"' in dash
    assert "selectConfigPage('senhas')" in dash
    # a sidebar desktop continua montando os wrappers por seção
    for comp in ("PersonaSidebar", "ScriptsSidebar", "AddonsSidebar"):
        assert f"<{comp} v-" in dash
    assert "<ConfigSidebar" in dash

    # ações globais no componente compartilhado
    for key in ("syncSites", "LocaleSwitch", "SecureLockBtn", "dashboard.cancelEdit"):
        assert key in actions, f"ação global ausente: {key}"
    assert 'role="dialog"' in actions and 'aria-modal="true"' in actions
    assert "@click.self" in actions
    assert 'e.key === "Escape"' in actions
    assert "previousFocus" in actions and "focus()" in actions
    assert "confirmLock" in (UI / "components" / "SecureLockBtn.js").read_text(
        encoding="utf-8"
    )
    assert "SecureLockBtn" in actions and ":confirm-lock=\"true\"" in actions

    # CSS compacto, sheet, safe-area e variante landscape curto
    assert ".compact-appbar" in html
    assert ".compact-nav-inner" in html and "max-width: 600px" in html
    assert ".actions-sheet" in html and "90dvh" in html
    assert "max-width: 1023.98px" in html
    assert "max-height: 480px" in html and "orientation: landscape" in html
    assert "width: calc(72px + var(--pwm-safe-left))" in html
    assert ".persona-subnav" in html and ".pwm-segmented" in html
    assert ".persona-grid > .col" in html
    # wrapper do Dashboard não herda .container do Bootstrap (sem :has())
    app = APP_JS.read_text(encoding="utf-8")
    assert '<main class="flow-container"' in app
    assert ":class=\"auth.currentView === 'Dashboard' ? 'pwm-shell-container' : 'container'\"" in app
    assert "main.pwm-shell-container" in html
    assert "flow-container:has(" not in html and ":has(> .pwm-shell" not in html
    assert "max-width: none;" in html
    assert "padding-left: 0;" in html and "padding-right: 0;" in html
    assert ".catalog-tools, .catalog-actions { flex-wrap: wrap; max-width: 100%; }" in html


def test_detail_context_compact_appbar_and_script_hierarchy() -> None:
    """responsive-ui D6/D7: app bar contextual, H1 no corpo, menu overflow e
    hierarquia compacta do detalhe de Script."""
    dash = DASHBOARD_JS.read_text(encoding="utf-8")
    detail_lib = (UI / "lib" / "detailContext.js").read_text(encoding="utf-8")
    scripts = SCRIPTS_VIEW.read_text(encoding="utf-8")
    addons = ADDONS_VIEW.read_text(encoding="utf-8")
    checklist = APP_CHECKLIST.read_text(encoding="utf-8")
    html = (UI / "index.html").read_text(encoding="utf-8")

    assert "provide(\"pwmDetailContext\", detailContext)" in dash
    assert "useDetailContext" in detail_lib and "onUnmounted" in detail_lib
    for src in (scripts, addons, checklist):
        assert "useDetailContext" in src
    assert "detail-compact-heading" in scripts
    assert "detail-compact-heading" in addons
    assert "detail-compact-heading" in checklist
    for src in (scripts, addons, checklist):
        assert "detail-header" in src
        assert "detail-header-row" in src
        assert "detail-header-left" in src
        assert "detail-header-main" in src
        assert "detail-header-actions" in src
    assert "detail-header-title" not in addons
    assert '<i class="bi bi-puzzle me-1"></i>' not in addons

    # Addons: seletor global saiu do catálogo (vive em Configuração → Geral);
    # ações no overflow compacto via detailContext
    assert '<template #tools>' not in addons
    assert 'toggleMode' not in addons
    general = (UI / "components" / "ConfigGeneralView.js").read_text(encoding="utf-8")
    assert general.count('@click="toggleMode(') == 2
    assert "store.downloadAddonEnvelope(configSource.value)" in addons
    assert "configSource.value)" in addons
    assert "pickImport" in addons
    assert 'id: "download"' in addons and 'id: "load"' in addons
    assert "bi-download" in addons and "bi-upload" in addons

    # app bar contextual
    assert "detailContext" in dash
    assert "compact-detail-bar" in dash and "compact-detail-title" in dash
    assert ":aria-label=\"t('common.back')\"" in dash
    assert "aria-haspopup=\"menu\"" in dash
    assert "aria-controls=\"pwm-detail-menu\"" in dash
    assert 'role="menu"' in dash and 'role="menuitem"' in dash
    assert "detail-menu-divider" in dash
    assert "runDetailAction" in dash and "detailContext.onBack" in dash
    assert "detailContext.edit.active" in dash and "common.cancel" in dash and "common.save" in dash
    # ações contextuais reutilizam handlers existentes
    assert "openEdit" in scripts and "removeScript" in scripts
    assert "enterEditMode" in checklist and "deletePersona" in checklist
    assert "renameCurrent" in checklist
    # menu/foco/escape
    assert "e.key === \"Escape\"" in dash and "closeDetailMenu(true)" in dash
    assert '[role="menuitem"]:not(:disabled)' in dash

    # CSS compartilhado de header: esquerda flexível/truncada, ações fixas
    assert ".detail-header-row" in html
    assert "flex: 1 1 auto; min-width: 0;" in html
    assert ".detail-header-actions" in html
    assert "flex: 0 0 auto; flex-shrink: 0;" in html
    assert ".detail-title" in html and "text-overflow: ellipsis;" in html
    assert ".pwm-shell.is-compact .detail-header {" in html

    # D7: template rebaixado, seleção e lote compactos
    assert "scripts-template-row" in scripts
    assert "scripts-template-add-btn" not in scripts
    assert "template-add-btn" in scripts and "template-remove-btn" in scripts
    assert "scripts.templateAddShort" in scripts and "scripts.templateAdd" in scripts
    assert "scripts-selection-bar" in scripts and "scripts-select-all" in scripts
    assert "scripts.addSelectedShort" in scripts and "scripts.removeSelectedShort" in scripts
    assert "scripts-detail-list" in scripts
    assert ".detail-compact-heading" in html
    assert ".compact-only" in html
    assert "-webkit-line-clamp: 2" in html
    assert ".scripts-template-row .template-add-btn" in html
    assert "padding-bottom: calc(1.5rem + var(--pwm-safe-bottom))" in html


def test_script_modal_sheet_and_preference_editor() -> None:
    """responsive-ui D8: sheet compacto, textarea de descrição, contador,
    cards de pref com labels, switch booleano, trash 44px e footer 50/50."""
    view = SCRIPTS_VIEW.read_text(encoding="utf-8")
    html = (UI / "index.html").read_text(encoding="utf-8")
    en = _locale("en-us.json")
    pt = _locale("pt-br.json")

    assert "script-modal-backdrop" in view and "pwm-modal script-modal" in view
    assert 'role="dialog"' in view and 'aria-modal="true"' in view
    assert "script-modal-handle" in view
    assert 'aria-labelledby="script-modal-title"' in view
    assert '<textarea id="script-modal-description" rows="2"' in view
    assert 't("scripts.modal.newTitle")' in view and 't("scripts.modal.editTitle")' in view
    assert 't("scripts.modal.prefs")' in view
    assert "modal.rows.length" in view
    assert 't("scripts.modal.addPref")' in view
    for label in ("scripts.modal.keyLabel", "scripts.modal.typeLabel",
                  "scripts.modal.valueLabel"):
        assert label in view
    assert 'autocapitalize="off"' in view and 'autocorrect="off"' in view
    assert 'spellcheck="false"' in view
    assert ":inputmode=\"r.type === 'integer' ? 'numeric' : null\"" in view
    assert 'type="checkbox" role="switch"' in view
    assert "setBool(r, $event)" in view
    assert 't("scripts.modal.enabled")' in view and 't("scripts.modal.disabled")' in view
    assert "pref-bool-literal" in view
    assert 'aria-label="t(\'scripts.modal.removePref\')"' in view.replace(
        ':aria-label="t(\'scripts.modal.removePref\')"', 'aria-label="t(\'scripts.modal.removePref\')"'
    )
    assert 'bi-trash' in view and "bi-x-lg" not in view.split("script-modal")[1]
    assert 'value="text"' in view and 'value="integer"' in view and 'value="boolean"' in view
    assert "pref-card" in view and "pref-grid" in view and "pref-switch" in view
    assert "visualViewport" in view and "removeEventListener(\"resize\"" in view
    assert "script-modal-footer" in view
    assert "script.title" not in view
    assert pt["scripts.modal.prefs"] == "Preferências (about:config)"
    assert en["scripts.modal.enabled"] == "Enabled"

    # CSS: sheet full-width embaixo + grid 2 colunas + fallback <360 + safe-area
    assert ".script-modal-backdrop { align-items: flex-end; padding: 0; }" in html
    assert "border-radius: 1rem 1rem 0 0;" in html
    assert "grid-template-columns: minmax(0, 1fr) minmax(0, 1.4fr);" in html
    assert "@media (max-width: 359.98px)" in html
    assert ".pref-remove-btn" in html and "width: 44px; height: 44px;" in html
    assert ".pref-switch" in html and ".pref-mono" in html
    assert ".script-modal-footer .btn { flex: 1 1 0; min-height: 48px; }" in html
    assert "var(--pwm-safe-bottom)" in html
    assert "var(--pwm-vvh" in html


def test_log_lives_in_security_tab_only() -> None:
    """responsive-ui D9: sem log-panel global; painel recolhível na aba
    Segurança, empurrando o conteúdo, com copiar/limpar e clearLog local."""
    dash = DASHBOARD_JS.read_text(encoding="utf-8")
    log = ACTION_LOG.read_text(encoding="utf-8")
    store = DASHBOARD_STORE.read_text(encoding="utf-8")
    html = (UI / "index.html").read_text(encoding="utf-8")

    assert '<div class="log-panel">' not in dash
    assert ".log-panel" not in html and "log-panel " not in dash
    assert "--log-h" not in html
    assert "store.mainTab === 'config' && store.configPage === 'senhas'" in dash
    assert 'class="security-log-panel"' in dash
    assert '<ActionLog embedded />' in dash
    assert "logOpen = ref(false)" in dash
    assert 'aria-controls="security-log-body"' in dash
    assert ":aria-expanded=\"logOpen" in dash
    assert "copyLog" in dash and "navigator.clipboard" in dash
    assert "document.execCommand(\"copy\")" in dash
    assert "store.clearLog()" in dash
    assert 't("actionLog.debugTitle")' in dash
    assert 't("actionLog.copy")' in dash and 't("actionLog.clear")' in dash

    assert "embedded" in log
    assert 'v-if="!embedded"' in log
    assert "actionLog.title" in log

    assert "function clearLog()" in store and "log.value = []" in store
    assert "clearLog," in store
    assert 'Api.delete("/logs' not in store and '"/log"' not in store

    assert ".security-log-panel" in html
    assert ".security-log-body" in html and "min(220px, 35dvh)" in html
    assert "min(120px, 30dvh)" in html
    assert "overflow-wrap: anywhere" in html
    assert "font-size: 12px" in html and "line-height: 1.5" in html
    assert "min-height: 48px" in html


def test_compact_container_sync_breakpoint_and_defensive_css() -> None:
    """Container do Dashboard sem .container, isCompact síncrono no primeiro
    paint e CSS defensivo contra overflow em 320–700px."""
    app = APP_JS.read_text(encoding="utf-8")
    dash = DASHBOARD_JS.read_text(encoding="utf-8")
    html = (UI / "index.html").read_text(encoding="utf-8")

    assert "class=\"container flow-container\"" not in app
    assert "class=\"flow-container\"" in app
    assert "'pwm-shell-container' : 'container'" in app
    assert 'const compactQuery = window.matchMedia("(max-width: 1023.98px)");' in dash
    assert "const isCompact = ref(compactQuery.matches);" in dash
    assert "const isCompact = ref(false);" not in dash
    assert 'compactQuery.addEventListener("change", onCompactChange)' in dash
    assert 'compactQuery.removeEventListener("change", onCompactChange)' in dash
    assert "onUnmounted" in dash

    # desktop ≥1024 preserva larguras do container Bootstrap
    assert "main.pwm-shell-container {" in html
    assert "@media (min-width: 1024px)" in html
    assert "main.pwm-shell-container { max-width: 960px; }" in html
    assert "main.pwm-shell-container { max-width: 1140px; }" in html
    assert "main.pwm-shell-container { max-width: 1320px; }" in html
    assert "main.container.flow-container" not in html

    # compacto full-width defensivo
    assert ".pwm-shell {\n            width: 100%; max-width: 100%; min-width: 0;\n        }" in html
    assert "width: 100%; max-width: 100%; min-width: 0;" in html
    assert ".compact-brand > span {" in html
    assert "text-overflow: ellipsis; white-space: nowrap;" in html
    assert "overflow-x: hidden" not in html


def test_catalog_export_import_icons_convention() -> None:
    """Convenção do owner: Exportar = bi-upload; Importar = bi-download."""
    config = CONFIG_DATA.read_text(encoding="utf-8")

    assert '<i class="bi bi-upload me-1"></i>{{ t("data.personasExportOnly") }}' in config
    assert '<i class="bi bi-upload me-1"></i>{{ t("data.personasExportFull") }}' in config
    assert '<i class="bi bi-download me-1"></i>{{ t("data.personasImport") }}' in config
    assert '<i class="bi bi-upload me-1"></i>{{ t("data.scriptsExport") }}' in config
    assert '<i class="bi bi-download me-1"></i>{{ t("data.scriptsImport") }}' in config
    assert config.count("bi-upload") == 3
    assert config.count("bi-download") == 2


def test_edit_and_rename_icons_convention() -> None:
    """Editar = lápis em papel (bi-pencil-square); Renomear = glifo local
    'a' + cursor de texto (pwm-icon-rename), inclusive no overflow compacto."""
    checklist = APP_CHECKLIST.read_text(encoding="utf-8")
    scripts = SCRIPTS_VIEW.read_text(encoding="utf-8")
    html = (UI / "index.html").read_text(encoding="utf-8")

    assert ".pwm-icon-rename" in html
    assert '.pwm-icon-rename::before' in html
    assert 'content: "a";' in html
    assert '.pwm-icon-rename::after' in html
    assert 'content: "\\f2e2";' in html
    assert "font-family: bootstrap-icons !important;" in html

    assert checklist.count('icon: "pwm-icon-rename"') == 1
    assert checklist.count('icon: "bi-pencil-square"') == 1
    assert checklist.count('<i class="bi pwm-icon-rename"></i>') == 1
    assert checklist.count('<i class="bi bi-pencil-square"></i>') == 1
    assert "bi-list-check" not in checklist
    assert 'class="bi bi-pencil"' not in checklist
    assert "pwm-icon-rename" not in scripts
    assert scripts.count('icon: "bi-pencil-square"') == 1
    assert '<i class="bi bi-pencil-square me-1"></i>' in scripts
    assert 'class="bi bi-pencil me-1"' not in scripts


def test_ui_index_has_no_remote_assets() -> None:
    """A UI abre offline e não executa código de CDN (senha mestra)."""
    html = (UI / "index.html").read_text(encoding="utf-8")

    assert not re.search(r'(src|href)="https?://', html)
    assert "unpkg.com" not in html and "jsdelivr.net" not in html


def test_ui_vendor_closure() -> None:
    html = (UI / "index.html").read_text(encoding="utf-8")
    block = re.search(r'<script type="importmap">(.*?)</script>', html, re.DOTALL)
    assert block, "importmap ausente"

    entries = re.findall(r'"([^"]+)":\s*"([^"]+)"', block.group(1))
    assert {spec for spec, _ in entries} == {
        "vue", "pinia", "vue-demi", "@vue/devtools-api"
    }
    for spec, target in entries:
        assert target.startswith("./"), f"{spec} não é local: {target}"
        assert (UI / target[2:]).is_file(), f"{spec} → arquivo ausente: {target}"

    for js in (UI / "vendor").rglob("*.js"):
        for rel in re.findall(
            r"""from\s+['"](\./[^'"]+)['"]""", js.read_text(encoding="utf-8")
        ):
            assert (js.parent / rel).is_file(), f"{js.name} → {rel} ausente"


def test_all_ui_js_parse_as_esm(tmp_path) -> None:
    """Gate ESM de verdade: `node --check` sobre cópia `.mjs` de cada ui/*.js.

    Como `.js` o node parseia como script e NÃO pega template literal
    quebrado (crase crua fechando a string — incidente 2026-10-18: página
    inteira em branco com gate verde)."""
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        pytest.skip("node indisponível")
    broken: list[str] = []
    for src in sorted(UI.rglob("*.js")):
        probe = tmp_path / (src.stem + ".mjs")
        probe.write_bytes(src.read_bytes())
        proc = subprocess.run(
            [node, "--check", str(probe)], capture_output=True, text=True,
            check=False,
        )
        if proc.returncode != 0:
            first_err = proc.stderr.strip().splitlines()[-1]
            broken.append(f"{src.relative_to(UI.parent)}: {first_err}")
    assert not broken, "JS inválido como ESM:\n" + "\n".join(broken)


# ------------------------------------------------ i18n: JSON e fallback ----

I18N_JS = UI / "lib" / "i18n.js"
LOCALES = UI / "locales"
LOCALE_SWITCH = UI / "components" / "LocaleSwitch.js"


def _locale(name: str) -> dict:
    return json.loads((LOCALES / name).read_text(encoding="utf-8"))


def test_i18n_json_parse_and_terms() -> None:
    pt = _locale("pt-br.json")
    en = _locale("en-us.json")
    for catalog in (pt, en):
        for key in ("terms.persona", "terms.script", "terms.addon",
                    "terms.pwaManager"):
            assert key in catalog, f"termo canônico ausente: {key}"
        assert catalog["terms.pwaManager"] == "PWA Manager"


def test_backup_origin_keys_cover_producers() -> None:
    origins = {"auto", "manual", "restore", "unlock_conflict"}
    for name in ("pt-br.json", "en-us.json"):
        catalog = _locale(name)
        for origin in origins:
            assert f"backups.origin.{origin}" in catalog, (name, origin)


def test_i18n_catalog_parity() -> None:
    pt = _locale("pt-br.json")
    en = _locale("en-us.json")
    assert set(pt) == set(en), (
        f"chaves divergentes: só pt={sorted(set(pt) - set(en))}, "
        f"só en={sorted(set(en) - set(pt))}"
    )


def test_i18n_used_keys_exist() -> None:
    keys = set()
    for path in sorted(UI.rglob("*.js")):
        src = path.read_text(encoding="utf-8")
        keys.update(re.findall(
            r"""(?<![A-Za-z0-9_$])\$?t\(\s*["']([^"']+)["']""", src
        ))
    catalogs = [_locale("pt-br.json"), _locale("en-us.json")]
    for key in sorted(keys):
        for catalog in catalogs:
            assert key in catalog, f"chave usada sem tradução: {key}"


def test_i18n_fallback_is_en_us() -> None:
    src = I18N_JS.read_text(encoding="utf-8")
    assert 'const FALLBACK = "en-US"' in src
    assert "catalogs[FALLBACK]" in src, "fallback de catálogo ausente"
    assert "?? fallback[key]" in src, "fallback de chave ausente"


def test_i18n_locale_persistence() -> None:
    src = I18N_JS.read_text(encoding="utf-8")
    assert 'const STORAGE_KEY = "pwm.locale"' in src
    assert 'const SYSTEM = "system"' in src
    assert "export const localePreference = ref(SYSTEM)" in src
    assert "localStorage.setItem(STORAGE_KEY, value)" in src
    assert "document.documentElement.lang = locale.value" in src
    assert "languagechange" in src and "localePreference.value === SYSTEM" in src


def test_i18n_system_is_default_and_falls_back_to_en_us() -> None:
    src = I18N_JS.read_text(encoding="utf-8")
    assert "return normalize(saved) || SYSTEM;" in src
    assert "localePreference.value = storedPreference();" in src
    assert "function browserLocale()" in src
    assert 'if (lower.startsWith("pt")) return "pt-BR";' in src
    assert 'if (lower.startsWith("en")) return "en-US";' in src
    assert "return FALLBACK;" in src
    assert "setLocale('system')" in LOCALE_SWITCH.read_text(encoding="utf-8")


def test_locale_switch_mounted() -> None:
    app = APP_JS.read_text(encoding="utf-8")
    dash = DASHBOARD_JS.read_text(encoding="utf-8")
    switch = LOCALE_SWITCH.read_text(encoding="utf-8")
    html = (UI / "index.html").read_text(encoding="utf-8")

    actions = (UI / "components" / "AppActions.js").read_text(encoding="utf-8")
    assert "LocaleSwitch" in app and "<LocaleSwitch />" in app
    assert "AppActions" in dash and "<AppActions" in dash
    assert "LocaleSwitch" in actions
    assert "./components/LocaleSwitch.js" in html
    assert app.index("<LocaleSwitch />") < app.index("<ThemeSwitch />")
    header = actions.split("v-else", 1)[0]
    sheet = actions.split("v-else", 1)[1]
    assert "<LocaleSwitch />" in header
    assert '<LocaleSwitch variant="row" />' in sheet
    assert header.index("<LocaleSwitch />") < header.index("<ThemeSwitch />")
    assert sheet.index('<LocaleSwitch variant="row" />') < sheet.index(
        '<ThemeSwitch variant="row" />'
    )
    assert "./components/AppActions.js" in html
    assert "aria-pressed" in switch and "<svg" in switch
    assert "setLocale('system')" in switch
    assert "setLocale('pt-BR')" in switch and "setLocale('en-US')" in switch
    assert "localePreference" in switch and "bi-globe" in switch
    assert "locale.system" in switch
    assert 'class="locale-switch"' in switch and "btn-group" not in switch
    assert "variant === 'row'" in switch and 'class="locale-label"' in switch
    assert ".locale-label" in html
    assert _locale("pt-br.json")["locale.system"] == "Automático"
    assert _locale("en-us.json")["locale.system"] == "Automatic"


def test_theme_and_locale_selectors_use_rounded_toggle() -> None:
    html = (UI / "index.html").read_text(encoding="utf-8")
    style = re.search(r"<style>(.*?)</style>", html, re.DOTALL).group(1)
    compact = re.sub(r"\s+", " ", style)
    assert ".pwm-theme-switch, .locale-switch {" in compact
    assert ".pwm-theme-switch .pwm-theme-btn, .locale-switch .locale-btn {" in compact
    assert "border-radius: 999px" in compact
    assert ".locale-switch .locale-btn--active" in compact
    assert ".pwm-theme-switch .pwm-theme-btn--active" in compact


def test_i18n_no_html_values() -> None:
    tag = re.compile(r"</?[a-z][^>]*>", re.IGNORECASE)
    for name in ("pt-br.json", "en-us.json"):
        for key, value in _locale(name).items():
            assert not tag.search(value), f"HTML no catálogo em {name}: {key}"


def test_no_hardcoded_ui_text() -> None:
    """Guard focado: texto visível em templates fora do catálogo.

    Allowlist: nomes próprios/códigos técnicos que não são tradução de IU.
    """
    text_node = re.compile(r">\s*([A-Za-zÀ-ÿ][^<>{}\n]*?)\s*<")
    allowed = {
        "PWA Manager", "PT", "EN", "true", "false", "firefoxpwa",
    }
    offenders = []
    for path in sorted((UI / "components").glob("*.js")):
        src = path.read_text(encoding="utf-8")
        if "template: `" not in src:
            continue
        template = src.split("template: `", 1)[1]
        template = re.sub(r"<!--.*?-->", "", template, flags=re.DOTALL)
        for match in text_node.finditer(template):
            text = match.group(1).strip()
            if text and text not in allowed and "{{" not in text:
                offenders.append(f"{path.name}: {text!r}")
    assert not offenders, "texto sem tradução no template:\n" + "\n".join(offenders)

    for path in sorted((UI / "stores").glob("*.js")):
        src = path.read_text(encoding="utf-8")
        for match in re.finditer(r"(?:addLog|pushToast)\(\s*[\"']([^\"']+)", src):
            text = match.group(1)
            if re.search(r"[A-Za-zÀ-ÿ]{3,}", text):
                offenders.append(f"{path.name}: {text!r}")
    assert not offenders, "mensagem sem tradução na store:\n" + "\n".join(offenders)


def test_delete_persona_runs_apply() -> None:
    """Achado 4: deletar persona no UI precisa disparar o apply como o toggle."""
    dashboard = (
        Path(__file__).resolve().parents[1] / "ui" / "stores" / "dashboard.js"
    ).read_text(encoding="utf-8")
    start = dashboard.index("async function deletePersona")
    end = dashboard.index("function enterEditMode", start)
    snippet = dashboard[start:end]
    assert "runApply" in snippet, (
        "audit #4: deletePersona does not call runApply after deleting"
    )


def test_addons_config_panel_is_read_only_local_and_sync() -> None:
    """Painel de config explicita storage.local e storage.sync, chave→valor
    (pre/JSON), ignoradas e origem — sem edição inline."""
    view = ADDONS_VIEW.read_text(encoding="utf-8")
    store = DASHBOARD_STORE.read_text(encoding="utf-8")
    pt = _locale("pt-br.json")
    en = _locale("en-us.json")

    for key in (
        "addons.configContents",
        "addons.areaLocal",
        "addons.areaSync",
        "addons.configEmptyArea",
        "addons.configSkipped",
    ):
        assert key in view, f"painel sem chave i18n: {key}"
        assert key in pt and key in en
    assert 'configAreas' in view and 'configSkipped' in view
    assert '<details v-if="configSource" class="addon-config-panel' in view
    assert 'entry.pretty' in view and '<pre' in view
    assert "sync_keys" in view and "sync_keys" in store
    assert "contenteditable" not in view and "<textarea" not in view.split("addon-config-panel")[1]


# ------------------------- Configuração: Geral · Perfis · Trocar senhas ----

CONFIG_SIDEBAR = UI / "components" / "ConfigSidebar.js"
CONFIG_GENERAL = UI / "components" / "ConfigGeneralView.js"
CONFIG_PROFILES = UI / "components" / "ConfigProfilesView.js"


def test_config_section_sidebar_and_pages() -> None:
    """Configuração substitui Segurança: Geral, Perfis, Importar/Exportar e Trocar senhas."""
    dash = DASHBOARD_JS.read_text(encoding="utf-8")
    sidebar = CONFIG_SIDEBAR.read_text(encoding="utf-8")
    store = DASHBOARD_STORE.read_text(encoding="utf-8")

    assert "<EntitySidebar>" in sidebar
    for key in ("config.general", "config.profiles", "config.data", "config.passwords"):
        assert key in sidebar, f"entrada ausente na sidebar de Configuração: {key}"
    for fn in ("selectConfigPage('geral')", "selectConfigPage('perfis')",
               "selectConfigPage('dados')", "selectConfigPage('senhas')"):
        assert fn in sidebar
    assert 'const configPage = ref("geral")' in store
    assert "function selectConfigPage(page)" in store
    assert "<ConfigSidebar" in dash
    assert "store.mainTab === 'config' && store.configPage === 'geral'" in dash
    assert "store.mainTab === 'config' && store.configPage === 'perfis'" in dash
    assert "store.mainTab === 'config' && store.configPage === 'dados'" in dash
    assert "store.mainTab === 'config' && store.configPage === 'senhas'" in dash
    assert "<ConfigDataView" in dash
    assert 'aria-label="t(\'nav.config\')"' in dash

    # 4 abas compactas: rolagem horizontal sem esmagar o layout em 320–700px
    html = (UI / "index.html").read_text(encoding="utf-8")
    assert ".persona-subnav { background: var(--bg); max-width: 100%; overflow-x: auto;" in html
    assert "width: max-content; max-width: none;" in html
    assert ".persona-subnav .pwm-segmented button { flex-shrink: 0; }" in html


def test_config_general_view_explains_silent_mode_and_lists_policies() -> None:
    general = CONFIG_GENERAL.read_text(encoding="utf-8")
    pt = _locale("pt-br.json")

    assert "<LockOnLogoutToggle />" in general
    assert "toggleMode('dialog')" in general and "toggleMode('silent')" in general
    assert "addons.silentWarning" in general, "explicação longa do silencioso ausente"
    assert len(pt["addons.silentWarning"]) > 200
    assert "store.addonManagedPolicies" in general
    assert "addons.consent.understand" in general
    assert "setSilentConsent(true)" in general
    assert not NATIVE_DIALOG.search(general)


def test_config_profiles_view_lists_extracts_and_history() -> None:
    profiles = CONFIG_PROFILES.read_text(encoding="utf-8")
    store = DASHBOARD_STORE.read_text(encoding="utf-8")

    assert "store.loadRuntimeProfiles()" in profiles
    assert "extractRuntimeProfile(" in store and "extractSite(" in profiles
    assert "dismissSyncEvent(" in store and "dismissEvent(" in profiles
    assert "reinstallSyncEvent(" in store and "reinstallEvent(" in profiles
    assert "profiles.defaultBadge" in profiles
    assert "profiles.sharedBadge" in profiles, "aviso/badge de perfil compartilhado ausente"
    assert "profiles.historyTitle" in profiles
    assert "dialog.prompt(" in profiles and "dialog.confirm(" in profiles
    assert not NATIVE_DIALOG.search(profiles)

    assert "Api.get(\"/runtime/profiles\")" in store
    assert "Api.get(\"/sites/events\")" in store
    assert "/runtime/profiles/${encodeURIComponent(appId)}/extract" in store
    assert "/sites/events/${encodeURIComponent(eventId)}/dismiss" in store
    assert "/sites/events/${encodeURIComponent(eventId)}/reinstall" in store


def test_addon_install_allowed_while_pwa_open_ui() -> None:
    """Diálogo/policy aceitam PWA aberto; escrita direta continua exigindo fechado."""
    addons = _addons_view_src()
    assert ':disabled="running || p.archived"\n                          @click="installDialogRow(p)"' in addons
    assert ':disabled="running || p.in_use || p.archived || !p.has_store"' in addons
    assert 'toggleMode' not in addons


# ------------------- Configuração: Geral · Perfis · Trocar senhas ----------


def test_config_section_sidebar_and_views_wired() -> None:
    dash = DASHBOARD_JS.read_text(encoding="utf-8")
    store = DASHBOARD_STORE.read_text(encoding="utf-8")
    html = (UI / "index.html").read_text(encoding="utf-8")
    side = (UI / "components" / "ConfigSidebar.js").read_text(encoding="utf-8")
    general = (UI / "components" / "ConfigGeneralView.js").read_text(encoding="utf-8")
    profiles = (UI / "components" / "ConfigProfilesView.js").read_text(encoding="utf-8")

    assert "selectTab('config')" in dash
    assert "store.mainTab === 'seguranca'" not in dash
    assert "<ConfigSidebar" in dash and "<ConfigGeneralView" in dash
    assert "<ConfigProfilesView" in dash
    assert "store.mainTab === 'config' && store.configPage === 'geral'" in dash
    assert "store.mainTab === 'config' && store.configPage === 'perfis'" in dash
    assert "store.mainTab === 'config' && store.configPage === 'senhas'" in dash
    assert "store.selectConfigPage('senhas')" in dash
    data = CONFIG_DATA.read_text(encoding="utf-8")
    for comp in ("ConfigSidebar", "ConfigGeneralView", "ConfigProfilesView",
                 "ConfigDataView"):
        assert f"./components/{comp}.js" in html
    assert "<ConfigDataView" in dash
    assert "store.mainTab === 'config' && store.configPage === 'dados'" in dash
    assert "store.exportPersonas(" in data and "store.importPersonas(" in data
    assert "store.exportScripts()" in data and "store.importScripts(" in data

    assert "<EntitySidebar>" in side
    for entry in ("'geral'", "'perfis'", "'dados'", "'senhas'"):
        assert f"store.selectConfigPage({entry})" in side
    for key in ("config.general", "config.profiles", "config.data", "config.passwords"):
        assert key in side

    # Geral: cifra ao sair + modo de add-ons + explicação longa + policies
    assert "<LockOnLogoutToggle />" in general
    assert "addons.silentWarning" in general
    assert "addons.mode.dialogTitle" in general and "addons.mode.silentTitle" in general
    assert "store.addonManagedPolicies" in general
    assert "consentSilent" in general and 'setAddonInstallMode("silent")' in general

    # Perfis: listagem, extração (sem cópia; aviso de compartilhado) e histórico
    assert "loadRuntimeProfiles" in profiles and "loadRuntimeProfiles" in store
    assert "extractRuntimeProfile" in profiles
    assert "dismissSyncEvent" in profiles and "reinstallSyncEvent" in profiles
    assert "profiles.confirmShared" in profiles
    assert "profiles.defaultBadge" in profiles and "profiles.sharedBadge" in profiles
    assert "dialog.prompt(" in profiles and "dialog.confirm(" in profiles
    assert not NATIVE_DIALOG.search(profiles)

    # Store fala com os endpoints novos
    for call in ('"/runtime/profiles"', '"/sites/events"', "/extract", "/dismiss", "/reinstall"):
        assert call in store, f"store sem chamada {call}"


def test_compact_nav_and_subnav_icons_follow_active_state() -> None:
    """Taskbar e subabas: ícone outline por padrão, sólido só na aba ativa."""
    dash = DASHBOARD_JS.read_text(encoding="utf-8")
    persona_side = (UI / "components" / "PersonaSidebar.js").read_text(encoding="utf-8")
    config_side = (UI / "components" / "ConfigSidebar.js").read_text(encoding="utf-8")
    css = (UI / "vendor" / "bootstrap-icons" / "bootstrap-icons.min.css").read_text(
        encoding="utf-8"
    )

    # taskbar compacta: 4 seções com par outline → sólido
    for fill, outline in (
        ("bi-people-fill", "bi-people"),
        ("bi-terminal-fill", "bi-terminal"),
        ("bi-puzzle-fill", "bi-puzzle"),
        ("bi-gear-fill", "bi-gear"),
    ):
        assert f"'{fill}' : '{outline}'" in dash, f"ícone da taskbar sem par: {fill}"

    # subabas inline de Personas e Configuração
    for fill, outline in (
        ("bi-grid-fill", "bi-grid"),
        ("bi-clipboard-data-fill", "bi-clipboard-data"),
        ("bi-person-badge-fill", "bi-person-badge"),
        ("bi-box-seam-fill", "bi-box-seam"),
        ("bi-key-fill", "bi-key"),
    ):
        assert f"'{fill}' : '{outline}'" in dash, f"ícone de subaba sem par: {fill}"

    # sidebars desktop usam o mesmo estado ativo
    for src, pairs in (
        (persona_side, (("bi-grid-fill", "bi-grid"),
                        ("bi-clipboard-data-fill", "bi-clipboard-data"))),
        (config_side, (("bi-gear-fill", "bi-gear"),
                       ("bi-person-badge-fill", "bi-person-badge"),
                       ("bi-box-seam-fill", "bi-box-seam"),
                       ("bi-key-fill", "bi-key"))),
    ):
        for fill, outline in pairs:
            assert f"'{fill}' : '{outline}'" in src, f"sidebar sem par de ícones: {fill}"
    assert "bi-speedometer2" not in dash and "bi-speedometer2" not in persona_side
    assert "bi-sliders" not in dash and "bi-sliders" not in config_side

    # classes existem no CSS vendorizado (nenhum ícone vazio)
    available = set(re.findall(r'\.bi-([a-z0-9-]+)::before', css))
    for name in (
        "people", "people-fill", "terminal", "terminal-fill",
        "puzzle", "puzzle-fill", "gear", "gear-fill",
        "grid", "grid-fill", "clipboard-data", "clipboard-data-fill",
        "person-badge", "person-badge-fill", "box-seam", "box-seam-fill",
        "key", "key-fill",
    ):
        assert name in available, f"ícone ausente no CSS vendorizado: bi-{name}"



def test_addon_install_actions_allow_open_pwa_but_direct_writes_require_closed() -> None:
    view = _addons_view_src()

    dialog_btn = view.split('@click="installDialogRow(p)"')[0][-300:]
    silent_btn = view.split('@click="installSilentRow(p)"')[0][-300:]
    assert "p.in_use" not in dialog_btn
    assert "p.in_use" not in silent_btn
    for handler in ("captureRow(p)", "injectRow(p)"):
        block = view.split(f'@click="{handler}"')[0][-300:]
        assert "p.in_use" in block, f"escrita direta {handler} deve exigir PWA fechado"


def test_recovery_report_and_backups_page_wired() -> None:
    """Tela de recuperação com relatório/pré-visualização e página de backups."""
    rec = RECOVERY_VIEW.read_text(encoding="utf-8")
    backups_view = (UI / "components" / "ConfigBackupsView.js").read_text(
        encoding="utf-8"
    )
    store = DASHBOARD_STORE.read_text(encoding="utf-8")
    dash = DASHBOARD_JS.read_text(encoding="utf-8")
    side = CONFIG_SIDEBAR.read_text(encoding="utf-8")
    html = (UI / "index.html").read_text(encoding="utf-8")
    for token in (
        "report_pending", "auto_resolved", "backup_issues",
        "recovery.goDashboard", "recovery.goBackups",
        "recovery.actionTaken", "recovery.impact", "recovery.backupPath",
        "/recovery/report/ack", "quarantine_status",
    ):
        assert token in rec, f"RecoveryView sem {token}"
    assert "ConfigBackupsView" in dash
    assert "configPage === 'backups'" in dash
    assert "selectConfigPage('backups')" in side
    for token in (
        "loadBackups", "restoreBackup", "deleteBackup", "deleteOldBackups",
        '"/backups"', "/restore", "/delete-old",
    ):
        assert token in store, f"store sem {token}"
    for token in (
        "backups.restoreConfirm", "backups.deleteConfirm",
        "backups.deleteOldConfirm", "backups.legacyTitle",
        "dialog.confirm(", "store.loadBackups()",
    ):
        assert token in backups_view, f"ConfigBackupsView sem {token}"
    assert "./components/ConfigBackupsView.js" in html
    assert "manifest?.report_pending" in AUTH_JS.read_text(encoding="utf-8")
    assert "dialog.prompt(" in rec and not NATIVE_DIALOG.search(rec)
