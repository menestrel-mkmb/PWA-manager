// Catálogo de personas (docs/plans/normalize-ui.md, D3/D4/D9): página inicial
// da seção — toggles "Cifra ao sair" e "Instalação/Normal" + botão Novo no
// header, separador, e a zona dinâmica (balde All destacado + personas A→z,
// cada uma com checkbox de ativar/desativar — D1). Clique no card entra na
// página interna da persona. Ações de backup (docs/plans/personas-backup.md):
// dropdown "Exportar" (Vue puro — o bootstrap.bundle JS não está carregado,
// só o CSS) + "Importar" com file input escondido.
import { computed, onMounted, onUnmounted, ref } from "vue";
import { useDashboardStore } from "../stores/dashboard.js";
import { useDialogStore } from "../stores/dialog.js";
import { t } from "../lib/i18n.js";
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

        // --- backup portátil ------------------------------------------------
        const showExportMenu = ref(false);
        const fileInput = ref(null);

        function toggleExportMenu() {
            showExportMenu.value = !showExportMenu.value;
        }
        function closeExportMenu() {
            showExportMenu.value = false;
        }
        function exportPersonas(includeProfiles) {
            closeExportMenu();
            store.exportPersonas(includeProfiles);
        }
        function pickImportFile() {
            closeExportMenu();
            fileInput.value?.click();
        }
        async function onImportFile(e) {
            const input = e.target;
            const file = input.files?.[0];
            if (!file) return;
            try {
                const payload = JSON.parse(await file.text());
                await store.importPersonas(payload);
            } catch (err) {
                await dialog.alert(
                    t("personas.importInvalid", { error: err.message }),
                    { title: t("personas.importDialogTitle") },
                );
            } finally {
                input.value = "";
            }
        }

        onMounted(() => document.addEventListener("click", closeExportMenu));
        onUnmounted(() => document.removeEventListener("click", closeExportMenu));

        return {
            store, all, items, create, open, siteCount,
            showExportMenu, fileInput,
            toggleExportMenu, exportPersonas, pickImportFile, onImportFile, t,
        };
    },
    template: `
      <CatalogView :title="t('personas.catalogTitle')" icon="bi-people-fill"
                   :count="store.personas.length"
                   :empty="!store.personas.length"
                   empty-icon="bi-people"
                   :empty-text="t('personas.empty')">
        <template #tools>
          <LockOnLogoutToggle />
          <InstallModeToggle />
        </template>

        <template #actions>
          <button class="btn btn-sm btn-primary" @click="create">
            <i class="bi bi-plus-lg me-1"></i>{{ t("personas.new") }}
          </button>
          <div class="dropdown" @click.stop>
            <button class="btn btn-sm btn-outline-secondary dropdown-toggle"
                    :class="{ show: showExportMenu }"
                    type="button" @click="toggleExportMenu">
              <i class="bi bi-upload me-1"></i>{{ t("personas.export") }}
            </button>
            <div class="dropdown-menu dropdown-menu-end"
                 :class="{ show: showExportMenu }">
              <button class="dropdown-item" type="button"
                      @click="exportPersonas(false)">
                <i class="bi bi-upload me-1"></i>{{ t("personas.exportOnly") }}
              </button>
              <button class="dropdown-item" type="button"
                      @click="exportPersonas(true)">
                <i class="bi bi-upload me-1"></i>{{ t("personas.exportFull") }}
              </button>
            </div>
          </div>
          <button class="btn btn-sm btn-outline-secondary" type="button"
                  :title="t('personas.importTitle')"
                  @click="pickImportFile">
            <i class="bi bi-download me-1"></i>{{ t("personas.import") }}
          </button>
          <input ref="fileInput" type="file" accept="application/json,.json"
                 style="display: none" @change="onImportFile" />
        </template>

        <template #empty>
          <button class="btn btn-sm btn-primary" @click="create">
            <i class="bi bi-plus-lg me-1"></i>{{ t("personas.createFirst") }}
          </button>
        </template>

        <div class="row row-cols-1 row-cols-md-2 row-cols-xl-3 g-3 persona-grid">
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
                    <label class="card-check-hit" :title="t('personas.allTitle')"
                           @click.stop>
                      <input class="form-check-input" type="checkbox"
                             :checked="all.enabled"
                             :aria-label="t('personas.allTitle')"
                             @click.stop @change="store.togglePersona(all.id)" />
                    </label>
                  </div>
                </div>
                <p class="card-text small text-secondary mb-0">
                  {{ t("personas.allDescription") }}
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
