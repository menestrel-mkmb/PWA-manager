// Sidebar de scripts (docs/sidebar-reimagined.md, D5/§5.2): entrada fixa
// "Catálogo" (volta à grade) + lista dos mesmos itens do catálogo de cards.
// Clique (card OU menu lateral) mexe na MESMA ref da store — o contêiner
// só reage à troca de selectedScriptId.
import { useDashboardStore } from "../stores/dashboard.js";
import ActivityIndicator from "./ActivityIndicator.js";

export default {
    name: "ScriptsSidebar",
    components: { ActivityIndicator },
    setup() {
        const store = useDashboardStore();
        return { store };
    },
    template: `
      <div class="d-flex flex-column h-100">
        <div class="px-3 pt-3 pb-2">
          <h6 class="text-uppercase text-secondary mb-0" style="font-size:0.75rem; letter-spacing:0.05em;">
            <i class="bi bi-code-square me-1"></i> Scripts
            ({{ store.scripts.length }})
          </h6>
        </div>

        <div class="flex-grow-1 overflow-auto px-2 pb-2">
          <!-- Página inicial da seção Scripts: grade de cards -->
          <div class="persona-item"
               :class="{ active: !store.selectedScriptId }"
               @click="store.closeScriptDetail()">
            <i class="bi bi-grid"></i>
            <span class="persona-name">Catálogo</span>
          </div>

          <div v-for="s in store.scripts" :key="s.id"
               class="persona-item"
               :class="{ active: store.selectedScriptId === s.id }"
               @click="store.selectScript(s.id)">
            <span class="persona-name">{{ s.title }}</span>
            <span class="badge bg-secondary">{{ s.prefs.length }}</span>
          </div>

          <div v-if="!store.scripts.length" class="text-center text-secondary py-4">
            <small>Nenhum script — crie o primeiro na grade.</small>
          </div>
        </div>

        <!-- F10-D7: progresso de criptografia/descriptografia -->
        <ActivityIndicator />
      </div>
    `,
};
