// Transport Node do cliente transportável (ui/lib/pwa-manager.js).
// Prova de portabilidade: mesmo núcleo do browser, só o transport muda
// (docs/loop-test.md — scripts/first-run-node.mjs). Node >= 18 (fetch global).

/** Cookie jar mínimo: um host, nome=valor; Max-Age=0 deleta. */
export class CookieJar {
    constructor() {
        this._cookies = new Map(); // name -> { value, expiresAt|null }
    }

    /** Absorve Set-Cookie de uma Response (Node Headers.getSetCookie). */
    absorb(resp) {
        const raw = typeof resp.headers.getSetCookie === "function"
            ? resp.headers.getSetCookie()
            : [];
        for (const line of raw) {
            const [pair, ...attrs] = line.split(";").map(s => s.trim());
            const eq = pair.indexOf("=");
            if (eq <= 0) continue;
            const name = pair.slice(0, eq);
            const value = pair.slice(eq + 1);
            let delete_ = false;
            let maxAge = null;
            for (const attr of attrs) {
                const [k, v] = attr.split("=").map(s => s.trim());
                if (k.toLowerCase() === "max-age") maxAge = Number(v);
            }
            if (value === "" || maxAge === 0) delete_ = true;
            if (delete_) this._cookies.delete(name);
            else {
                this._cookies.set(name, {
                    value,
                    expiresAt: maxAge && maxAge > 0
                        ? Date.now() + maxAge * 1000
                        : null,
                });
            }
        }
    }

    /** Header "Cookie" para a requisição (ou null se vazio). */
    header() {
        const now = Date.now();
        const parts = [];
        for (const [name, c] of [...this._cookies]) {
            if (c.expiresAt && c.expiresAt <= now) {
                this._cookies.delete(name);
                continue;
            }
            parts.push(`${name}=${c.value}`);
        }
        return parts.length ? parts.join("; ") : null;
    }
}

/**
 * @param {object} opts
 * @param {string} opts.baseUrl ex.: "http://127.0.0.1:8765/api"
 * @param {CookieJar} [opts.jar]
 * @param {typeof fetch} [opts.fetch]
 */
export function nodeTransport({ baseUrl, jar, fetch: fetchImpl } = {}) {
    if (!baseUrl) {
        throw new Error('nodeTransport requer baseUrl (ex.: "http://127.0.0.1:8765/api")');
    }
    const cookies = jar || new CookieJar();
    const doFetch = fetchImpl || globalThis.fetch;
    return {
        resolve: path => `${baseUrl}${path}`,
        fetch: async (url, init = {}) => {
            const headers = new Headers(init.headers || {});
            const cookie = cookies.header();
            if (cookie) headers.set("Cookie", cookie);
            const resp = await doFetch(url, { ...init, headers });
            cookies.absorb(resp);
            return resp;
        },
        jar: cookies,
    };
}
