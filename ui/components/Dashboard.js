// Dashboard: navbar + sidebar + main content + log panel
import { onMounted, ref, watch } from "vue";
import { useAuthStore } from "../stores/auth.js";
import { useDashboardStore } from "../stores/dashboard.js";
import { t } from "../lib/i18n.js";
import PersonaSidebar from "./PersonaSidebar.js";
import ScriptsSidebar from "./ScriptsSidebar.js";
import AddonsSidebar from "./AddonsSidebar.js";
import AppChecklist from "./AppChecklist.js";
import ActionLog from "./ActionLog.js";
import SecureLockBtn from "./SecureLockBtn.js";
import InstallModeToggle from "./InstallModeToggle.js";
import LockOnLogoutToggle from "./LockOnLogoutToggle.js";
import PendingPanel from "./PendingPanel.js";
import ResultanteView from "./ResultanteView.js";
import PersonasView from "./PersonasView.js";
import ScriptsView from "./ScriptsView.js";
import AddonsView from "./AddonsView.js";
import Toaster from "./Toaster.js";
import ChangePasswordWizard from "./ChangePasswordWizard.js";
import LocaleSwitch from "./LocaleSwitch.js";

export default {
    name: "Dashboard",
    components: {
        PersonaSidebar, ScriptsSidebar, AddonsSidebar, AppChecklist, ActionLog,
        SecureLockBtn, InstallModeToggle, LockOnLogoutToggle, PendingPanel,
        ResultanteView, PersonasView, ScriptsView, AddonsView, Toaster,
        ChangePasswordWizard, LocaleSwitch,
    },
    setup() {
        const auth = useAuthStore();
        const store = useDashboardStore();
        const sidebarOpen = ref(true);
        const syncing = ref(false);

        onMounted(async () => {
            await store.load();
            // Badge da entrada "Estado atual" + base da conferência (docs/uxui… §3.1)
            store.loadResultante();
            // F10-D2/D4: após o unlock, reconcilia se havia perfis ativos
            // criptografados (ex.: lock de shutdown do backend).
            if (store.reconcilePending) store.runApply();
        });

        // Em modo edição a barra de abas Some — a página interna da persona
        // (personaPage='lista') permanece aberta (normalize-ui, Fase 2)
        watch(() => store.currentMode, m => {
            if (m === "edit") store.mainTab = "personas";
        });

        // Troca de SEÇÃO: as refs de seleção (personaPage, selectedScriptId,
        // selectedAddonId) não são limpas ⇒ a última página é restaurada
        // (docs/sidebar-reimagined.md, D3).
        function selectTab(name) {
            store.mainTab = name;
            if (name === "scripts") store.loadScripts();
            if (name === "addons") store.loadAddons();
            if (name === "personas" && store.personaPage === "estado") {
                store.loadResultante();
            }
        }

        async function syncSites() {
            syncing.value = true;
            try {
                await store.syncSites();
            } finally {
                syncing.value = false;
            }
        }

        return { auth, store, sidebarOpen, syncing, syncSites, selectTab, t };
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
              <i class="bi bi-grid-fill me-2"></i>{{ t("app.title") }}
            </span>
            <span v-if="store.currentMode === 'edit'" class="badge bg-warning text-dark">{{ t("dashboard.editBadge") }}</span>
            <span v-if="store.currentMode === 'install'" class="badge bg-info">{{ t("dashboard.installBadge") }}</span>
          </div>
          <div class="d-flex align-items-center gap-3">
            <button v-if="store.currentMode === 'edit'"
                    class="btn btn-sm btn-outline-warning" @click="store.exitEditMode">
              <i class="bi bi-x-lg me-1"></i> {{ t("dashboard.cancelEdit") }}
            </button>
            <button class="btn btn-sm btn-outline-secondary" @click="syncSites" :disabled="syncing">
              <i class="bi me-1" :class="syncing ? 'bi-arrow-clockwise spin' : 'bi-arrow-repeat'"></i>
              {{ syncing ? t("dashboard.syncing") : t("dashboard.sync") }}
            </button>
            <LocaleSwitch />
            <SecureLockBtn />
          </div>
        </nav>

        <!-- Runtime do Firefox PWA ausente (dependência dura do manager) -->
        <div v-if="!store.firefoxpwaOk"
             class="alert alert-danger rounded-0 mb-0 py-2 px-3 d-flex align-items-center gap-2">
          <i class="bi bi-exclamation-triangle-fill"></i>
          <span class="flex-grow-1">
            {{ t("dashboard.firefoxpwaMissingPrefix") }}<code>firefoxpwa</code>{{ t("dashboard.firefoxpwaMissingSuffix") }}
          </span>
          <a class="btn btn-sm btn-outline-danger"
             href="https://pwasforfirefox.filips.si/installation"
             target="_blank" rel="noopener">
            {{ t("dashboard.installPwas") }}
          </a>
        </div>

        <!-- Aviso persistente de locks pendentes (Fase 6) -->
        <PendingPanel />

        <!-- F10-D4: sessão bloqueada aguardando reconciliação -->
        <div v-if="store.reconcilePending && !store.activity.running"
             class="alert alert-info rounded-0 mb-0 py-2 px-3 d-flex align-items-center gap-2">
          <i class="bi bi-shield-lock-fill"></i>
          <span class="flex-grow-1">{{ t("dashboard.reconcileBanner") }}</span>
          <button class="btn btn-sm btn-info" @click="store.runApply()">{{ t("dashboard.reconcileNow") }}</button>
        </div>

        <!-- Abas de seção: englobam menu lateral + contêiner
             (docs/sidebar-reimagined.md, D1/D2; ocultas em modo edição) -->
        <ul class="nav nav-tabs px-2 pt-2 mb-0 flex-shrink-0"
            v-if="store.currentMode !== 'edit'">
          <li class="nav-item">
            <button class="nav-link py-1"
                    :class="{ active: store.mainTab === 'personas' }"
                    @click="selectTab('personas')">{{ t("nav.personas") }}</button>
          </li>
          <li class="nav-item">
            <button class="nav-link py-1"
                    :class="{ active: store.mainTab === 'scripts' }"
                    @click="selectTab('scripts')">{{ t("nav.scripts") }}</button>
          </li>
          <li class="nav-item">
            <button class="nav-link py-1"
                    :class="{ active: store.mainTab === 'addons' }"
                    @click="selectTab('addons')">{{ t("nav.addons") }}</button>
          </li>
          <li class="nav-item">
            <button class="nav-link py-1"
                    :class="{ active: store.mainTab === 'seguranca' }"
                    @click="selectTab('seguranca')">{{ t("nav.security") }}</button>
          </li>
        </ul>

        <!-- Body -->
        <div class="body">
          <!-- Sidebar inteligente: a lista muda com a seção ativa
               (Segurança é um wizard full-width, sem sidebar) -->
          <div class="sidebar" :class="{ collapsed: !sidebarOpen }"
               v-if="store.mainTab !== 'seguranca'">
            <PersonaSidebar v-if="store.mainTab === 'personas'" />
            <ScriptsSidebar v-else-if="store.mainTab === 'scripts'" />
            <AddonsSidebar v-else />
          </div>

          <!-- Main + Log -->
          <div class="main-area">
            <div class="content-card d-flex flex-column" style="overflow:hidden;">
              <!-- Toolbar de EDICÃO: exceção à regra D3 (normalize-ui) — as
                   toggles Normal/Instalação e cifra ao sair vivem no header
                   do catálogo de personas; em modo edição só há esta página. -->
              <div v-if="store.mainTab === 'personas' && store.currentMode === 'edit'"
                   class="px-3 py-2 border-bottom d-flex align-items-center gap-3 flex-shrink-0">
                <InstallModeToggle />
                <LockOnLogoutToggle />
              </div>

              <div class="flex-grow-1 overflow-hidden" style="min-height:0;">
                <AppChecklist
                  v-if="store.currentMode === 'edit' ||
                        (store.mainTab === 'personas' && store.personaPage === 'lista')" />
                <PersonasView
                  v-else-if="store.mainTab === 'personas' && store.personaPage === 'catalogo'" />
                <ResultanteView
                  v-else-if="store.mainTab === 'personas' && store.personaPage === 'estado'" />
                <ScriptsView v-else-if="store.mainTab === 'scripts'" />
                <AddonsView v-else-if="store.mainTab === 'addons'" />
                <ChangePasswordWizard v-else-if="store.mainTab === 'seguranca'" />
              </div>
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
