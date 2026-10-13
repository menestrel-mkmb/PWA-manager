// API client + SSE-over-fetch (EventSource não suporta POST!)

// Sempre same-origin: o adapter serve API e UI no MESMO host:porta, então
// qualquer porta de produção (PWM_PORT) funciona sem cair em outra instância.
// Exceção única: Vite dev server (:5173), que é uma origem separada.
const BASE_URL =
    window.location.port === "5173"
        ? "http://127.0.0.1:8765/api"
        : "/api";

// Barramento de log para o ActionLog (eventos observáveis do sistema)
const logListeners = new Set();
function emitLog(entry) {
    logListeners.forEach(fn => fn(entry));
}
export function onLog(cb) {
    logListeners.add(cb);
    return () => logListeners.delete(cb);
}

// Barramento de sessão expirada (docs/firefoxpwa-guard-and-fresh-start.md §4).
// 401 = cookie morto (JWT vencido / removido): o modal de expiração ouve isto
// e leva o usuário de volta pro login. Emitido AQUI, antes do throw, para
// funcionar mesmo quando o chamador engole o erro (`.catch(() => …)`).
const sessionListeners = new Set();
function emitSessionExpired() {
    sessionListeners.forEach(fn => fn());
}
export function onSessionExpired(cb) {
    sessionListeners.add(cb);
    return () => sessionListeners.delete(cb);
}
function maybeSessionExpired(path, status) {
    // Senha errada no /auth/login também é 401, mas NÃO é expiração.
    if (status === 401 && !path.startsWith("/auth/login")) emitSessionExpired();
}

export const Api = {
    async request(path, options = {}) {
        const method = options.method || "GET";
        let status = 0;
        try {
            const resp = await fetch(`${BASE_URL}${path}`, {
                credentials: "include", // cookies httponly (armadilha nº 6)
                headers: { "Content-Type": "application/json" },
                ...options,
            });
            status = resp.status;

            if (!resp.ok) {
                const error = await resp.json().catch(() => ({ detail: resp.statusText }));
                maybeSessionExpired(path, status);
                const err = new Error(error.detail || `HTTP ${resp.status}`);
                err.status = status;       // 401 vs 500 distinguível no catch
                err.detail = error.detail;
                throw err;
            }
            return resp.status === 204 ? null : resp.json();
        } finally {
            emitLog({
                time: new Date().toLocaleTimeString(),
                method,
                path,
                status,
                ok: status >= 200 && status < 400,
            });
        }
    },

    get: path => Api.request(path),
    post: (path, body) =>
        Api.request(path, { method: "POST", body: JSON.stringify(body ?? {}) }),

    /**
     * SSE sobre fetch: necessário porque /actions/lock é POST e
     * EventSource só faz GET. Faz parse dos blocos event:/data:
     * incluindo heartbeats ("comentários") ignorados.
     *
     * @returns {Promise<void>} resolve quando o stream termina
     */
    async streamSSE(path, body, handlers) {
        const resp = await fetch(`${BASE_URL}${path}`, {
            method: "POST",
            credentials: "include",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body ?? {}),
        });

        if (!resp.ok || !resp.body) {
            maybeSessionExpired(path, resp.status);
            const err = new Error(`HTTP ${resp.status}`);
            err.status = resp.status;
            throw err;
        }

        const reader = resp.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";

        while (true) {
            const { done, value } = await reader.read();
            if (done) break;
            buffer += decoder.decode(value, { stream: true });

            let sep;
            while ((sep = buffer.indexOf("\n\n")) !== -1) {
                const block = buffer.slice(0, sep);
                buffer = buffer.slice(sep + 2);

                let event = null;
                let dataStr = null;
                for (const line of block.split("\n")) {
                    if (line.startsWith("event:")) event = line.slice(6).trim();
                    else if (line.startsWith("data:")) dataStr = line.slice(5).trim();
                }

                if (event && dataStr && handlers[event]) {
                    try {
                        handlers[event](JSON.parse(dataStr));
                    } catch (err) {
                        console.error(`SSE parse error [${event}]:`, err);
                    }
                }
            }
        }
    },
};
