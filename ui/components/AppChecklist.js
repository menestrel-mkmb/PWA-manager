// Checklist de apps: visualização (runtime) e edição (edit mode)
import { computed, ref, watch } from "vue";
import { useDashboardStore } from "../stores/dashboard.js";

function cleanUrl(url) {
    try { return new URL(url).hostname.replace(/^www\./, ""); }
    catch { return url; }
}

export default {
    name: "AppChecklist",
    setup() {
        const store = useDashboardStore();
        const localSiteIds = ref([]);

        // Índice REATIVO app_id -> {count, names} derivado de store.personas:
        // a tag de contagem passa a acompanhar criar/excluir/salvar personas
        // sem depender de um refetch de /api/sites (o hook que "sumiu").
        // O balde `all` não conta — é bucket, não persona (Fase 12).
        const siteIndex = computed(() => {
            const idx = new Map();
            for (const p of store.personas) {
                if (p.id === "all") continue;
                for (const id of p.site_ids || []) {
                    const entry = idx.get(id) || { count: 0, names: [] };
                    entry.count += 1;
                    entry.names.push(p.name);
                    idx.set(id, entry);
                }
            }
            return idx;
        });

        function siteInfo(appId) {
            return siteIndex.value.get(appId) || { count: 0, names: [] };
        }

        watch(() => store.editingPersona, (p) => {
            if (p) localSiteIds.value = [...(p.site_ids || [])];
        }, { immediate: true });

        watch(() => store.currentMode, (m) => {
            if (m === "edit" && store.editingPersona) {
                localSiteIds.value = [...(store.editingPersona.site_ids || [])];
            }
        });

        function toggleSite(appId) {
            const idx = localSiteIds.value.indexOf(appId);
            if (idx >= 0) localSiteIds.value.splice(idx, 1);
            else localSiteIds.value.push(appId);
        }

        function save() {
            if (!store.editingPersona) return;
            store.savePersonaSites(store.editingPersona.id, localSiteIds.value);
        }

        function isSelected(appId) {
            return localSiteIds.value.includes(appId);
        }

        return { store, localSiteIds, toggleSite, save, isSelected, cleanUrl, siteInfo };
    },
    template: `
      <div class="d-flex flex-column h-100">
        <!-- Header -->
        <div class="d-flex justify-content-between align-items-center px-3 py-2 border-bottom" style="flex-shrink:0;">
          <h5 class="mb-0">
            <span v-if="store.currentMode === 'edit' && store.editingPersona">
              {{ store.editingPersona.name }}
              <span class="badge bg-warning text-dark ms-2">EDITANDO</span>
            </span>
            <span v-else-if="store.activePersona">
              {{ store.activePersona.name }}
              <span v-if="!store.activePersona.enabled" class="badge bg-secondary ms-2">INATIVA</span>
            </span>
            <span v-else>Selecione uma persona</span>
          </h5>
          <button v-if="store.currentMode === 'edit'" class="btn btn-sm btn-success" @click="save">
            <i class="bi bi-check-lg me-1"></i> Salvar e Sair
          </button>
        </div>

        <!-- Content -->
        <div class="flex-grow-1 overflow-auto p-3" style="min-height:0;">
          <!-- Edit mode: checkboxes -->
          <template v-if="store.currentMode === 'edit' && store.sortedSitesForEdit.length">
            <div v-for="site in store.sortedSitesForEdit" :key="site.app_id" class="form-check mb-2">
              <input class="form-check-input" type="checkbox"
                     :id="'edit-' + site.app_id"
                     :checked="isSelected(site.app_id)"
                     @change="toggleSite(site.app_id)">
              <label class="form-check-label d-flex justify-content-between w-100" :for="'edit-' + site.app_id">
                <span>{{ site.name || cleanUrl(site.url) }}</span>
                <small class="text-secondary">{{ cleanUrl(site.url) }}</small>
              </label>
            </div>
          </template>

          <!-- Runtime mode: site list -->
          <template v-else-if="store.sitesForActivePersona.length">
            <div v-for="site in store.sitesForActivePersona" :key="site.app_id" class="app-row">
              <i class="bi bi-check-circle-fill text-success"></i>
              <span class="app-name">{{ site.name || cleanUrl(site.url) }}</span>
              <span class="app-url">{{ cleanUrl(site.url) }}</span>
                <span v-if="!siteInfo(site.app_id).count" class="badge bg-warning text-dark ms-auto"
                      style="font-size:0.65rem; cursor:help;"
                      title="Ainda não vinculado a nenhuma persona (só no balde All)">
                  sem persona
                </span>
                <span v-else class="badge bg-secondary ms-auto"
                      style="font-size:0.65rem; cursor:help;"
                      :title="siteInfo(site.app_id).names.join(', ')">
                  {{ siteInfo(site.app_id).count }} {{ siteInfo(site.app_id).count === 1 ? "persona" : "personas" }}
                </span>

            </div>
          </template>

          <!-- Empty state -->
          <div v-else class="text-center text-secondary py-5">
            <i class="bi bi-info-circle display-4 d-block mb-3"></i>
            <template v-if="store.activePersonaId">
              Nenhum site nesta persona.
            </template>
            <template v-else>
              Selecione uma persona para ver seus sites.
            </template>
          </div>
        </div>
      </div>
    `,
};
