// Entry point: Vue app + Pinia + roteamento por estado (sem vue-router)
import { createApp } from "vue";
import { createPinia } from "pinia";

import { useAuthStore } from "./stores/auth.js";
import LoginView from "./components/LoginView.js";
import SetupView from "./components/SetupView.js";
import UnlockView from "./components/UnlockView.js";
import RecoveryView from "./components/RecoveryView.js";
import Dashboard from "./components/Dashboard.js";
import SessionExpiredModal from "./components/SessionExpiredModal.js";
import DialogModal from "./components/DialogModal.js";

const AppRoot = {
    components: {
        LoginView, SetupView, UnlockView, RecoveryView, Dashboard,
        SessionExpiredModal, DialogModal,
    },
    setup() {
        const auth = useAuthStore();
        // web-first-run: primeira via é o bootstrap (/setup/bootstrap) —
        // S8 (config válida) cai no login normal sem flash de UI.
        auth.bootstrap();
        return { auth };
    },
    template: `
      <main class="container flow-container">
        <component :is="auth.currentView" />
        <SessionExpiredModal />
        <DialogModal />
      </main>
    `,
};

createApp(AppRoot).use(createPinia()).mount("#app");
