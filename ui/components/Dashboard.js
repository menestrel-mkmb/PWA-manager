// Dashboard: navbar + sidebar + main content + log panel
import { onMounted, ref } from "vue";
import { useAuthStore } from "../stores/auth.js";
import { useDashboardStore } from "../stores/dashboard.js";
import PersonaSidebar from "./PersonaSidebar.js";
import AppChecklist from "./AppChecklist.js";
import ActionLog from "./ActionLog.js";
import SecureLockBtn from "./SecureLockBtn.js";
import InstallModeToggle from "./InstallModeToggle.js";
import LockOnLogoutToggle from "./LockOnLogoutToggle.js";
import PendingPanel from "./PendingPanel.js";
import Toaster from "./Toaster.js";

export default {
    name: "Dashboard",
    components: {
        PersonaSidebar, AppChecklist, ActionLog, SecureLockBtn,
        InstallModeToggle, LockOnLogoutToggle, PendingPanel, Toaster,
    },
    setup() {
        const auth = useAuthStore();
        const store = useDashboardStore();
        const sidebarOpen = ref(true);
        const syncing = ref(false);

        onMounted(async () => {
            await store.load();
            // F10-D2/D4: após o unlock, reconcilia se havia perfis ativos
            // criptografados (ex.: lock de shutdown do backend).
            if (store.reconcilePending) store.runApply();
        });

        async function syncSites() {
            syncing.value = true;
            try {
                await store.syncSites();
            } finally {
                syncing.value = false;
            }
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
            <LockOnLogoutToggle />
            <SecureLockBtn />
          </div>
        </nav>

        <!-- Runtime do Firefox PWA ausente (dependência dura do manager) -->
        <div v-if="!store.firefoxpwaOk"
             class="alert alert-danger rounded-0 mb-0 py-2 px-3 d-flex align-items-center gap-2">
          <i class="bi bi-exclamation-triangle-fill"></i>
          <span class="flex-grow-1">
            Runtime do Firefox PWA (<code>firefoxpwa</code>) não encontrado —
            Sync e Apply não funcionam.
          </span>
          <a class="btn btn-sm btn-outline-danger"
             href="https://pwasforfirefox.filips.si/installation"
             target="_blank" rel="noopener">
            Instalar PWAsForFirefox
          </a>
        </div>

        <!-- Aviso persistente de locks pendentes (Fase 6) -->
        <PendingPanel />

        <!-- F10-D4: sessão bloqueada aguardando reconciliação -->
        <div v-if="store.reconcilePending && !store.activity.running"
             class="alert alert-info rounded-0 mb-0 py-2 px-3 d-flex align-items-center gap-2">
          <i class="bi bi-shield-lock-fill"></i>
          <span class="flex-grow-1">Sessão bloqueada — há perfis criptografados para reconciliar.</span>
          <button class="btn btn-sm btn-info" @click="store.runApply()">Reconciliar agora</button>
        </div>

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

        <!-- F10-D7: progresso/notificações globais (visível com sidebar oculta) -->
        <Toaster />
      </div>
    `,
};
