// Máquina de estados: bootstrap -> setup | login -> unlock -> (recovery) ->
// dashboard -> locking  (web-first-run: estado inicial é o bootstrap)
import { defineStore } from "pinia";
import { computed, ref } from "vue";
import { Api, onLog, onSessionExpired } from "../lib/api.js";
import { CryptoUtil } from "../lib/crypto.js";

export const useAuthStore = defineStore("auth", () => {
    const state = ref("bootstrap"); // bootstrap | setup | login | unlock | recovery | locking | dashboard
    const errorMessage = ref("");
    // Modal "Sua sessão expirou" (docs/firefoxpwa-guard-and-fresh-start.md §4)
    const sessionExpired = ref(false);
    // Resposta do /setup/bootstrap (matriz S1–S9) — fonte da SetupView
    const setupState = ref(null);
    // Detalhe estruturado do último erro de unlock (ex.: {replacable: true})
    const unlockDetail = ref(null);

    // 'locking' mantém o Dashboard montado: o SecureLockBtn conduz o fluxo
    const currentView = computed(() => {
        switch (state.value) {
            case "bootstrap": return null; // splash curto, sem flash do login
            case "setup": return "SetupView";
            case "login": return "LoginView";
            case "unlock": return "UnlockView";
            case "recovery": return "RecoveryView";
            default: return "Dashboard";
        }
    });

    // Bootstrap do onboarding (web-first-run D-e/D-c): S1/S3/S4 emitem
    // sessão e levam à SetupView; S8 (config válida) → 401 → login normal —
    // o gerenciador é stateless em config válida.
    async function bootstrap() {
        state.value = "bootstrap";
        errorMessage.value = "";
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
        try {
            await Api.post("/auth/login", { password });
        } catch (e) {
            errorMessage.value = e.message;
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
            errorMessage.value = (e.status === 401)
                ? "Senha de administrador correta — a senha mestre é "
                  + "diferente; informe-a."
                : e.message;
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
        if (manifest?.requires_auth) {
            state.value = "recovery";
        } else {
            state.value = "dashboard";
        }
    }

    async function unlock(masterPassword, opts = {}) {
        // masterPassword vive APENAS neste escopo funcional (armadilha nº 2)
        errorMessage.value = "";
        unlockDetail.value = null;
        try {
            await postDerivedKey(masterPassword, true, opts.replaceSentinel === true);
            await finishUnlock();
        } catch (e) {
            errorMessage.value = e.message;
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
    }

    // "Voltar" da tela de unlock: não deixa a mensagem da tentativa anterior
    // (ex.: 409 de primeira execução) pairando sobre a tela de login.
    function backToLogin() {
        state.value = "login";
        errorMessage.value = "";
        unlockDetail.value = null;
    }

    // 401 em qualquer chamada (exceto /auth/login) = cookie morto.
    // Abre o modal; o estado só vira "login" quando o usuário clica em OK.
    function handleSessionExpired() {
        if (state.value === "login") return;   // já está no login
        if (state.value === "bootstrap" || state.value === "setup") return;
        if (sessionExpired.value) return;      // idempotente (N pedidos em paralelo)
        errorMessage.value = "";
        sessionExpired.value = true;
    }

    function ackSessionExpired() {
        sessionExpired.value = false;
        errorMessage.value = "";
        state.value = "login";                 // volta para a tela de senha
    }

    onSessionExpired(handleSessionExpired);

    return {
        state, errorMessage, currentView, sessionExpired, setupState,
        unlockDetail, bootstrap, login, unlock, enterLockingMode,
        onLockComplete, backToLogin, ackSessionExpired,
        postDerivedKey, finishUnlock,
    };
});
