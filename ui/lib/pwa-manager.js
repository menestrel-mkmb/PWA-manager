// Cliente HTTP/SSE transportável — sem suposição de SPA (plano web-first-run
// Fase F, D-i). Todo IO passa por `transport` ({ resolve, fetch }): web usa
// transport-browser, Node usa transport-node (cookie jar). Nada de window,
// cookies, baseUrl fixa ou DOM aqui dentro — o núcleo é puro ESM.

/**
 * @param {object} opts
 * @param {{resolve(path: string): string,
 *          fetch(url: string, init?: object): Promise<Response>}} opts.transport
 * @param {(path: string) => boolean} [opts.isLoginPath]
 *        define quando um 401 NÃO é expiração de sessão
 *        (padrão: /auth/login e /auth/unlock — senha errada é 401)
 */
export function createPwmClient({ transport, isLoginPath } = {}) {
    if (!transport || typeof transport.resolve !== "function"
        || typeof transport.fetch !== "function") {
        throw new Error("transport inválido: esperado { resolve, fetch }");
    }
    const isLogin = isLoginPath
        || ((path) => path.startsWith("/auth/login") || path.startsWith("/auth/unlock"));

    // Barramento de log para o ActionLog (eventos observáveis do sistema)
    const logListeners = new Set();
    function emitLog(entry) {
        logListeners.forEach(fn => fn(entry));
    }
    function onLog(cb) {
        logListeners.add(cb);
        return () => logListeners.delete(cb);
    }

    // Barramento de sessão expirada (docs/firefoxpwa-guard-and-fresh-start.md
    // §4). 401 = cookie morto (JWT vencido / removido): o modal de expiração
    // ouve isto e leva o usuário de volta pro login. Emitido AQUI, antes do
    // throw, para funcionar mesmo quando o chamador engole o erro.
    const sessionListeners = new Set();
    function emitSessionExpired() {
        sessionListeners.forEach(fn => fn());
    }
    function onSessionExpired(cb) {
        sessionListeners.add(cb);
        return () => sessionListeners.delete(cb);
    }
    // Senha errada em /auth/login e em /auth/unlock também é 401, mas NÃO é
    // expiração. 403 = chave ausente (servidor reiniciou / TTL da chave) e
    // também significa "refaça o login" (ES-D6).
    function maybeSessionExpired(path, status) {
        if ((status === 401 || status === 403) && !isLogin(path)) emitSessionExpired();
    }

    async function request(path, options = {}) {
        const method = options.method || "GET";
        let status = 0;
        try {
            const resp = await transport.fetch(transport.resolve(path), {
                headers: { "Content-Type": "application/json" },
                ...options,
            });
            status = resp.status;

            if (!resp.ok) {
                const error = await resp.json().catch(() => ({ detail: resp.statusText }));
                maybeSessionExpired(path, status);
                // detail pode ser objeto ({message, replacable}) — o Error
                // textual fica com a mensagem legível.
                const detail = error.detail;
                const message = (detail && typeof detail === "object")
                    ? detail.message
                    : detail;
                const err = new Error(message || `HTTP ${resp.status}`);
                err.status = status;       // 401 vs 500 distinguível no catch
                err.detail = detail;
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
    }

    /**
     * SSE sobre fetch: necessário porque several rotas são POST e
     * EventSource só faz GET. Faz parse dos blocos event:/data:
     * incluindo heartbeats ("comentários") ignorados.
     *
     * @returns {Promise<void>} resolve quando o stream termina
     */
    async function streamSSE(path, body, handlers, options = {}) {
        const resp = await transport.fetch(transport.resolve(path), {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                ...(options.headers || {}),
            },
            body: JSON.stringify(body ?? {}),
        });

        if (!resp.ok || !resp.body) {
            maybeSessionExpired(path, resp.status);
            let detail = null;
            try { detail = (await resp.json()).detail; } catch { /* corpo vazio */ }
            const message = (detail && typeof detail === "object")
                ? detail.message
                : detail;
            const err = new Error(message || `HTTP ${resp.status}`);
            err.status = resp.status;
            err.detail = detail;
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
    }

    return {
        request,
        get: path => request(path),
        post: (path, body) =>
            request(path, { method: "POST", body: JSON.stringify(body ?? {}) }),
        streamSSE,
        onLog,
        onSessionExpired,
    };
}
