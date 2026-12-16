// API client — casca fina sobre o núcleo transportável (pwa-manager.js).
// Componentes continuam importando { Api, onLog, onSessionExpired } daqui.

import { createPwmClient } from "./pwa-manager.js";
import { browserTransport } from "./transport-browser.js";
import { locale } from "./i18n.js";

// Sempre same-origin: o adapter serve API e UI no MESMO host:porta, então
// qualquer porta de produção (PWM_PORT) funciona sem cair em outra instância.
// Exceção única: Vite dev server (:5173), que é uma origem separada.
const BASE_URL =
    window.location.port === "5173"
        ? "http://127.0.0.1:8765/api"
        : "/api";

// 401 de prova de senha NÃO é sessão expirada (plano cycle-v3 §2.5): o
// wizard usa o 401 de verify-admin para detectar senhas divergentes e o
// backend devolve 401 por contrato nas rotas de prova. Match EXATO — os
// demais caminhos de /vault/password-switch continuam expirando.
const PASSWORD_PROOF_PATHS = new Set([
    "/vault/password-switch/verify-master",
    "/vault/password-switch/verify-admin",
    "/vault/admin-password",
    "/vault/password-switch", // SSE: old_password_incorrect
]);

const isProofPath = path =>
    path.startsWith("/auth/login")
    || path.startsWith("/auth/unlock")
    || PASSWORD_PROOF_PATHS.has(path);

const client = createPwmClient({
    transport: browserTransport({ baseUrl: BASE_URL }),
    isLoginPath: isProofPath,
});

// Re-exports dos barramentos (contrato dos componentes + test_ui_static):
// a implementação vive no núcleo; aqui só se expõe o cliente default.
export function onLog(cb) {
    return client.onLog(cb);
}
export function onSessionExpired(cb) {
    return client.onSessionExpired(cb);
}

function languageHeaders(headers) {
    // Quem passa `headers: {}` está sinalizando multipart/sem Content-Type;
    // nesse caso só o idioma é acrescentado.
    return {
        "Accept-Language": locale.value,
        ...(headers ?? { "Content-Type": "application/json" }),
    };
}

const request = (path, options = {}) => client.request(path, {
    ...options,
    headers: languageHeaders(options.headers),
});

export const Api = {
    request,
    get: path => request(path),
    post: (path, body) => request(path, {
        method: "POST",
        body: JSON.stringify(body ?? {}),
    }),
    streamSSE: (path, body, handlers) => client.streamSSE(
        path, body, handlers, { headers: languageHeaders({}) },
    ),
};
