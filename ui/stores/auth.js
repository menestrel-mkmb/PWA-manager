// Máquina de estados: bootstrap -> setup | login -> unlock -> (recovery) ->
// dashboard -> locking  (web-first-run: estado inicial é o bootstrap)
import { defineStore } from "pinia";
import { computed, ref } from "vue";
import { Api, onLog, onSessionExpired } from "../lib/api.js";
import { CryptoUtil } from "../lib/crypto.js";
import { t } from "../lib/i18n.js";
import { useDashboardStore } from "./dashboard.js";

export const useAuthStore = defineStore("auth", () => {
    const state = ref("bootstrap"); // bootstrap | setup | login | unlock | recovery | locking | dashboard | expired
    const errorMessage = ref("");
    const errorTone = ref("danger"); // danger | warning (admin ok, mestra diferente)
    // Modal "Sua sessão expirou" (docs/firefoxpwa-guard-and-fresh-start.md §4)
    const sessionExpired = ref(false);
    // Prazo absoluto da sessão (ms local) e timer da expiração proativa
    const expiresAt = ref(0);
    let expiryTimer = null;
    // Resposta do /setup/bootstrap (matriz S1–S9) — fonte da SetupView
    const setupState = ref(null);
    // Detalhe estruturado do último erro de unlock (ex.: {replacable: true})
    const unlockDetail = ref(null);
    // v4: re-login pedido pelo gate de manutenção deve voltar à Segurança.
    const returnToSecurity = ref(false);

    // 'locking' mantém o Dashboard montado: o SecureLockBtn conduz o fluxo
    const currentView = computed(() => {
        switch (state.value) {
            case "bootstrap": return null; // splash curto, sem flash do login
            case "setup": return "SetupView";
            case "login": return "LoginView";
            case "unlock": return "UnlockView";
            case "recovery": return "RecoveryView";
            case "expired": return null; // nada protegido no DOM (ES-D2)
            default: return "Dashboard";
        }
    });

    // Bootstrap do onboarding (web-first-run D-e/D-c): S1/S3/S4 emitem
    // sessão e levam à SetupView; S8 (config válida) → 401 → login normal —
    // o gerenciador é stateless em config válida.
    async function bootstrap() {
        state.value = "bootstrap";
        errorMessage.value = "";
        errorTone.value = "danger";
        try {
            const body = await Api.post("/setup/bootstrap");
            setupState.value = body;
            state.value = "setup";
        } catch (e) {
            setupState.value = null;
            // 401 = S8 (stateless); qualquer outra falha cai no login —
            // os erros honestos (rede/500) aparecem lá.
            state.value = "login";
        }
    }

    async function login(password) {
        errorMessage.value = "";
        errorTone.value = "danger";
        try {
            await Api.post("/auth/login", { password });
        } catch (e) {
            errorMessage.value = e.message;
            errorTone.value = "danger";
            throw e;
        }
        // Senha única (docs/misc-one-pass-tp-rule-them-all.md): tenta o unlock
        // automático com a MESMA senha — só os 32 bytes derivados saem do
        // navegador para o unlock (a senha em texto só vai no /auth/login,
        // como sempre). Sem sentinel (409) ou master divergente (401) → cai na
        // tela de unlock dedicada com a mensagem do servidor.
        try {
            await postDerivedKey(password, false);
            await finishUnlock();
        } catch (e) {
            state.value = "unlock";
            // F1 (plano change-master-password-cycle-v2 §6): o login ACABOU de
            // provar o bcrypt do admin — um 401 aqui é a mestra divergente,
            // não "senha errada" genérica.
            if (e.status === 401) {
                errorMessage.value = t("login.masterDifferent");
                errorTone.value = "warning";
            } else {
                errorMessage.value = e.message;
                errorTone.value = "danger";
            }
        }
    }

    // Deriva a chave no browser (PBKDF2 com o salt do vault) e envia para
    // /auth/unlock. `confirmed=false` = fluxo automático pós-login (o backend
    // exige sentinel existente); `true` = confirmação explícita na tela de
    // unlock — a única capaz de criar o sentinel.
    async function postDerivedKey(masterPassword, confirmed, replaceSentinel = false) {
        // Fonte única de parâmetros: backend expõe iterações + salt da sessão
        const params = await Api.get("/config/crypto-params");
        const aesKey = await CryptoUtil.deriveKey(
            masterPassword,
            params.salt_b64,
            params.iterations,
        );
        await Api.post("/auth/unlock", {
            aes_key_b64: CryptoUtil.toBase64(aesKey),
            confirmed,
            ...(replaceSentinel ? { replace_sentinel: true } : {}),
        });
    }

    // Pós-unlock compartilhado: recovery pendente ou dashboard.
    async function finishUnlock() {
        const manifest = await Api.get("/recovery/manifest").catch(() => null);
        if (manifest?.requires_auth || manifest?.report_pending) {
            state.value = "recovery";
        } else {
            state.value = "dashboard";
            // v4: o modal de renovação pediu re-login; o usuário volta para
            // Configuração → Trocar senhas e recomeça com um backup fresco.
            if (returnToSecurity.value) {
                const dash = useDashboardStore();
                dash.mainTab = "config";
                dash.selectConfigPage("senhas");
                returnToSecurity.value = false;
            }
        }
        // F3: o relógio da sessão começa com a aba pronta para uso.
        checkSession();
    }

    async function unlock(masterPassword, opts = {}) {
        // masterPassword vive APENAS neste escopo funcional (armadilha nº 2)
        errorMessage.value = "";
        errorTone.value = "danger";
        unlockDetail.value = null;
        try {
            await postDerivedKey(masterPassword, true, opts.replaceSentinel === true);
            await finishUnlock();
        } catch (e) {
            errorMessage.value = e.message;
            errorTone.value = "danger";
            unlockDetail.value = (e.detail && typeof e.detail === "object")
                ? e.detail
                : null;
            throw e;
        }
    }

    function enterLockingMode() {
        state.value = "locking";
    }

    function onLockComplete() {
        state.value = "login";
        errorMessage.value = "";
        errorTone.value = "danger";
    }

    // "Voltar" da tela de unlock: não deixa a mensagem da tentativa anterior
    // (ex.: 409 de primeira execução) pairando sobre a tela de login.
    function backToLogin() {
        state.value = "login";
        errorMessage.value = "";
        errorTone.value = "danger";
        unlockDetail.value = null;
    }

    // ---------------------------------------------------------------- ES
    // Expiração proativa (docs/plans/expire-session.md): o browser agenda o
    // instante exato informado pelo servidor, sem polling nem push.

    function clearExpiryTimer() {
        if (expiryTimer) {
            clearTimeout(expiryTimer);
            expiryTimer = null;
        }
    }

    function scheduleExpiry(seconds) {
        clearExpiryTimer();
        const ms = Math.max(0, Number(seconds) || 0) * 1000;
        expiresAt.value = Date.now() + ms;
        expiryTimer = setTimeout(checkSession, ms);
    }

    // Confirma com o servidor no instante do vencimento: cobre sessão
    // renovada em outra aba e timer atrasado por aba em segundo plano.
    // Rede fora ou 401/403 → expira (fail-closed, ES-D7).
    async function checkSession() {
        clearExpiryTimer();
        let body;
        try {
            body = await Api.get("/auth/session");
        } catch {
            hardExpire();
            return;
        }
        if (sessionExpired.value) return; // 401/403 concorrente já expirou
        scheduleExpiry(body?.expires_in);
    }

    // v4: nova janela de 15 min sem trocar a chave. Chamado em silêncio no
    // POST da troca; o gate de 10 min no "Continuar" é só atenção.
    async function renewSession() {
        const body = await Api.post("/auth/renew", {
            min_remaining_seconds: 600,
        });
        scheduleExpiry(body?.expires_in);
        return body;
    }

    function remainingSeconds() {
        if (!expiresAt.value) return 0;
        return Math.max(0, Math.floor((expiresAt.value - Date.now()) / 1000));
    }

    // ES-D2: limpa as stores e desmonta o Dashboard — nada resta no DOM.
    function hardExpire() {
        if (sessionExpired.value) return;      // idempotente (N pedidos paralelos)
        // 'locking' termina no login por conta própria; interromper perderia
        // o progresso do secure lock (ES-D8).
        if (["login", "bootstrap", "setup", "expired", "locking"].includes(state.value)) {
            return;
        }
        clearExpiryTimer();
        expiresAt.value = 0;
        useDashboardStore().reset();
        errorMessage.value = "";
        errorTone.value = "danger";
        sessionExpired.value = true;
        state.value = "expired";
    }

    // 401/403 em qualquer chamada (exceto as de senha) = sessão morta.
    // Abre o modal; o estado só vira "login" quando o usuário clica em OK.
    function handleSessionExpired() {
        hardExpire();
    }

    function ackSessionExpired() {
        clearExpiryTimer();
        expiresAt.value = 0;
        sessionExpired.value = false;
        errorMessage.value = "";
        errorTone.value = "danger";
        state.value = "login";                 // volta para a tela de senha
    }

    // Timer de aba em segundo plano é estrangulado: ao voltar para a aba,
    // decide pelo prazo local e revalida com o servidor.
    function onReturnToTab() {
        if (state.value !== "dashboard" && state.value !== "recovery") return;
        if (expiresAt.value && Date.now() >= expiresAt.value) {
            hardExpire();
            return;
        }
        checkSession();
    }

    document.addEventListener("visibilitychange", () => {
        if (!document.hidden) onReturnToTab();
    });
    window.addEventListener("focus", onReturnToTab);
    window.addEventListener("pageshow", onReturnToTab);

    onSessionExpired(handleSessionExpired);

    return {
        state, errorMessage, errorTone, currentView, sessionExpired, setupState,
        unlockDetail, expiresAt, returnToSecurity, bootstrap, login, unlock,
        enterLockingMode, onLockComplete, backToLogin, ackSessionExpired,
        postDerivedKey, finishUnlock, checkSession, renewSession,
        remainingSeconds,
    };
});
