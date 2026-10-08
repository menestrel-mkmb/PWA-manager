// Aba Add-ons: ciclo de vida do storage.local do add-on (uBlock) —
// captura do envelope no perfil de referência + import em lote nos perfis
// alvos (backup raw automático, verify e rollback; docs/addon-tab.md).
// Sem seleção = catálogo de cards; clique = detalhe (Etapa 8,
// docs/scripts-tab-enhanced-v2.md); dropdown no detalhe = seletor secundário.
// Estados: never | exported | exported (partial) | verified | failed | rolled-back.
import { computed, onMounted, ref, watch } from "vue";
import { useDashboardStore } from "../stores/dashboard.js";
import { useDialogStore } from "../stores/dialog.js";

const STATUS_LABEL = {
    never: "sem ciclo",
    exported: "exportado",
    "exported (partial)": "exportado (parcial)",
    verified: "verificado",
    failed: "falha",
    "rolled-back": "restaurado",
};

const STATUS_BADGE = {
    verified: "bg-success",
    exported: "bg-info text-dark",
    "exported (partial)": "bg-info text-dark",
    failed: "bg-danger",
    "rolled-back": "bg-secondary",
    never: "bg-secondary",
};

export default {
    name: "AddonsView",
    setup() {
        const store = useDashboardStore();
        const dialog = useDialogStore();
        const selected = ref([]);
        const importInput = ref(null);
        const importedEnvelope = ref(null); // JSON carregado por arquivo

        // Etapa 8 (docs/scripts-tab-enhanced-v2.md): seleção vive na store
        // (espelho de selectedScriptId); sem seleção ⇒ null ⇒ catálogo de cards
        // (sem mais o fallback para addonsList[0]).
        const item = computed(
            () => store.addonsList.find(a => a.addon_id === store.selectedAddonId)
                || null
        );
        const profiles = computed(() => item.value?.profiles || []);
        const running = computed(() => store.activity.running);
        const captureSummary = computed(() =>
            store.addonCapture
                ? `${Object.keys(store.addonCapture.keys || {}).length} chave(s)`
                : null
        );
        const captureIsPartial = computed(() =>
            (store.addonCapture?.skipped || []).length > 0
        );
        // alvos elegíveis: addon instalado, perfil no disco e fechado
        const eligible = computed(() =>
            profiles.value.filter(p => p.installed && !p.in_use && !p.archived)
        );
        const inUseProfiles = computed(
            () => profiles.value.filter(p => p.installed && p.in_use)
        );
        const allSelected = computed({
            get: () =>
                eligible.value.length > 0 &&
                eligible.value.every(p => selected.value.includes(p.profile_id)),
            set: v => {
                selected.value = v ? eligible.value.map(p => p.profile_id) : [];
            },
        });

        // card do catálogo e dropdown do detalhe compartilham o handler;
        // id órfão é limpo pela store em loadAddons()
        function selectAddon(id) {
            store.selectedAddonId = id;
        }

        function closeDetail() {
            store.closeAddonDetail();
        }

        // troca de add-on (ou seleção sumindo) ⇒ zera checkboxes + envelope
        watch(() => store.selectedAddonId, () => {
            selected.value = [];
            importedEnvelope.value = null;
        });

        async function capture() {
            const r = await store.captureAddon(
                item.value.addon_id,
                item.value.profiles.find(p => p.installed)?.profile_id || null
            );
            if (r) importedEnvelope.value = null;
        }

        function pickImport() {
            importInput.value?.click();
        }

        function onImportFile(ev) {
            const file = ev.target.files && ev.target.files[0];
            ev.target.value = "";
            if (!file) return;
            const reader = new FileReader();
            reader.onload = async () => {
                let data;
                try {
                    data = JSON.parse(String(reader.result));
                } catch {
                    await dialog.alert("Arquivo JSON inválido.");
                    return;
                }
                if (!data || data.format !== "pwm-addon-storage" || !data.keys) {
                    await dialog.alert(
                        "Arquivo não parece um envelope de add-on (falta 'keys').",
                    );
                    return;
                }
                importedEnvelope.value = data;
                addLogEnvelope(data);
            };
            reader.onerror = () => dialog.alert("Falha ao ler o arquivo.");
            reader.readAsText(file);
        }

        function addLogEnvelope(env) {
            const n = Object.keys(env.keys || {}).length;
            const s = (env.skipped || []).length;
            store.addLog(
                `Envelope carregado: ${n} chave(s), ${s} de cache ignorada(s)` +
                ` (perfil de origem: ${env.source_profile || "desconhecido"}).`,
            );
        }

        async function applyToSelected() {
            if (!selected.value.length) return;
            const usingImported = !!importedEnvelope.value;
            const env = usingImported ? importedEnvelope.value : store.addonCapture;
            if (!env) {
                await dialog.alert(
                    "Capture a config de um perfil de referência ou carregue um" +
                    " envelope JSON antes de importar.",
                );
                return;
            }
            const ok = await dialog.confirm(
                `Importar a config do addon em ${selected.value.length} perfil(ns)? ` +
                "Sobrescreve a config atual (com backup automático do store;" +
                " divergência na re-leitura ⇒ rollback).",
            );
            if (!ok) return;
            const r = await store.applyAddons(item.value.addon_id, [...selected.value], {
                envelope: usingImported ? env : undefined,
                sourceProfile: usingImported ? undefined : env?.source_profile,
            });
            if (r && r.applied.length) selected.value = [];
        }

        async function doVerify(p) {
            await store.verifyAddon(item.value.addon_id, p.profile_id);
        }

        async function doRollback(p) {
            const ts = p.backups.length ? p.backups[p.backups.length - 1] : null;
            const label = ts ? `o backup de ${ts}` : "o backup mais recente";
            const ok = await dialog.confirm(
                `Restaurar ${label} do store do addon em '${profileLabel(p)}'? ` +
                "O store volta byte a byte ao estado do backup.",
            );
            if (!ok) return;
            await store.rollbackAddon(item.value.addon_id, p.profile_id, ts);
        }

        function profileLabel(p) {
            return p.site_name || p.profile_id;
        }

        // linha de resumo do card no catálogo (Etapa 8)
        function cardSummary(a) {
            const list = a.profiles || [];
            const installed = list.filter(p => p.installed).length;
            const inUse = list.filter(p => p.installed && p.in_use).length;
            let s = `${installed} de ${list.length} instalado(s)`;
            if (inUse) s += ` · ${inUse} em uso`;
            return s;
        }

        function badgeFor(p) {
            return STATUS_BADGE[p.state] || "bg-secondary";
        }

        function labelFor(p) {
            if (p.in_use) return "em uso";
            if (p.archived) return "cifrado";
            if (p.reason === "em uso" || p.reason === "criptografado") {
                return p.reason === "em uso" ? "em uso" : "cifrado";
            }
            return STATUS_LABEL[p.state] || p.state;
        }

        onMounted(() => {
            // fria ou com seleção persistida ⇒ recarrega (espelho de ScriptsView)
            if (!store.addonsList.length || store.selectedAddonId) {
                store.loadAddons();
            }
        });

        return {
            store, dialog, selected, importInput, importedEnvelope,
            item, profiles, running, captureSummary, captureIsPartial,
            eligible, inUseProfiles, allSelected,
            selectAddon, closeDetail, cardSummary, capture, pickImport,
            onImportFile, applyToSelected, doVerify, doRollback,
            profileLabel, badgeFor, labelFor,
            STATUS_LABEL, STATUS_BADGE,
        };
    },
    template: `
    <div class="d-flex flex-column h-100">
      <input type="file" accept=".json,application/json" ref="importInput"
             style="display:none;"
             @change="onImportFile" />

      <!-- ============================================================ Vazio -->
      <div v-if="!store.addonsList.length"
           class="text-center text-secondary py-5 m-auto">
        <i class="bi bi-puzzle display-4 d-block mb-3"></i>
        Nenhum add-on com storage encontrado nos perfis.
      </div>

      <!-- ==================================================== Grid de cards -->
      <template v-else-if="!item">
        <div class="px-3 pt-2 border-bottom flex-shrink-0">
          <div class="d-flex align-items-center justify-content-between gap-2 flex-wrap mb-2">
            <span class="small text-secondary">
              <i class="bi bi-puzzle me-1"></i>
              {{ store.addonsList.length }} add-on(s)
            </span>
          </div>
        </div>

        <div class="flex-grow-1 overflow-auto p-3" style="min-height:0;">
          <div class="row row-cols-1 row-cols-md-2 row-cols-xl-3 g-3">
            <div class="col" v-for="a in store.addonsList" :key="a.addon_id">
              <button type="button"
                      class="card addon-card h-100 text-start w-100"
                      :title="a.addon_name"
                      @click="selectAddon(a.addon_id)">
                <div class="card-body">
                  <div class="d-flex justify-content-between align-items-start gap-2">
                    <h6 class="card-title mb-1 text-truncate">{{ a.addon_name }}</h6>
                    <span class="badge bg-secondary flex-shrink-0">
                      {{ a.profiles.length }}
                    </span>
                  </div>
                  <p class="card-text small text-secondary addon-desc mb-0">
                    {{ cardSummary(a) }}
                  </p>
                </div>
              </button>
            </div>
          </div>
        </div>
      </template>

      <!-- ========================================================== Detalhe -->
      <template v-else>
        <div class="px-3 pt-2 border-bottom flex-shrink-0">
          <div class="d-flex align-items-center justify-content-between gap-2 flex-wrap mb-1">
            <div class="d-flex align-items-center gap-2 min-w-0">
              <button class="btn btn-sm btn-outline-secondary flex-shrink-0"
                      :disabled="running" @click="closeDetail">
                <i class="bi bi-arrow-left me-1"></i>Voltar
              </button>
              <!-- seletor secundário: a via principal é o catálogo de cards -->
              <select v-if="store.addonsList.length > 1"
                      class="form-select form-select-sm" style="width:auto;"
                      :value="item.addon_id" @change="selectAddon($event.target.value)">
                <option v-for="a in store.addonsList" :key="a.addon_id" :value="a.addon_id">
                  {{ a.addon_name }}
                </option>
              </select>
              <span v-else class="small fw-semibold text-truncate">
                <i class="bi bi-puzzle me-1"></i>{{ item.addon_name }}
              </span>
            </div>
            <div class="d-flex gap-2 flex-wrap">
              <button class="btn btn-sm btn-outline-primary"
                      :disabled="running" @click="capture">
                <i class="bi bi-camera me-1"></i>Capturar config
              </button>
              <button class="btn btn-sm btn-outline-success"
                      :disabled="running || !store.addonCapture"
                      @click="store.downloadAddonEnvelope()">
                <i class="bi bi-download me-1"></i>Baixar JSON
              </button>
              <button class="btn btn-sm btn-outline-secondary"
                      :disabled="running" @click="pickImport">
                <i class="bi bi-upload me-1"></i>Carregar JSON
              </button>
            </div>
          </div>
          <div v-if="captureSummary || importedEnvelope" class="small text-secondary mb-2">
            <span v-if="importedEnvelope">
              <i class="bi bi-file-earmark-check me-1"></i>
              envelope carregado por arquivo (perfil de origem:
              {{ importedEnvelope.source_profile || "desconhecido" }})
            </span>
            <span v-else>
              <i class="bi bi-camera me-1"></i>captura atual:
              {{ captureSummary }}
              <span v-if="captureIsPartial" class="text-warning">
                (cache ignorada — o addon recompila)
              </span>
            </span>
          </div>
        </div>

        <div class="flex-grow-1 overflow-auto p-3" style="min-height:0;">
          <!-- Grid de alvos -->
          <div class="d-flex align-items-center justify-content-between gap-2 flex-wrap mb-2">
            <label class="small mb-0 text-secondary">
              <input type="checkbox" v-model="allSelected"
                     :disabled="running || !eligible.length" />
              Selecionar todos ({{ eligible.length }})
            </label>
            <button class="btn btn-sm btn-primary"
                    :disabled="running || !selected.length" @click="applyToSelected">
              Importar nos selecionados ({{ selected.length }})
            </button>
          </div>

          <div v-if="inUseProfiles.length" class="alert alert-warning py-2 small mb-2">
            <i class="bi bi-exclamation-triangle-fill me-1"></i>
            {{ inUseProfiles.length }} perfil(ns) estão em uso e serão pulados.
            Feche o PWA e tente novamente.
          </div>

          <div v-if="!profiles.length" class="text-center text-secondary py-5">
            Nenhum perfil com este add-on.
          </div>
          <div v-for="p in profiles" :key="p.profile_id" class="app-row">
            <input type="checkbox" :value="p.profile_id" v-model="selected"
                   :disabled="running || !p.installed || p.in_use || p.archived" />
            <span class="app-name" :title="p.profile_id">{{ profileLabel(p) }}</span>
            <span class="badge" :class="badgeFor(p)"
                  style="font-size:0.65rem;">{{ labelFor(p) }}</span>
            <span class="ms-auto d-flex gap-2">
              <button class="btn btn-sm btn-outline-primary"
                      :disabled="running || p.archived" @click="doVerify(p)">
                <i class="bi bi-check2-circle me-1"></i>Verify
              </button>
              <button class="btn btn-sm btn-outline-warning"
                      :disabled="running || !p.backups.length || p.archived"
                      @click="doRollback(p)">
                <i class="bi bi-arrow-counterclockwise me-1"></i>Rollback
              </button>
            </span>
            <details v-if="p.reason || (p.backups && p.backups.length)"
                     class="small text-secondary w-100">
              <summary>detalhes</summary>
              <div v-if="p.reason">motivo: {{ p.reason }}</div>
              <div>backups: {{ (p.backups || []).join(", ") || "nenhum" }}</div>
              <div v-if="p.updated_at">atualizado em {{ p.updated_at }}</div>
            </details>
          </div>
        </div>
      </template>
    </div>
  `,
};
