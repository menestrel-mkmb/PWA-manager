// Sidebar da seção Configuração: Geral · Perfis · Importar/Exportar · Backups · Trocar senhas.
import { useDashboardStore } from "../stores/dashboard.js";
import { t } from "../lib/i18n.js";
import EntitySidebar from "./EntitySidebar.js";

export default {
    name: "ConfigSidebar",
    components: { EntitySidebar },
    setup() {
        const store = useDashboardStore();
        return { store, t };
    },
    template: `
      <EntitySidebar>
        <template #header>
          <h6 class="text-uppercase text-secondary mb-0"
              style="font-size:0.75rem; letter-spacing:0.05em;">
            <i class="bi bi-gear me-1"></i> {{ t("nav.config") }}
          </h6>
        </template>

        <template #fixed>
          <div class="persona-item"
               :class="{ active: store.configPage === 'geral' }"
               @click="store.selectConfigPage('geral')">
            <i class="bi" :class="store.configPage === 'geral'
                ? 'bi-gear-fill' : 'bi-gear'"></i>
            <span class="persona-name">{{ t("config.general") }}</span>
          </div>
          <div class="persona-item"
               :class="{ active: store.configPage === 'perfis' }"
               @click="store.selectConfigPage('perfis')">
            <i class="bi" :class="store.configPage === 'perfis'
                ? 'bi-person-badge-fill' : 'bi-person-badge'"></i>
            <span class="persona-name">{{ t("config.profiles") }}</span>
          </div>
          <div class="persona-item"
               :class="{ active: store.configPage === 'dados' }"
               @click="store.selectConfigPage('dados')">
            <i class="bi" :class="store.configPage === 'dados'
                ? 'bi-box-seam-fill' : 'bi-box-seam'"></i>
            <span class="persona-name">{{ t("config.data") }}</span>
          </div>
          <div class="persona-item"
               :class="{ active: store.configPage === 'backups' }"
               @click="store.selectConfigPage('backups')">
            <i class="bi" :class="store.configPage === 'backups'
                ? 'bi-archive-fill' : 'bi-archive'"></i>
            <span class="persona-name">{{ t("config.backups") }}</span>
          </div>
          <div class="persona-item"
               :class="{ active: store.configPage === 'senhas' }"
               @click="store.selectConfigPage('senhas')">
            <i class="bi" :class="store.configPage === 'senhas'
                ? 'bi-key-fill' : 'bi-key'"></i>
            <span class="persona-name">{{ t("config.passwords") }}</span>
          </div>
        </template>
      </EntitySidebar>
    `,
};
