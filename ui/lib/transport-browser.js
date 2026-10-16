// Transport browser do cliente transportável (ui/lib/pwa-manager.js).
// Mesma origem em produção ("/api"); a única exceção é o Vite dev server
// (branch 5173 no casca ui/lib/api.js — guardado pelo test_ui_static).

/**
 * @param {object} [opts]
 * @param {string} [opts.baseUrl] prefixo da API (padrão "/api", same-origin)
 * @param {typeof fetch} [opts.fetch] injetável para testes
 */
export function browserTransport({ baseUrl, fetch: fetchImpl } = {}) {
    const base = baseUrl ?? "/api";
    const doFetch = fetchImpl
        || ((url, init) => globalThis.fetch(url, init));
    return {
        resolve: path => `${base}${path}`,
        // credentials: "include" — cookies httponly são o caminho do sessão
        // (armadilha nº 6 do doc de produção); sem ele o cookie não viaja.
        fetch: (url, init = {}) => doFetch(url, { credentials: "include", ...init }),
    };
}
