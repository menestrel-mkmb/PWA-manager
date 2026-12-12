// Sidebar de scripts normalizada (docs/plans/normalize-ui.md, §4/5): entrada
// fixa "Catálogo" → separador → scripts A→z (mesmos itens do catálogo de
// cards). Clique (card OU menu lateral) mexe na MESMA ref da store.
import { useDashboardStore } from "../stores/dashboard.js";
import { t } from "../lib/i18n.js";
import EntitySidebar from "./EntitySidebar.js";

export default {
    name: "ScriptsSidebar",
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
            <i class="bi bi-code-square me-1"></i> {{ t("nav.scripts") }}
            ({{ store.scripts.length }})
          </h6>
        </template>

        <template #fixed>
          <div class="persona-item"
               :class="{ active: !store.selectedScriptId }"
               @click="store.closeScriptDetail()">
            <i class="bi bi-grid"></i>
            <span class="persona-name">{{ t("nav.catalog") }}</span>
          </div>
        </template>

        <div v-for="s in store.sortedScripts" :key="s.id"
             class="persona-item"
             :class="{ active: store.selectedScriptId === s.id }"
             @click="store.selectScript(s.id)">
          <span class="persona-name">{{ s.title }}</span>
          <span class="badge bg-secondary">{{ s.prefs.length }}</span>
        </div>

        <div v-if="!store.scripts.length" class="text-center text-secondary py-4">
          <small>{{ t("sidebar.noneScripts") }}</small>
        </div>
      </EntitySidebar>
    `,
};
