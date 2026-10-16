// API client — casca fina sobre o núcleo transportável (pwa-manager.js).
// Componentes continuam importando { Api, onLog, onSessionExpired } daqui.

import { createPwmClient } from "./pwa-manager.js";
import { browserTransport } from "./transport-browser.js";

// Sempre same-origin: o adapter serve API e UI no MESMO host:porta, então
// qualquer porta de produção (PWM_PORT) funciona sem cair em outra instância.
// Exceção única: Vite dev server (:5173), que é uma origem separada.
const BASE_URL =
    window.location.port === "5173"
        ? "http://127.0.0.1:8765/api"
        : "/api";

const client = createPwmClient({
    transport: browserTransport({ baseUrl: BASE_URL }),
});

// Re-exports dos barramentos (contrato dos componentes + test_ui_static):
// a implementação vive no núcleo; aqui só se expõe o cliente default.
export function onLog(cb) {
    return client.onLog(cb);
}
export function onSessionExpired(cb) {
    return client.onSessionExpired(cb);
}

export const Api = {
    request: (path, options) => client.request(path, options),
    get: path => client.get(path),
    post: (path, body) => client.post(path, body),
    streamSSE: (path, body, handlers) => client.streamSSE(path, body, handlers),
};
