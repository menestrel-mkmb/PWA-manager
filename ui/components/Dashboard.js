// Dashboard: shell de 2 modos (desktop ≥1024 / compacto <1024) +
// sidebar contextual + main content + taskbar/rail + ações + toaster.
import { nextTick, onMounted, onUnmounted, provide, ref, watch } from "vue";
import { useAuthStore } from "../stores/auth.js";
import { useDashboardStore } from "../stores/dashboard.js";
import { t } from "../lib/i18n.js";
import PersonaSidebar from "./PersonaSidebar.js";
import ScriptsSidebar from "./ScriptsSidebar.js";
import AddonsSidebar from "./AddonsSidebar.js";
import AppChecklist from "./AppChecklist.js";
import ActionLog from "./ActionLog.js";
import SecureLockBtn from "./SecureLockBtn.js";
import ConfigSidebar from "./ConfigSidebar.js";
import ConfigGeneralView from "./ConfigGeneralView.js";
import ConfigProfilesView from "./ConfigProfilesView.js";
import ConfigDataView from "./ConfigDataView.js";
import ConfigBackupsView from "./ConfigBackupsView.js";
import PendingPanel from "./PendingPanel.js";
import ResultanteView from "./ResultanteView.js";
import PersonasView from "./PersonasView.js";
import ScriptsView from "./ScriptsView.js";
import AddonsView from "./AddonsView.js";
import Toaster from "./Toaster.js";
import ChangePasswordWizard from "./ChangePasswordWizard.js";
import LocaleSwitch from "./LocaleSwitch.js";
import AppActions from "./AppActions.js";

