// Sidebar de add-ons (docs/sidebar-reimagined.md, D5/D6/§5.3): entrada fixa
// "Catálogo" (volta à grade) + lista dos mesmos itens do catálogo de cards.
// Substitui o dropdown secundário do detalhe: clicar aqui muda
// selectedAddonId e o contêiner apenas atualiza.
import { useDashboardStore } from "../stores/dashboard.js";
import ActivityIndicator from "./ActivityIndicator.js";

export default {
    name: "AddonsSidebar",
    components: { ActivityIndicator },
    setup() {
        const store = useDashboardStore();
        return { store };
    },
    template: `
      <div class="d-flex flex-column h-100">
        <div class="px-3 pt-3 pb-2">
          <h6 class="text-uppercase text-secondary mb-0" style="font-size:0.75rem; letter-spacing:0.05em;">
            <i class="bi bi-puzzle me-1"></i> Add-ons
            ({{ store.addonsList.length }})
          </h6>
        </div>

        <div class="flex-grow-1 overflow-auto px-2 pb-2">
          <!-- Página inicial da seção Add-ons: grade de cards -->
          <div class="persona-item"
               :class="{ active: !store.selectedAddonId }"
               @click="store.closeAddonDetail()">
            <i class="bi bi-grid"></i>
            <span class="persona-name">Catálogo</span>
          </div>

          <div v-for="a in store.addonsList" :key="a.addon_id"
               class="persona-item"
               :class="{ active: store.selectedAddonId === a.addon_id }"
               @click="store.selectAddon(a.addon_id)">
            <span class="persona-name">{{ a.addon_name }}</span>
            <span class="badge bg-secondary">
              {{ (a.profiles || []).filter(p => p.installed).length }}
            </span>
          </div>

          <div v-if="!store.addonsList.length" class="text-center text-secondary py-4">
            <small>Nenhum add-on — os cards aparecem quando existirem.</small>
          </div>
        </div>

        <!-- F10-D7: progresso de criptografia/descriptografia -->
        <ActivityIndicator />
      </div>
    `,
};
