// Tema da UI: preferência system|dark|light persistida localmente.
// O atributo data-bs-theme é aplicado antes da primeira pintura por um script
// inline em index.html; aqui mantemos o estado reativo e o listener do SO.
import { computed, ref } from "vue";

export const THEME_STORAGE_KEY = "pwm.theme";
const THEME_VALUES = new Set(["system", "dark", "light"]);
const media = window.matchMedia?.("(prefers-color-scheme: dark)");

function readPreference() {
    try {
        const saved = localStorage.getItem(THEME_STORAGE_KEY);
        if (THEME_VALUES.has(saved)) return saved;
    } catch {
        // localStorage indisponível: cai no padrão do sistema
    }
    return "system";
}

function writePreference(value) {
    try {
        localStorage.setItem(THEME_STORAGE_KEY, value);
    } catch {
        // preferência vale só para esta sessão
    }
}

export const themePreference = ref(readPreference());
const systemDark = ref(Boolean(media?.matches));

export const resolvedTheme = computed(() => {
    if (themePreference.value === "system") return systemDark.value ? "dark" : "light";
    return themePreference.value;
});

function applyTheme() {
    document.documentElement.dataset.bsTheme = resolvedTheme.value;
}

export function setTheme(value) {
    if (!THEME_VALUES.has(value)) return;
    themePreference.value = value;
    writePreference(value);
    applyTheme();
}

let initialized = false;

export function initTheme() {
    applyTheme();
    if (initialized) return;
    initialized = true;

    const onSystemChange = (event) => {
        systemDark.value = event.matches;
        if (themePreference.value === "system") applyTheme();
    };
    if (media?.addEventListener) {
        media.addEventListener("change", onSystemChange);
    } else if (media?.addListener) {
        media.addListener(onSystemChange);
    }
}
