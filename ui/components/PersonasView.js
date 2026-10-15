// Catálogo de personas (docs/plans/normalize-ui.md, D3/D4/D9): página inicial
// da seção — toggles "Cifra ao sair" e "Instalação/Normal" + botão Novo no
// header, separador, e a zona dinâmica (balde All destacado + personas A→z,
// cada uma com checkbox de ativar/desativar — D1). Clique no card entra na
// página interna da persona.
import { computed } from "vue";
import { useDashboardStore } from "../stores/dashboard.js";
import { useDialogStore } from "../stores/dialog.js";
import CatalogView from "./CatalogView.js";
import InstallModeToggle from "./InstallModeToggle.js";
import LockOnLogoutToggle from "./LockOnLogoutToggle.js";

export default {
    name: "PersonasView",
    components: { CatalogView, InstallModeToggle, LockOnLogoutToggle },
    setup() {
        const store = useDashboardStore();
        const dialog = useDialogStore();

        const all = computed(
            () => store.personas.find(p => p.id === "all") || null
        );
        const items = computed(
            () => store.sortedPersonas.filter(p => p.id !== "all")
        );

        async function create() {
            const name = await dialog.prompt("Nome da nova persona:", {
                title: "Nova persona",
                placeholder: "Ex.: Trabalho",
            });
            if (name && name.trim()) await store.createPersona(name.trim());
        }

        function open(id) {
            store.selectPersona(id);
        }

        function siteCount(p) {
            return (p.site_ids || []).length;
        }

        return { store, all, items, create, open, siteCount };
    },
    template: `
      <CatalogView title="Personas" icon="bi-people-fill"
                   :count="store.personas.length"
                   :empty="!store.personas.length"
                   empty-icon="bi-people"
                   empty-text="Nenhuma persona cadastrada.">
        <template #tools>
          <LockOnLogoutToggle />
          <InstallModeToggle />
        </template>

        <template #actions>
          <button class="btn btn-sm btn-primary" @click="create">
            <i class="bi bi-plus-lg me-1"></i>Novo
          </button>
        </template>

        <template #empty>
          <button class="btn btn-sm btn-primary" @click="create">
            <i class="bi bi-plus-lg me-1"></i>Criar a primeira persona
          </button>
        </template>

        <div class="row row-cols-1 row-cols-md-2 row-cols-xl-3 g-3">
          <!-- Balde All: fixo/destacado, sem ações destrutivas -->
          <div class="col" v-if="all">
            <div class="card persona-card h-100 border-secondary"
                 :title="all.name" @click="open(all.id)">
              <div class="card-body">
                <div class="d-flex justify-content-between align-items-start gap-2">
                  <h6 class="card-title mb-1 text-truncate">
                    <i class="bi bi-infinity me-1"></i>{{ all.name }}
                  </h6>
                  <div class="d-flex align-items-center gap-2 flex-shrink-0">
                    <span class="badge bg-secondary">{{ siteCount(all) }}</span>
                    <input class="form-check-input" type="checkbox"
                           :checked="all.enabled"
                           title="Balde com todos os sites"
                           @click.stop @change="store.togglePersona(all.id)" />
                  </div>
                </div>
                <p class="card-text small text-secondary mb-0">
                  Todos os sites, sem restrição de persona.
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
                    <input class="form-check-input" type="checkbox"
                           :checked="p.enabled"
                           :title="p.enabled
                               ? 'Ativa — clique para desativar'
                               : 'Inativa — clique para ativar'"
                           @click.stop @change="store.togglePersona(p.id)" />
                  </div>
                </div>
                <p class="card-text small text-secondary mb-0">
                  {{ p.enabled ? 'Ativa' : 'Inativa' }} ·
                  {{ siteCount(p) }} site(s)
                </p>
              </div>
            </div>
          </div>
        </div>
      </CatalogView>
    `,
};
