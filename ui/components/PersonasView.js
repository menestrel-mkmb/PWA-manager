// Catálogo de personas (docs/plans/normalize-ui.md, D3/D4/D9): página inicial
// da seção — botão Novo no header, separador, e a zona dinâmica (visões
// derivadas Todos (All) e Sem persona + personas reais A→z, cada uma com
// checkbox de ativar/desativar — D1). Clique no card entra na página interna
// da persona/visão. Importar/exportar vivem em Configuração → Importar/Exportar.
import { computed } from "vue";
import { useDashboardStore } from "../stores/dashboard.js";
import { useDialogStore } from "../stores/dialog.js";
import { t } from "../lib/i18n.js";
import CatalogView from "./CatalogView.js";

export default {
    name: "PersonasView",
    components: { CatalogView },
    setup() {
        const store = useDashboardStore();
        const dialog = useDialogStore();

        const all = computed(() => store.allPersona);
        const unassigned = computed(() => store.unassignedPersona);
        const items = computed(() => store.realPersonas);

        async function create() {
            const name = await dialog.prompt(t("personas.createPrompt"), {
                title: t("personas.createTitle"),
                placeholder: t("personas.createPlaceholder"),
            });
            if (name && name.trim()) await store.createPersona(name.trim());
        }

        function open(id) {
            store.selectPersona(id);
        }

        function siteCount(p) {
            return (p.site_ids || []).length;
        }

        return { store, all, unassigned, items, create, open, siteCount, t };
    },
    template: `
      <CatalogView :title="t('personas.catalogTitle')" icon="bi-people-fill"
                   :count="items.length"
                   :empty="!items.length && !store.sites.length"
                   empty-icon="bi-people"
                   :empty-text="t('personas.empty')">
        <template #actions>
          <button class="btn btn-sm btn-primary" @click="create">
            <i class="bi bi-plus-lg me-1"></i>{{ t("personas.new") }}
          </button>
        </template>

        <template #empty>
          <button class="btn btn-sm btn-primary" @click="create">
            <i class="bi bi-plus-lg me-1"></i>{{ t("personas.createFirst") }}
          </button>
        </template>

        <div class="row row-cols-1 row-cols-md-2 row-cols-xl-3 g-3 persona-grid">
          <!-- Visão derivada "Todos/All": todos os sites detectados -->
          <div class="col" v-if="all">
            <div class="card persona-card h-100 border-secondary"
                 :title="t('personas.all')" @click="open(all.id)">
              <div class="card-body">
                <div class="d-flex justify-content-between align-items-start gap-2">
                  <h6 class="card-title mb-1 text-truncate">
                    <i class="bi bi-collection me-1"></i>{{ t("personas.all") }}
                  </h6>
                  <div class="d-flex align-items-center gap-2 flex-shrink-0">
                    <span class="badge bg-secondary">{{ siteCount(all) }}</span>
                  </div>
                </div>
                <p class="card-text small text-secondary mb-0">
                  {{ t("personas.allDescription") }}
                </p>
              </div>
            </div>
          </div>

          <!-- Visão derivada "Sem persona": sites pendentes/sem vínculo real -->
          <div class="col" v-if="unassigned">
            <div class="card persona-card h-100 border-secondary"
                 :title="t('personas.unassigned')" @click="open(unassigned.id)">
              <div class="card-body">
                <div class="d-flex justify-content-between align-items-start gap-2">
                  <h6 class="card-title mb-1 text-truncate">
                    <i class="bi bi-person-dash me-1"></i>{{ t("personas.unassigned") }}
                  </h6>
                  <div class="d-flex align-items-center gap-2 flex-shrink-0">
                    <span class="badge bg-secondary">{{ siteCount(unassigned) }}</span>
                  </div>
                </div>
                <p class="card-text small text-secondary mb-0">
                  {{ t("personas.unassignedDescription") }}
                </p>
              </div>
            </div>
          </div>

          <div class="col" v-for="p in items" :key="p.id">
            <div class="card persona-card h-100"
                 :class="{ 'border-secondary': !p.enabled }"
                 :title="p.name" @click="open(p.id)">
              <div class="card-body">
                <div class="d-flex justify-content-between align-items-start gap-2">
                  <h6 class="card-title mb-1 text-truncate">{{ p.name }}</h6>
                  <div class="d-flex align-items-center gap-2 flex-shrink-0">
                    <span class="badge bg-secondary">{{ siteCount(p) }}</span>
                    <label class="card-check-hit"
                           :title="p.enabled
                               ? t('personas.toggleEnable')
                               : t('personas.toggleDisable')"
                           @click.stop>
                      <input class="form-check-input" type="checkbox"
                             :checked="p.enabled"
                             :aria-label="p.enabled
                                 ? t('personas.toggleEnable')
                                 : t('personas.toggleDisable')"
                             @click.stop @change="store.togglePersona(p.id)" />
                    </label>
                  </div>
                </div>
                <p class="card-text small text-secondary mb-0">
                  {{ p.enabled ? t("personas.active") : t("personas.inactive") }} ·
                  {{ t("personas.siteCount", { count: siteCount(p) }) }}
                </p>
              </div>
            </div>
          </div>
        </div>
      </CatalogView>
    `,
};
