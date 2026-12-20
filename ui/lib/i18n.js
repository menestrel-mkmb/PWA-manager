// i18n da UI: JSONs declarativos em ui/locales, chaves flat e fallback en-US.
// Sem build step: os catálogos são carregados com fetch antes do mount.
import { ref } from "vue";

const STORAGE_KEY = "pwm.locale";
const FALLBACK = "en-US";
const SYSTEM = "system";
const LOCALES = ["pt-BR", "en-US"];
const FILES = {
    "pt-BR": "../locales/pt-br.json",
    "en-US": "../locales/en-us.json",
};

export const locale = ref(FALLBACK);
export const localePreference = ref(SYSTEM);
const catalogs = {};
const missing = new Set();

function normalize(value) {
    const lower = String(value || "").toLowerCase();
    if (lower === "pt" || lower === "pt-br") return "pt-BR";
    if (lower === "en" || lower === "en-us") return "en-US";
    return null;
}

function browserLocale() {
    const nav = typeof navigator === "undefined" ? null : navigator;
    const list = Array.isArray(nav?.languages) && nav.languages.length
        ? nav.languages
        : [nav?.language || ""];
    for (const value of list) {
        const lower = String(value || "").toLowerCase();
        if (lower.startsWith("pt")) return "pt-BR";
        if (lower.startsWith("en")) return "en-US";
    }
    return FALLBACK;
}

function storedPreference() {
    try {
        const saved = localStorage.getItem(STORAGE_KEY);
        if (saved === SYSTEM) return SYSTEM;
        return normalize(saved) || SYSTEM;
    } catch {
        return SYSTEM;
    }
}

function resolveLocale(preference = localePreference.value) {
    return preference === SYSTEM ? browserLocale() : preference;
}

export function detectLocale() {
    return resolveLocale(storedPreference());
}

function applyDocumentLang() {
    if (typeof document !== "undefined") {
        document.documentElement.lang = locale.value;
    }
}

function applyLocale() {
    const wanted = resolveLocale();
    locale.value = catalogs[wanted] ? wanted : FALLBACK;
    applyDocumentLang();
}

function interpolate(message, params) {
    return String(message).replace(/\{(\w+)\}/g, (match, name) => (
        params[name] === undefined ? match : String(params[name])
    ));
}

async function loadCatalog(loc) {
    const response = await fetch(new URL(FILES[loc], import.meta.url));
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return response.json();
}

let watchingBrowserLocale = false;

/**
 * Carrega os dois catálogos e resolve o idioma inicial. Deve ser aguardado
 * pelo app.js antes do mount para não exibir chaves cruas na primeira pintura.
 */
export async function initI18n() {
    const results = await Promise.allSettled(
        LOCALES.map(async loc => [loc, await loadCatalog(loc)]),
    );
    for (const result of results) {
        if (result.status === "fulfilled") {
            const [loc, messages] = result.value;
            catalogs[loc] = messages;
        } else {
            console.error("[i18n] failed to load catalog:", result.reason);
        }
    }
    localePreference.value = storedPreference();
    applyLocale();
    if (!watchingBrowserLocale && typeof window !== "undefined") {
        watchingBrowserLocale = true;
        window.addEventListener?.("languagechange", () => {
            if (localePreference.value === SYSTEM) applyLocale();
        });
    }
}

export function t(key, params = {}) {
    const active = catalogs[locale.value] || {};
    const fallback = catalogs[FALLBACK] || {};
    const message = active[key] ?? fallback[key];
    if (message === undefined) {
        if (!missing.has(key)) {
            missing.add(key);
            console.warn(`[i18n] missing key: ${key}`);
        }
        return key;
    }
    return interpolate(message, params);
}

export function setLocale(next) {
    const raw = String(next || "");
    const value = raw.toLowerCase() === SYSTEM ? SYSTEM : normalize(raw);
    if (!value || (value !== SYSTEM && !LOCALES.includes(value))) return false;
    localePreference.value = value;
    try {
        localStorage.setItem(STORAGE_KEY, value);
    } catch {
        // Preferência não persiste (modo privado); a UI continua funcionando.
    }
    applyLocale();
    return true;
}

export function installI18n(app) {
    app.config.globalProperties.$t = t;
    app.config.globalProperties.$locale = locale;
}
