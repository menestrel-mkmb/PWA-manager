// Sidebar de personas normalizada (docs/plans/normalize-ui.md, D6): entradas
// fixas Catálogo · Estado atual · All → separador → personas A→z com
// checkbox de ativar/desativar (D1). O CRUD (novo/renomear/editar/excluir)
// vive no catálogo e na página interna da persona.
import { computed } from "vue";
import { useDashboardStore } from "../stores/dashboard.js";
import { t } from "../lib/i18n.js";
import EntitySidebar from "./EntitySidebar.js";

export default {
    name: "PersonaSidebar",
    components: { EntitySidebar },
    setup() {
        const store = useDashboardStore();

        // Badge da entrada fixa "Estado atual"
        const pendingCount = computed(() => {
            const s = store.resultante?.summary;
            return s ? s.pending_encrypt + s.pending_decrypt : 0;
        });

        const all = computed(
            () => store.personas.find(p => p.id === "all") || null
        );
        const items = computed(
            () => store.sortedPersonas.filter(p => p.id !== "all")
        );

        return { store, pendingCount, all, items, t };
    },
    template: `
      <EntitySidebar>
        <template #header>
          <h6 class="text-uppercase text-secondary mb-0"
              style="font-size:0.75rem; letter-spacing:0.05em;">
            <i class="bi bi-people-fill me-1"></i> {{ t("nav.personas") }}
            ({{ store.personas.length }})
          </h6>
        </template>

        <template #fixed>
          <div class="persona-item"
               :class="{ active: store.personaPage === 'catalogo' }"
               @click="store.selectPersonaCatalog()">
            <i class="bi bi-grid"></i>
            <span class="persona-name">{{ t("nav.catalog") }}</span>
          </div>

          <div class="persona-item"
               :class="{ active: store.personaPage === 'estado' }"
               @click="store.selectEstadoAtual()">
            <i class="bi bi-speedometer2"></i>
            <span class="persona-name">{{ t("nav.currentState") }}</span>
            <span v-if="pendingCount" class="badge bg-warning text-dark">
              {{ pendingCount }}
            </span>
          </div>

          <div v-if="all" class="persona-item"
               :class="{ active: store.personaPage === 'lista' && store.activePersonaId === all.id }"
               @click="store.selectPersona(all.id)">
            <label v-if="store.currentMode === 'runtime'" class="row-check-hit"
                   :aria-label="all.name" @click.stop>
              <input class="form-check-input" type="checkbox"
                     :checked="all.enabled"
                     :aria-label="all.name"
                     @click.stop @change="store.togglePersona(all.id)">
            </label>
            <i class="bi bi-infinity"></i>
            <span class="persona-name">{{ all.name }}</span>
          </div>
        </template>

        <div v-for="p in items" :key="p.id" class="persona-item"
             :class="{ active: store.personaPage === 'lista' && store.activePersonaId === p.id,
                       disabled: !p.enabled && store.currentMode === 'runtime' }"
             @click="store.selectPersona(p.id)">
          <label v-if="store.currentMode === 'runtime'" class="row-check-hit"
                 :aria-label="p.name" @click.stop>
            <input class="form-check-input" type="checkbox"
                   :checked="p.enabled"
                   :aria-label="p.name"
                   @click.stop @change="store.togglePersona(p.id)">
          </label>
          <span class="persona-name">{{ p.name }}</span>
          <span class="badge bg-secondary">{{ (p.site_ids || []).length }}</span>
        </div>

        <div v-if="!items.length" class="text-center text-secondary py-4">
          <small>{{ t("sidebar.nonePersonas") }}</small>
        </div>
      </EntitySidebar>
    `,
};
