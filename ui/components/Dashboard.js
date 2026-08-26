// View única contextual: header + personas/sites + log (zero abas)
import { onMounted } from "vue";
import { useAuthStore } from "../stores/auth.js";
import { useDashboardStore } from "../stores/dashboard.js";
import PersonaList from "./PersonaList.js";
import SiteList from "./SiteList.js";
import SecureLockBtn from "./SecureLockBtn.js";
import InstallModeToggle from "./InstallModeToggle.js";
import ActionLog from "./ActionLog.js";

export default {
    name: "Dashboard",
    components: { PersonaList, SiteList, SecureLockBtn, InstallModeToggle, ActionLog },
    setup() {
        const auth = useAuthStore();
        const store = useDashboardStore();

        onMounted(() => store.load());

        return { auth, store };
    },
    template: `
      <div class="flow-container">
        <header class="dashboard-header">
          <h1>PWA Manager</h1>
          <div class="actions">
            <InstallModeToggle />
            <SecureLockBtn />
          </div>
        </header>

        <article v-if="store.error" style="border-color: var(--pico-danger);">
          {{ store.error }} — <a href="#" onclick="location.reload()">recarregar</a>
        </article>

        <div class="dashboard-grid">
          <section>
            <h2>Personas</h2>
            <PersonaList />
          </section>
          <section>
            <h2>Sites <small v-if="store.activePersonaId">(contexto:
              {{ store.activePersonaId }})</small></h2>
            <SiteList />
          </section>
        </div>

        <footer style="margin-top: 1.5rem;">
          <h2>Atividade</h2>
          <ActionLog />
        </footer>
      </div>
    `,
};
