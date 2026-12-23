// Página interna da persona (docs/plans/normalize-ui.md, D1/D2/D7/D8):
// runtime = instalados da persona + ações no header (ativar/desativar,
// renomear, editar, excluir); edição = seções "Na persona" / "Fora da
// persona" com botões remover/adicionar operando no BUFFER LOCAL — persiste
// só no "Salvar e Sair" (D2).
import { computed, ref, watch } from "vue";
import { isVirtualPersona, useDashboardStore } from "../stores/dashboard.js";
import { useDialogStore } from "../stores/dialog.js";
import { useDetailContext } from "../lib/detailContext.js";
import { t } from "../lib/i18n.js";

function cleanUrl(url) {
    try { return new URL(url).hostname.replace(/^www\./, ""); }
    catch { return url; }
}

function byName(a, b) {
    return (a.name || "").localeCompare(b.name || "");
}

export default {
    name: "AppChecklist",
    setup() {
        const store = useDashboardStore();
        const dialog = useDialogStore();
        const localSiteIds = ref([]);

        // Índice REATIVO app_id -> {count, names} derivado de store.personas:
        // a tag de contagem passa a acompanhar criar/excluir/salvar personas
        // sem depender de um refetch de /api/sites (o hook que "sumiu").
        // As visões derivadas `all`/`unassigned` não contam como persona.
        const siteIndex = computed(() => {
            const idx = new Map();
            for (const p of store.personas) {
                if (isVirtualPersona(p.id)) continue;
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

        // Persona exibida no header: em edição é a que está sendo editada
        const current = computed(() =>
            store.currentMode === "edit"
                ? store.editingPersona
                : store.activePersona
        );
        const isVirtual = computed(() => isVirtualPersona(current.value?.id));

        function viewLabel(p) {
            if (p.id === "all") return t("personas.all");
            if (p.id === "unassigned") return t("personas.unassigned");
            return p.name;
        }

        function viewDescription(p) {
            if (p.id === "all") return t("personas.allDescription");
            if (p.id === "unassigned") return t("personas.unassignedDescription");
            return p.enabled ? t("personas.active") : t("personas.inactive");
        }

        const currentLabel = computed(() => (
            current.value ? viewLabel(current.value) : t("appChecklist.selectPersona")
        ));

        watch(() => store.editingPersona, (p) => {
            if (p) localSiteIds.value = [...(p.site_ids || [])];
        }, { immediate: true });

        watch(() => store.currentMode, (m) => {
            if (m === "edit" && store.editingPersona) {
                localSiteIds.value = [...(store.editingPersona.site_ids || [])];
            }
        });

        // Seções da edição (D8): A→z, derivadas do buffer local
        const inPersona = computed(() =>
            store.sites
                .filter(s => localSiteIds.value.includes(s.app_id))
                .sort(byName)
        );
        const outPersona = computed(() =>
            store.sites
                .filter(s => !localSiteIds.value.includes(s.app_id))
                .sort(byName)
        );

        function addSite(appId) {
            if (!localSiteIds.value.includes(appId)) {
                localSiteIds.value = [...localSiteIds.value, appId];
            }
        }

        function removeSite(appId) {
            localSiteIds.value = localSiteIds.value.filter(x => x !== appId);
        }

        function save() {
            if (!store.editingPersona) return;
            store.savePersonaSites(store.editingPersona.id, localSiteIds.value);
        }

        function cancel() {
            store.exitEditMode();
        }

        async function renameCurrent() {
            const p = current.value;
            if (!p || isVirtualPersona(p.id)) return;
            const name = await dialog.prompt(t("appChecklist.renamePrompt"), {
                title: t("appChecklist.renameTitle"),
                value: p.name,
            });
            if (name && name.trim()) store.renamePersona(p.id, name.trim());
        }

        const detail = computed(() => {
            if (store.personaPage !== "lista" || !current.value) return null;
            const editing = store.currentMode === "edit";
            if (editing) {
                return {
                    title: currentLabel.value,
                    description: "",
                    onBack: cancel,
                    actions: [],
                    edit: { active: true, onCancel: cancel, onSave: save },
                };
            }
            const actions = [];
            if (!isVirtual.value) {
                actions.push({
                    id: "rename",
                    label: t("appChecklist.rename"),
                    icon: "pwm-icon-rename",
                    onClick: renameCurrent,
                });
                actions.push({
                    id: "edit",
                    label: t("appChecklist.editSites"),
                    icon: "bi-pencil-square",
                    onClick: () => store.enterEditMode(current.value.id),
                });
                actions.push({
                    id: "delete",
                    label: t("appChecklist.delete"),
                    icon: "bi-trash",
                    danger: true,
                    onClick: () => store.deletePersona(current.value.id),
                });
            }
            return {
                title: currentLabel.value,
                description: viewDescription(current.value),
                onBack: () => store.selectPersonaCatalog(),
                actions,
                edit: { active: false },
            };
        });
        useDetailContext(() => detail.value);

        return {
            store, localSiteIds, current, currentLabel, isVirtual,
            inPersona, outPersona, addSite, removeSite,
            save, cancel, renameCurrent, cleanUrl, siteInfo, t,
        };
    },
    template: `
      <div class="d-flex flex-column h-100">
        <!-- Header: nome + ativar/desativar + ações (D1/D7) -->
        <div class="detail-header px-3 py-2 border-bottom flex-shrink-0">
          <div class="detail-header-row">
            <div class="detail-header-left">
              <div class="detail-header-main">
                <h5 class="detail-title">
                  <template v-if="store.currentMode === 'edit' && current">
                    {{ currentLabel }}
                    <span class="badge bg-warning text-dark ms-2">{{ t("appChecklist.editing") }}</span>
                  </template>
                  <template v-else-if="current">
                    {{ currentLabel }}
                    <span v-if="!current.enabled" class="badge bg-secondary ms-2">{{ t("appChecklist.inactive") }}</span>
                  </template>
                  <template v-else>{{ t("appChecklist.selectPersona") }}</template>
                </h5>
              </div>

              <!-- D1: ativar/desativar também dentro da página -->
              <div v-if="store.currentMode === 'runtime' && current && !isVirtual"
                   class="form-check form-switch text-white mb-0 flex-shrink-0">
                <input class="form-check-input" type="checkbox" role="switch"
                       id="personaActiveSwitch"
                       :checked="current.enabled"
                       @change="store.togglePersona(current.id)">
                <label class="form-check-label small" for="personaActiveSwitch">
                  {{ current.enabled ? t("personas.active") : t("personas.inactive") }}
                </label>
              </div>
            </div>

            <div class="detail-header-actions">
              <template v-if="store.currentMode === 'edit'">
                <button class="btn btn-sm btn-outline-secondary" @click="cancel">
                  <i class="bi bi-x-lg me-1"></i>{{ t("common.cancel") }}
                </button>
                <button class="btn btn-sm btn-success" @click="save">
                  <i class="bi bi-check-lg me-1"></i>{{ t("common.save") }} &amp; {{ t("common.back") }}
                </button>
              </template>
              <template v-else-if="current && !isVirtual">
                <button class="btn btn-sm btn-outline-secondary"
                        :title="t('appChecklist.rename')" @click="renameCurrent">
                  <i class="bi pwm-icon-rename"></i>
                </button>
                <button class="btn btn-sm btn-outline-primary"
                        :title="t('appChecklist.editSites')" @click="store.enterEditMode(current.id)">
                  <i class="bi bi-pencil-square"></i>
                </button>
                <button class="btn btn-sm btn-outline-danger"
                        :title="t('appChecklist.delete')" @click="store.deletePersona(current.id)">
                  <i class="bi bi-trash"></i>
                </button>
              </template>
            </div>
          </div>
        </div>

        <!-- Content -->
        <div class="flex-grow-1 overflow-auto p-3" style="min-height:0;">
          <div class="detail-compact-heading">
            <h1 class="h5 mb-1">
              {{ currentLabel }}
              <span v-if="store.currentMode === 'edit'" class="badge bg-warning text-dark ms-1">
                {{ t("appChecklist.editing") }}
              </span>
              <span v-else-if="current && !current.enabled" class="badge bg-secondary ms-1">
                {{ t("appChecklist.inactive") }}
              </span>
            </h1>
            <div v-if="store.currentMode === 'runtime' && current && !isVirtual"
                 class="form-check form-switch text-white mb-1">
              <input class="form-check-input" type="checkbox" role="switch"
                     id="personaActiveSwitchCompact"
                     :checked="current.enabled"
                     @change="store.togglePersona(current.id)">
              <label class="form-check-label small" for="personaActiveSwitchCompact">
                {{ current.enabled ? t("personas.active") : t("personas.inactive") }}
              </label>
            </div>
          </div>
          <!-- Edição (D8): buffer local, seções A→z com botões explícitos -->
          <template v-if="store.currentMode === 'edit'">
            <div class="mb-4">
              <div class="d-flex align-items-center gap-2 mb-1">
                <h6 class="mb-0">{{ t("appChecklist.inPersona") }}</h6>
                <span class="badge bg-primary">{{ inPersona.length }}</span>
              </div>
              <div v-for="site in inPersona" :key="site.app_id" class="app-row">
                <i class="bi bi-check-circle-fill text-success"></i>
                <span class="app-name">{{ site.name || cleanUrl(site.url) }}</span>
                <span class="app-url">{{ cleanUrl(site.url) }}</span>
                <button class="btn btn-sm btn-outline-danger ms-auto"
                        @click="removeSite(site.app_id)">
                  <i class="bi bi-dash-lg me-1"></i>{{ t("appChecklist.removeFromPersona") }}
                </button>
              </div>
              <div v-if="!inPersona.length" class="text-secondary py-2">
                <small>{{ t("appChecklist.noneInPersona") }}</small>
              </div>
            </div>

            <div>
              <div class="d-flex align-items-center gap-2 mb-1">
                <h6 class="mb-0">{{ t("appChecklist.outPersona") }}</h6>
                <span class="badge bg-secondary">{{ outPersona.length }}</span>
              </div>
              <div v-for="site in outPersona" :key="site.app_id" class="app-row">
                <i class="bi bi-circle text-secondary"></i>
                <span class="app-name">{{ site.name || cleanUrl(site.url) }}</span>
                <span class="app-url">{{ cleanUrl(site.url) }}</span>
                <button class="btn btn-sm btn-outline-success ms-auto"
                        @click="addSite(site.app_id)">
                  <i class="bi bi-plus-lg me-1"></i>{{ t("appChecklist.addToPersona") }}
                </button>
              </div>
              <div v-if="!outPersona.length" class="text-secondary py-2">
                <small>{{ t("appChecklist.allAssigned") }}</small>
              </div>
            </div>
          </template>

          <!-- Runtime: instalados da persona -->
          <template v-else-if="store.sitesForActivePersona.length">
            <div v-for="site in store.sitesForActivePersona" :key="site.app_id" class="app-row">
              <i class="bi bi-check-circle-fill text-success"></i>
              <span class="app-name">{{ site.name || cleanUrl(site.url) }}</span>
              <span class="app-url">{{ cleanUrl(site.url) }}</span>
                <span v-if="!siteInfo(site.app_id).count" class="badge bg-warning text-dark ms-auto"
                      style="font-size:0.65rem; cursor:help;"
                      :title="t('appChecklist.unlinkedTitle')">
                  {{ t("appChecklist.noPersona") }}
                </span>
                <span v-else class="badge bg-secondary ms-auto"
                      style="font-size:0.65rem; cursor:help;"
                      :title="siteInfo(site.app_id).names.join(', ')">
                  {{ siteInfo(site.app_id).count === 1
                      ? t("appChecklist.personaCount", { count: siteInfo(site.app_id).count })
                      : t("appChecklist.personaCountPlural", { count: siteInfo(site.app_id).count }) }}
                </span>

            </div>
          </template>

          <!-- Empty state -->
          <div v-else class="text-center text-secondary py-5">
            <i class="bi bi-info-circle display-4 d-block mb-3"></i>
            <template v-if="store.activePersonaId">
              {{ t("appChecklist.noSites") }}
            </template>
            <template v-else>
              {{ t("appChecklist.selectPrompt") }}
            </template>
          </div>
        </div>
      </div>
    `,
};
