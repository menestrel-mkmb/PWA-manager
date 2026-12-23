// Seletor de idioma: Automático (navegador), PT e EN no mesmo toggle do tema.
import { localePreference, setLocale, t } from "../lib/i18n.js";

export default {
    name: "LocaleSwitch",
    props: {
        variant: { type: String, default: "compact" }, // compact | row
    },
    setup() {
        return { localePreference, setLocale, t };
    },
    template: `
      <div class="locale-switch" :class="'locale-switch--' + variant"
           role="group" :aria-label="t('locale.label')">
        <button type="button" class="locale-btn"
                :class="{ 'locale-btn--active': localePreference === 'system' }"
                :aria-pressed="localePreference === 'system' ? 'true' : 'false'"
                :title="t('locale.system')" :aria-label="t('locale.system')"
                @click="setLocale('system')">
          <i class="bi bi-globe" aria-hidden="true"></i>
          <span v-if="variant === 'row'" class="locale-label">{{ t("locale.system") }}</span>
        </button>
        <button type="button" class="locale-btn"
                :class="{ 'locale-btn--active': localePreference === 'pt-BR' }"
                :aria-pressed="localePreference === 'pt-BR' ? 'true' : 'false'"
                :title="t('locale.pt')" :aria-label="t('locale.pt')"
                @click="setLocale('pt-BR')">
          <svg class="locale-flag" viewBox="0 0 28 20" aria-hidden="true">
            <rect width="28" height="20" fill="#009C3B"/>
            <path d="M14 2.5 26 10 14 17.5 2 10Z" fill="#FFDF00"/>
            <circle cx="14" cy="10" r="4.2" fill="#002776"/>
            <path d="M9.9 8.6a4.2 4.2 0 0 1 7.6 2.9" fill="none"
                  stroke="#fff" stroke-width="0.8"/>
          </svg>
          <span class="locale-code">PT</span>
        </button>
        <button type="button" class="locale-btn"
                :class="{ 'locale-btn--active': localePreference === 'en-US' }"
                :aria-pressed="localePreference === 'en-US' ? 'true' : 'false'"
                :title="t('locale.en')" :aria-label="t('locale.en')"
                @click="setLocale('en-US')">
          <svg class="locale-flag" viewBox="0 0 28 20" aria-hidden="true">
            <rect width="28" height="20" fill="#fff"/>
            <g fill="#B22234">
              <rect width="28" height="1.54" y="0"/>
              <rect width="28" height="1.54" y="3.08"/>
              <rect width="28" height="1.54" y="6.16"/>
              <rect width="28" height="1.54" y="9.24"/>
              <rect width="28" height="1.54" y="12.32"/>
              <rect width="28" height="1.54" y="15.4"/>
              <rect width="28" height="1.54" y="18.48"/>
            </g>
            <rect width="11.2" height="10.77" fill="#3C3B6E"/>
            <g fill="#fff">
              <circle cx="2" cy="2" r="0.55"/><circle cx="5" cy="2" r="0.55"/>
              <circle cx="8" cy="2" r="0.55"/><circle cx="3.5" cy="4.2" r="0.55"/>
              <circle cx="6.5" cy="4.2" r="0.55"/><circle cx="9.5" cy="4.2" r="0.55"/>
              <circle cx="2" cy="6.4" r="0.55"/><circle cx="5" cy="6.4" r="0.55"/>
              <circle cx="8" cy="6.4" r="0.55"/><circle cx="3.5" cy="8.6" r="0.55"/>
              <circle cx="6.5" cy="8.6" r="0.55"/><circle cx="9.5" cy="8.6" r="0.55"/>
            </g>
          </svg>
          <span class="locale-code">EN</span>
        </button>
      </div>
    `,
};
