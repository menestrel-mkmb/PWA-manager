// Entry point: Vue app + Pinia + roteamento por estado (sem vue-router)
import { createApp } from "vue";
import { createPinia } from "pinia";

import { initI18n, installI18n } from "./lib/i18n.js";
import { initTheme } from "./lib/theme.js";
import { useAuthStore } from "./stores/auth.js";
import LoginView from "./components/LoginView.js";
import SetupView from "./components/SetupView.js";
import UnlockView from "./components/UnlockView.js";
import RecoveryView from "./components/RecoveryView.js";
import Dashboard from "./components/Dashboard.js";
import LocaleSwitch from "./components/LocaleSwitch.js";
import ThemeSwitch from "./components/ThemeSwitch.js";
import SessionExpiredModal from "./components/SessionExpiredModal.js";
import DialogModal from "./components/DialogModal.js";

const AppRoot = {
    components: {
        LoginView, SetupView, UnlockView, RecoveryView, Dashboard,
        LocaleSwitch, ThemeSwitch, SessionExpiredModal, DialogModal,
    },
    setup() {
        const auth = useAuthStore();
        // web-first-run: primeira via é o bootstrap (/setup/bootstrap) —
        // S8 (config válida) cai no login normal sem flash de UI.
        auth.bootstrap();
        return { auth };
    },
    template: `
      <main class="flow-container"
            :class="auth.currentView === 'Dashboard' ? 'pwm-shell-container' : 'container'">
        <div v-if="auth.currentView && auth.currentView !== 'Dashboard'"
             class="locale-auth">
          <ThemeSwitch />
          <LocaleSwitch />
        </div>
        <component :is="auth.currentView" />
        <SessionExpiredModal />
        <DialogModal />
      </main>
    `,
};

// O fetch dos catálogos vem antes do mount: a primeira pintura já sai no
// idioma resolvido, sem flash de chaves.
initTheme();
await initI18n();
const app = createApp(AppRoot).use(createPinia());
installI18n(app);
app.mount("#app");
