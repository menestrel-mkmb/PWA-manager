// Dashboard: navbar + sidebar + main content + log panel
import { onMounted, ref } from "vue";
import { useAuthStore } from "../stores/auth.js";
import { useDashboardStore } from "../stores/dashboard.js";
import { Api } from "../lib/api.js";
import PersonaSidebar from "./PersonaSidebar.js";
import AppChecklist from "./AppChecklist.js";
import ActionLog from "./ActionLog.js";
import SecureLockBtn from "./SecureLockBtn.js";
import InstallModeToggle from "./InstallModeToggle.js";
import PendingPanel from "./PendingPanel.js";

export default {
    name: "Dashboard",
    components: { PersonaSidebar, AppChecklist, ActionLog, SecureLockBtn, InstallModeToggle, PendingPanel },
    setup() {
        const auth = useAuthStore();
        const store = useDashboardStore();
        const sidebarOpen = ref(true);
        const syncing = ref(false);

        onMounted(() => store.load());

        async function syncSites() {
            syncing.value = true;
            try {
                const result = await Api.post("/sites/sync");
                store.addLog(`Sync: ${result.imported} novos, ${result.updated} atualizados, ${result.total_in_config} total`);
                await store.load();
            } catch (e) {
                store.addLog(`Sync falhou: ${e.message}`);
            }
            syncing.value = false;
        }

        return { auth, store, sidebarOpen, syncing, syncSites };
    },
    template: `
      <div class="d-flex flex-column" style="height:100vh;">
        <!-- Navbar -->
        <nav class="header navbar navbar-dark px-3 d-flex justify-content-between"
             style="background:#1a1d23;">
          <div class="d-flex align-items-center gap-3">
            <button class="btn-sidebar-toggle" @click="sidebarOpen = !sidebarOpen">
              <i class="bi" :class="sidebarOpen ? 'bi-layout-sidebar' : 'bi-list'"></i>
            </button>
            <span class="navbar-brand mb-0 h6">
              <i class="bi bi-grid-fill me-2"></i>PWA Manager
            </span>
            <span v-if="store.currentMode === 'edit'" class="badge bg-warning text-dark">EDITANDO</span>
            <span v-if="store.currentMode === 'install'" class="badge bg-info">MODO INSTALAÇÃO</span>
          </div>
          <div class="d-flex align-items-center gap-3">
            <button v-if="store.currentMode === 'edit'"
                    class="btn btn-sm btn-outline-warning" @click="store.exitEditMode">
              <i class="bi bi-x-lg me-1"></i> Cancelar Edição
            </button>
            <button class="btn btn-sm btn-outline-secondary" @click="syncSites" :disabled="syncing">
              <i class="bi me-1" :class="syncing ? 'bi-arrow-clockwise spin' : 'bi-arrow-repeat'"></i>
              {{ syncing ? 'Sincronizando...' : 'Sync Sites' }}
            </button>
            <InstallModeToggle />
            <SecureLockBtn />
          </div>
        </nav>

        <!-- Aviso persistente de locks pendentes (Fase 6) -->
        <PendingPanel />

        <!-- Body -->
        <div class="body">
          <!-- Sidebar -->
          <div class="sidebar" :class="{ collapsed: !sidebarOpen }">
            <PersonaSidebar />
          </div>

          <!-- Main + Log -->
          <div class="main-area">
            <div class="content-card">
              <AppChecklist />
            </div>
            <div class="log-panel">
              <ActionLog />
            </div>
          </div>
        </div>
      </div>
    `,
};
