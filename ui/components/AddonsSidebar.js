// Sidebar de add-ons normalizada (docs/plans/normalize-ui.md, §4/5): entrada
// fixa "Catálogo" → separador → add-ons A→z (mesmos itens do catálogo).
import { useDashboardStore } from "../stores/dashboard.js";
import { t } from "../lib/i18n.js";
import EntitySidebar from "./EntitySidebar.js";

export default {
    name: "AddonsSidebar",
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
            <i class="bi bi-puzzle me-1"></i> {{ t("nav.addons") }}
            ({{ store.addonsList.length }})
          </h6>
        </template>

        <template #fixed>
          <div class="persona-item"
               :class="{ active: !store.selectedAddonId }"
               @click="store.closeAddonDetail()">
            <i class="bi bi-grid"></i>
            <span class="persona-name">{{ t("nav.catalog") }}</span>
          </div>
        </template>

        <div v-for="a in store.sortedAddons" :key="a.addon_id"
             class="persona-item"
             :class="{ active: store.selectedAddonId === a.addon_id }"
             @click="store.selectAddon(a.addon_id)">
          <span class="persona-name">{{ a.addon_name }}</span>
          <span class="badge bg-secondary">
            {{ (a.profiles || []).filter(p => p.installed).length }}
          </span>
        </div>

        <div v-if="!store.addonsList.length" class="text-center text-secondary py-4">
          <small>{{ t("sidebar.noneAddons") }}</small>
        </div>
      </EntitySidebar>
    `,
};
