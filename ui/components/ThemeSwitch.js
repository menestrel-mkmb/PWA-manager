// Seletor de tema (Automático / Escuro / Claro): compacto no header/auth,
// com rótulos na linha de Ações do sheet compacto.
import { themePreference, setTheme } from "../lib/theme.js";
import { t } from "../lib/i18n.js";

const OPTIONS = [
    { value: "system", icon: "bi-display", labelKey: "theme.system" },
    { value: "dark", icon: "bi-moon-stars", labelKey: "theme.dark" },
    { value: "light", icon: "bi-sun", labelKey: "theme.light" },
];

export default {
    name: "ThemeSwitch",
    props: {
        variant: { type: String, default: "compact" }, // compact | row
    },
    setup() {
        return { themePreference, setTheme, options: OPTIONS, t };
    },
    template: `
      <div class="pwm-theme-switch" :class="'pwm-theme-switch--' + variant"
           role="group" :aria-label="t('common.theme')">
        <button v-for="opt in options" :key="opt.value" type="button"
                class="btn btn-sm pwm-theme-btn"
                :class="{ 'pwm-theme-btn--active': themePreference === opt.value }"
                :aria-pressed="themePreference === opt.value ? 'true' : 'false'"
                :aria-label="t(opt.labelKey)" :title="t(opt.labelKey)"
                @click="setTheme(opt.value)">
          <i class="bi" :class="opt.icon" aria-hidden="true"></i>
          <span v-if="variant === 'row'" class="pwm-theme-label">{{ t(opt.labelKey) }}</span>
        </button>
      </div>
    `,
};
