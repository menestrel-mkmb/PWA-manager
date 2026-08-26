// Entry point: Vue app + Pinia + roteamento por estado (sem vue-router)
import { createApp } from "vue";
import { createPinia } from "pinia";

import { useAuthStore } from "./stores/auth.js";
import LoginView from "./components/LoginView.js";
import UnlockView from "./components/UnlockView.js";
import RecoveryView from "./components/RecoveryView.js";
import Dashboard from "./components/Dashboard.js";

const AppRoot = {
    components: { LoginView, UnlockView, RecoveryView, Dashboard },
    setup() {
        const auth = useAuthStore();
        return { auth };
    },
    template: `
      <main class="container flow-container">
        <component :is="auth.currentView" />
      </main>
    `,
};

createApp(AppRoot).use(createPinia()).mount("#app");