export default {
    name: "Dashboard",
    components: {
        PersonaSidebar, ScriptsSidebar, AddonsSidebar, AppChecklist, ActionLog,
        SecureLockBtn, ConfigSidebar, ConfigGeneralView, ConfigProfilesView,
        ConfigDataView, ConfigBackupsView, PendingPanel, ResultanteView, PersonasView, ScriptsView, AddonsView,
        Toaster, ChangePasswordWizard, LocaleSwitch, AppActions,
    },
    setup() {
        const auth = useAuthStore();
        const store = useDashboardStore();
        const sidebarOpen = ref(true);
        const syncing = ref(false);
        const compactQuery = window.matchMedia("(max-width: 1023.98px)");
        const isCompact = ref(compactQuery.matches);
        const actionsOpen = ref(false);
        const logOpen = ref(false);
        const detailContext = ref(null);
        const detailMenuOpen = ref(false);
        const detailMenu = ref(null);
        const detailMenuBtn = ref(null);
        const rootActionsBtn = ref(null);
        provide("pwmDetailContext", detailContext);

        function onDetailMenuKeydown(e) {
            if (e.key === "Escape") {
                e.preventDefault();
                closeDetailMenu(true);
                return;
            }
            if (e.key !== "Tab" || !detailMenu.value) return;
            const items = [...detailMenu.value.querySelectorAll(
                '[role="menuitem"]:not(:disabled)'
            )];
            if (!items.length) return;
            const first = items[0];
            const last = items[items.length - 1];
            if (e.shiftKey && document.activeElement === first) {
                e.preventDefault();
                last.focus();
            } else if (!e.shiftKey && document.activeElement === last) {
                e.preventDefault();
                first.focus();
            }
        }

        function toggleDetailMenu() {
            detailMenuOpen.value = !detailMenuOpen.value;
            if (detailMenuOpen.value) {
                nextTick(() => {
                    const first = detailMenu.value?.querySelector(
                        '[role="menuitem"]:not(:disabled)'
                    );
                    (first || detailMenuBtn.value)?.focus();
                });
            }
        }

        function closeDetailMenu(restoreFocus = false) {
            if (!detailMenuOpen.value) return;
            detailMenuOpen.value = false;
            if (restoreFocus) nextTick(() => detailMenuBtn.value?.focus());
        }

        function runDetailAction(act) {
            detailMenuOpen.value = false;
            act.onClick?.();
        }

        function onGlobalKeydown(e) {
            if (e.key === "Escape" && detailMenuOpen.value) {
                e.preventDefault();
                closeDetailMenu(true);
            }
        }

        watch(detailContext, val => {
            detailMenuOpen.value = false;
            if (!val && isCompact.value) {
                nextTick(() => rootActionsBtn.value?.focus());
            }
        });

        function onCompactChange(ev) {
            isCompact.value = ev.matches;
            if (!ev.matches) actionsOpen.value = false;
        }

        onMounted(async () => {
            if (compactQuery.addEventListener) {
                compactQuery.addEventListener("change", onCompactChange);
            } else if (compactQuery.addListener) {
                compactQuery.addListener(onCompactChange);
            }
            document.addEventListener("keydown", onGlobalKeydown);
            await store.load();
            // Badge da entrada "Estado atual" + base da conferência (docs/uxui… §3.1)
            store.loadResultante();
            // F10-D2/D4: após o unlock, reconcilia se havia perfis ativos
            // criptografados (ex.: lock de shutdown do backend).
            if (store.reconcilePending) store.runApply();
        });

        onUnmounted(() => {
            document.removeEventListener("keydown", onGlobalKeydown);
            if (!compactQuery) return;
            if (compactQuery.removeEventListener) {
                compactQuery.removeEventListener("change", onCompactChange);
            } else if (compactQuery.removeListener) {
                compactQuery.removeListener(onCompactChange);
            }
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
            if (name === "config" && store.configPage === "perfis") {
                store.loadRuntimeProfiles();
            }
            if (name === "config" && store.configPage === "backups") {
                store.loadBackups();
            }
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

        function logText() {
            return store.log.map(entry => entry.message
                ? `[${entry.time}] ${entry.message}`
                : `[${entry.time}] ${entry.method} ${entry.path} → ${entry.status || "..."}`
            ).join("\n");
        }

        async function copyLog() {
            const text = logText();
            try {
                if (navigator.clipboard && navigator.clipboard.writeText) {
                    await navigator.clipboard.writeText(text);
                    return;
                }
            } catch { /* fallback abaixo */ }
            try {
                const area = document.createElement("textarea");
                area.value = text;
                area.setAttribute("readonly", "");
                area.style.position = "fixed";
                area.style.opacity = "0";
                document.body.appendChild(area);
                area.select();
                document.execCommand("copy");
                area.remove();
            } catch { /* fallback silencioso */ }
        }

        return {
            auth, store, sidebarOpen, syncing, isCompact, actionsOpen,
            logOpen, copyLog,
            detailContext, detailMenuOpen, detailMenu, detailMenuBtn,
            rootActionsBtn, toggleDetailMenu, closeDetailMenu, runDetailAction,
            onDetailMenuKeydown, syncSites, selectTab, t,
        };
    },
    template: `
      <div class="d-flex flex-column pwm-shell" :class="{ 'is-compact': isCompact }"
           style="height:100vh; height:100dvh;">
        <!-- Desktop navbar (≥1024) -->
        <nav v-if="!isCompact" class="header navbar navbar-dark px-3 d-flex justify-content-between">
          <div class="d-flex align-items-center gap-3">
            <button class="btn-sidebar-toggle" @click="sidebarOpen = !sidebarOpen">
              <i class="bi" :class="sidebarOpen ? 'bi-layout-sidebar' : 'bi-list'"></i>
            </button>
            <span class="navbar-brand mb-0 h6 pwm-brand">
              <img class="pwm-brand-mark" src="./assets/mark.svg" alt="" width="28" height="28">
              {{ t("app.title") }}
            </span>
            <span v-if="store.currentMode === 'edit'" class="badge bg-warning text-dark">{{ t("dashboard.editBadge") }}</span>
          </div>
          <AppActions variant="header" />
        </nav>

        <!-- Compact app bar (<1024): contextual no detalhe (D6) -->
        <header v-if="isCompact" class="compact-appbar safe-top safe-x">
          <div v-if="detailContext" class="compact-detail-bar">
            <button type="button" class="appbar-icon-btn"
                    :aria-label="t('common.back')" :title="t('common.back')"
                    :disabled="detailContext.backDisabled"
                    @click="detailContext.onBack && detailContext.onBack()">
              <i class="bi bi-arrow-left"></i>
            </button>
            <span class="compact-detail-title">{{ detailContext.title || "" }}</span>
            <template v-if="detailContext.edit && detailContext.edit.active">
              <button type="button" class="btn btn-sm btn-outline-secondary compact-edit-btn"
                      :disabled="detailContext.edit.busy"
                      @click="detailContext.edit.onCancel && detailContext.edit.onCancel()">
                {{ t("common.cancel") }}
              </button>
              <button type="button" class="btn btn-sm btn-primary compact-edit-btn"
                      :disabled="detailContext.edit.busy"
                      @click="detailContext.edit.onSave && detailContext.edit.onSave()">
                {{ t("common.save") }}
              </button>
            </template>
            <div v-else-if="detailContext.actions && detailContext.actions.length"
                 class="detail-menu-wrap">
              <button type="button" ref="detailMenuBtn" class="appbar-icon-btn"
                      :aria-label="t('common.actions')"
                      aria-haspopup="menu"
                      :aria-expanded="detailMenuOpen ? 'true' : 'false'"
                      aria-controls="pwm-detail-menu"
                      @click.stop="toggleDetailMenu">
                <i class="bi bi-three-dots-vertical"></i>
              </button>
              <div v-if="detailMenuOpen" class="detail-menu-scrim"
                   @click="closeDetailMenu(true)"></div>
              <div v-if="detailMenuOpen" id="pwm-detail-menu" ref="detailMenu"
                   class="detail-menu" role="menu"
                   @click.stop @keydown="onDetailMenuKeydown">
                <template v-for="(act, i) in detailContext.actions" :key="act.id">
                  <div v-if="act.danger && i > 0" class="detail-menu-divider"
                       role="separator"></div>
                  <button type="button" class="detail-menu-item"
                          :class="{ 'text-danger': act.danger }"
                          role="menuitem" :disabled="act.disabled"
                          @click="runDetailAction(act)">
                    <i class="bi" :class="act.icon"></i>
                    <span>{{ act.label }}</span>
                  </button>
                </template>
              </div>
            </div>
          </div>

          <template v-else>
            <div class="compact-brand min-w-0">
              <img class="pwm-brand-mark pwm-brand-mark--sm" src="./assets/mark.svg" alt="" width="24" height="24">
              <span class="text-truncate">{{ t("app.title") }}</span>
            </div>
            <div class="compact-appbar-actions">
              <button type="button" class="appbar-icon-btn"
                      :disabled="syncing" :aria-label="t('dashboard.sync')"
                      :title="t('dashboard.sync')" @click="syncSites">
                <i class="bi" :class="syncing ? 'bi-arrow-clockwise spin' : 'bi-arrow-repeat'"></i>
              </button>
              <button type="button" ref="rootActionsBtn" class="appbar-icon-btn"
                      :aria-label="t('common.actions')"
                      :aria-expanded="actionsOpen ? 'true' : 'false'"
                      aria-controls="pwm-actions-sheet"
                      @click="actionsOpen = true">
                <i class="bi bi-three-dots-vertical"></i>
              </button>
            </div>
          </template>
        </header>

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

        <!-- Abas de seção desktop: englobam menu lateral + contêiner
             (docs/sidebar-reimagined.md, D1/D2; ocultas em modo edição) -->
        <template v-if="!isCompact">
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
                      :class="{ active: store.mainTab === 'config' }"
                      @click="selectTab('config')">{{ t("nav.config") }}</button>
            </li>
          </ul>
        </template>

        <!-- Body -->
        <div class="body">
          <!-- Sidebar inteligente desktop: a lista muda com a seção ativa -->
          <div class="sidebar" :class="{ collapsed: !sidebarOpen }"
               v-if="!isCompact">
            <PersonaSidebar v-if="store.mainTab === 'personas'" />
            <ScriptsSidebar v-else-if="store.mainTab === 'scripts'" />
            <AddonsSidebar v-else-if="store.mainTab === 'addons'" />
            <ConfigSidebar v-else />
          </div>

          <!-- Main -->
          <div class="main-area">
            <div class="content-card d-flex flex-column" style="overflow:hidden;">
              <!-- Subnavegação inline de Personas no compacto (D5) -->
              <div v-if="isCompact && store.mainTab === 'personas'
                        && store.personaPage !== 'lista'
                        && store.currentMode !== 'edit'"
                   class="persona-subnav px-3 py-2 border-bottom flex-shrink-0">
                <div class="pwm-segmented" role="group" :aria-label="t('nav.personas')">
                  <button type="button"
                          :class="{ active: store.personaPage === 'catalogo' }"
                          :aria-pressed="store.personaPage === 'catalogo' ? 'true' : 'false'"
                          @click="store.selectPersonaCatalog()">
                    <i class="bi" :class="store.personaPage === 'catalogo'
                        ? 'bi-grid-fill' : 'bi-grid'"></i>{{ t("nav.catalog") }}
                  </button>
                  <button type="button"
                          :class="{ active: store.personaPage === 'estado' }"
                          :aria-pressed="store.personaPage === 'estado' ? 'true' : 'false'"
                          @click="store.selectEstadoAtual()">
                    <i class="bi" :class="store.personaPage === 'estado'
                        ? 'bi-clipboard-data-fill' : 'bi-clipboard-data'"></i>{{ t("nav.currentState") }}
                  </button>
                </div>
              </div>

              <!-- Subnavegação inline de Configuração no compacto -->
              <div v-if="isCompact && store.mainTab === 'config'"
                   class="persona-subnav px-3 py-2 border-bottom flex-shrink-0">
                <div class="pwm-segmented" role="group" :aria-label="t('nav.config')">
                  <button type="button"
                          :class="{ active: store.configPage === 'geral' }"
                          :aria-pressed="store.configPage === 'geral' ? 'true' : 'false'"
                          @click="store.selectConfigPage('geral')">
                    <i class="bi" :class="store.configPage === 'geral'
                        ? 'bi-gear-fill' : 'bi-gear'"></i>{{ t("config.general") }}
                  </button>
                  <button type="button"
                          :class="{ active: store.configPage === 'perfis' }"
                          :aria-pressed="store.configPage === 'perfis' ? 'true' : 'false'"
                          @click="store.selectConfigPage('perfis')">
                    <i class="bi" :class="store.configPage === 'perfis'
                        ? 'bi-person-badge-fill' : 'bi-person-badge'"></i>{{ t("config.profiles") }}
                  </button>
                  <button type="button"
                          :class="{ active: store.configPage === 'dados' }"
                          :aria-pressed="store.configPage === 'dados' ? 'true' : 'false'"
                          @click="store.selectConfigPage('dados')">
                    <i class="bi" :class="store.configPage === 'dados'
                        ? 'bi-box-seam-fill' : 'bi-box-seam'"></i>{{ t("config.data") }}
                  </button>
                  <button type="button"
                          :class="{ active: store.configPage === 'backups' }"
                          :aria-pressed="store.configPage === 'backups' ? 'true' : 'false'"
                          @click="store.selectConfigPage('backups')">
                    <i class="bi" :class="store.configPage === 'backups'
                        ? 'bi-archive-fill' : 'bi-archive'"></i>{{ t("config.backups") }}
                  </button>
                  <button type="button"
                          :class="{ active: store.configPage === 'senhas' }"
                          :aria-pressed="store.configPage === 'senhas' ? 'true' : 'false'"
                          @click="store.selectConfigPage('senhas')">
                    <i class="bi" :class="store.configPage === 'senhas'
                        ? 'bi-key-fill' : 'bi-key'"></i>{{ t("config.passwords") }}
                  </button>
                </div>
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
                <ConfigGeneralView
                  v-else-if="store.mainTab === 'config' && store.configPage === 'geral'" />
                <ConfigProfilesView
                  v-else-if="store.mainTab === 'config' && store.configPage === 'perfis'" />
                <ConfigDataView
                  v-else-if="store.mainTab === 'config' && store.configPage === 'dados'" />
                <ConfigBackupsView
                  v-else-if="store.mainTab === 'config' && store.configPage === 'backups'" />
                <ChangePasswordWizard
                  v-else-if="store.mainTab === 'config' && store.configPage === 'senhas'" />
              </div>

              <!-- Log de atividade embutido em Configuração → Trocar senhas (D9) -->
              <div v-if="store.mainTab === 'config' && store.configPage === 'senhas'"
                   class="security-log-panel">
                <div class="security-log-bar">
                  <button type="button" class="security-log-toggle"
                          :aria-expanded="logOpen ? 'true' : 'false'"
                          aria-controls="security-log-body"
                          @click="logOpen = !logOpen">
                    <i class="bi bi-terminal-fill"></i>
                    <span class="text-truncate">{{ t("actionLog.debugTitle") }}</span>
                    <i class="bi" :class="logOpen ? 'bi-chevron-down' : 'bi-chevron-up'"></i>
                  </button>
                  <div class="security-log-actions">
                    <button type="button" class="btn btn-sm btn-outline-secondary"
                            :aria-label="t('actionLog.copy')" :title="t('actionLog.copy')"
                            @click="copyLog">
                      <i class="bi bi-clipboard"></i>
                      <span class="d-none d-sm-inline">{{ t("actionLog.copy") }}</span>
                    </button>
                    <button type="button" class="btn btn-sm btn-outline-secondary"
                            :aria-label="t('actionLog.clear')" :title="t('actionLog.clear')"
                            @click="store.clearLog()">
                      <i class="bi bi-trash"></i>
                      <span class="d-none d-sm-inline">{{ t("actionLog.clear") }}</span>
                    </button>
                  </div>
                </div>
                <div v-show="logOpen" id="security-log-body" class="security-log-body">
                  <ActionLog embedded />
                </div>
              </div>
            </div>
          </div>

          <!-- Navegação primária compacta: bottom taskbar (retrato) ou rail
               lateral (landscape curto), via CSS -->
          <nav v-if="isCompact" class="compact-nav safe-bottom safe-x"
               :aria-label="t('common.navigation')">
            <div class="compact-nav-inner">
              <button type="button" class="compact-nav-item"
                      :class="{ active: store.mainTab === 'personas' }"
                      :aria-current="store.mainTab === 'personas' ? 'page' : null"
                      @click="selectTab('personas')">
                <i class="bi" :class="store.mainTab === 'personas'
                    ? 'bi-people-fill' : 'bi-people'"></i>
                <span>{{ t("nav.personas") }}</span>
              </button>
              <button type="button" class="compact-nav-item"
                      :class="{ active: store.mainTab === 'scripts' }"
                      :aria-current="store.mainTab === 'scripts' ? 'page' : null"
                      @click="selectTab('scripts')">
                <i class="bi" :class="store.mainTab === 'scripts'
                    ? 'bi-terminal-fill' : 'bi-terminal'"></i>
                <span>{{ t("nav.scripts") }}</span>
              </button>
              <button type="button" class="compact-nav-item"
                      :class="{ active: store.mainTab === 'addons' }"
                      :aria-current="store.mainTab === 'addons' ? 'page' : null"
                      @click="selectTab('addons')">
                <i class="bi" :class="store.mainTab === 'addons'
                    ? 'bi-puzzle-fill' : 'bi-puzzle'"></i>
                <span>{{ t("nav.addons") }}</span>
              </button>
              <button type="button" class="compact-nav-item"
                      :class="{ active: store.mainTab === 'config' }"
                      :aria-current="store.mainTab === 'config' ? 'page' : null"
                      @click="selectTab('config')">
                <i class="bi" :class="store.mainTab === 'config'
                    ? 'bi-gear-fill' : 'bi-gear'"></i>
                <span>{{ t("nav.config") }}</span>
              </button>
            </div>
          </nav>
        </div>

        <!-- Bottom sheet Ações (compacto) -->
        <AppActions v-if="isCompact && actionsOpen" variant="sheet"
                    @close="actionsOpen = false" />

        <!-- F10-D7: progresso/notificações globais (visível com sidebar oculta) -->
        <Toaster />
      </div>
    `,
};
