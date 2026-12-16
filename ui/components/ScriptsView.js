// Aba Scripts: prefs declarativas (user.js) aplicadas em lote nos perfis
// reais dos sites + linha fixa do template (docs/scripts-tab.md, decisão D1).
// Status vem do disco (D4): applied | missing | divergent | indisponível.
// v1.1 (docs/scripts-tab-enhanced.md): grade de cards → detalhe (voltar),
// export/import JSON da lista (E1–E5; UI importa sempre em merge).
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { useDashboardStore } from "../stores/dashboard.js";
import { useDialogStore } from "../stores/dialog.js";
import { useDetailContext } from "../lib/detailContext.js";
import { t } from "../lib/i18n.js";
import CatalogView from "./CatalogView.js";

const UNAVAILABLE_LABEL = {
    encrypted: "scripts.reason.encrypted",
    "profile missing": "scripts.reason.missingProfile",
    "no profile": "scripts.reason.noProfile",
    "no template": "scripts.reason.noTemplate",
};

const STATUS_LABEL = {
    applied: "scripts.status.applied",
    missing: "scripts.status.missing",
    divergent: "scripts.status.divergent",
};

function toRow(p) {
    const isBool = typeof p.value === "boolean";
    const isInt = typeof p.value === "number";
    return {
        key: p.key,
        type: isBool ? "boolean" : isInt ? "integer" : "text",
        raw: String(p.value),
    };
}

export default {
    name: "ScriptsView",
    components: { CatalogView },
    setup() {
        const store = useDashboardStore();
        const dialog = useDialogStore();
        const selected = ref([]);
        const modal = ref(null); // {mode, id?, title, description, rows}
        const importInput = ref(null);
        const viewportHeight = ref(0);

        const current = computed(
            () => store.scripts.find(s => s.id === store.selectedScriptId) || null
        );
        const items = computed(() => store.scriptStatus?.items || []);
        const template = computed(() => store.scriptStatus?.template || null);
        const selectable = computed(
            () => items.value.filter(i => i.status !== "unavailable")
        );
        const allSelected = computed({
            get: () =>
                selectable.value.length > 0 &&
                selectable.value.every(i => selected.value.includes(i.app_id)),
            set: v => {
                selected.value = v ? selectable.value.map(i => i.app_id) : [];
            },
        });
        const inUseItems = computed(
            () => items.value.filter(i => i.in_use)
        );
        // B2 do v2: seleção com ≥1 site que já tem outra config (divergente)
        const conflictSelected = computed(() =>
            items.value.some(
                i => i.status === "divergent" && selected.value.includes(i.app_id)
            )
        );
        const running = computed(() => store.activity.running);

        watch(() => store.selectedScriptId, () => { selected.value = []; });

        // card da grade e item do menu lateral compartilham a MESMA ref
        // (docs/sidebar-reimagined.md, §5.2): o contêiner só atualiza
        function select(id) {
            store.selectScript(id);
        }

        function closeDetail() {
            store.closeScriptDetail();
        }

        function badgeFor(it) {
            switch (it.status) {
                case "applied": return "bg-success";
                case "divergent": return "bg-warning text-dark";
                case "missing": return "bg-secondary";
                default:
                    if (it.reason === "encrypted") return "bg-dark";
                    return "bg-secondary";
            }
        }

        function labelFor(it) {
            if (it.status !== "unavailable") {
                return STATUS_LABEL[it.status] ? t(STATUS_LABEL[it.status]) : it.status;
            }
            return UNAVAILABLE_LABEL[it.reason]
                ? t(UNAVAILABLE_LABEL[it.reason])
                : it.reason || t("scripts.reason.unavailable");
        }

        function templateLabel() {
            const item = template.value;
            if (!item) return "…";
            if (item.status === "unavailable") {
                return UNAVAILABLE_LABEL[item.reason]
                    ? t(UNAVAILABLE_LABEL[item.reason])
                    : item.reason || t("scripts.reason.unavailable");
            }
            return STATUS_LABEL[item.status] ? t(STATUS_LABEL[item.status]) : item.status;
        }

        function templateBadge() {
            const item = template.value;
            if (!item) return "bg-secondary";
            if (item.status === "applied") return "bg-success";
            if (item.status === "divergent") return "bg-warning text-dark";
            if (item.status === "unavailable") return "bg-dark";
            return "bg-secondary";
        }

        // ------------------------------------------------------------------ CRUD

        function openCreate() {
            modal.value = {
                mode: "create",
                title: "",
                description: "",
                rows: [{ key: "", type: "text", raw: "" }],
            };
        }

        function openEdit() {
            if (!current.value) return;
            modal.value = {
                mode: "edit",
                id: current.value.id,
                title: current.value.title,
                description: current.value.description || "",
                rows: current.value.prefs.map(toRow),
            };
        }

        function addRow() {
            modal.value.rows.push({ key: "", type: "text", raw: "" });
        }

        function removeRow(i) {
            modal.value.rows.splice(i, 1);
            if (!modal.value.rows.length) addRow();
        }

        function setBool(row, ev) {
            row.raw = ev.target.checked ? "true" : "false";
        }

        function buildPrefs() {
            const prefs = [];
            for (let i = 0; i < modal.value.rows.length; i++) {
                const r = modal.value.rows[i];
                const key = (r.key || "").trim();
                const hasValue = (r.raw || "").length > 0;
                if (!key && !hasValue) continue; // linha vazia: ignora
                if (!key) {
                    return { error: t("scripts.validate.missingKey", { line: i + 1 }) };
                }
                let value;
                if (r.type === "boolean") {
                    value = r.raw === "true";
                } else if (r.type === "integer") {
                    if (!/^[+-]?\d+$/.test((r.raw || "").trim())) {
                        return {
                            error: t("scripts.validate.invalidInteger", { line: i + 1 }),
                        };
                    }
                    value = Number(r.raw.trim());
                } else {
                    value = r.raw;
                }
                prefs.push({ key, value });
            }
            if (!prefs.length) return { error: t("scripts.validate.noPrefs") };
            return { prefs };
        }

        async function save() {
            const title = (modal.value.title || "").trim();
            if (!title) {
                await dialog.alert(t("scripts.titleRequired"));
                return;
            }
            const { prefs, error } = buildPrefs();
            if (error) {
                await dialog.alert(error);
                return;
            }
            const payload = {
                title,
                description: (modal.value.description || "").trim(),
                prefs,
            };
            const saved = modal.value.mode === "create"
                ? await store.createScript(payload)
                : await store.updateScript(modal.value.id, payload);
            if (saved) modal.value = null;
        }

        async function removeScript() {
            if (!current.value) return;
            const done = await store.deleteScript(current.value.id);
            if (done) selected.value = [];
        }

        // ---------------------------------------------------------- export/import

        function pickImport() {
            importInput.value?.click();
        }

        function onImportFile(ev) {
            const file = ev.target.files && ev.target.files[0];
            ev.target.value = ""; // permite reimportar o mesmo arquivo
            if (!file) return;
            const reader = new FileReader();
            reader.onload = async () => {
                let data;
                try {
                    data = JSON.parse(String(reader.result));
                } catch {
                    await dialog.alert(t("scripts.invalidJson"));
                    return;
                }
                if (!data || !Array.isArray(data.scripts)) {
                    await dialog.alert(t("scripts.invalidExport"));
                    return;
                }
                const ok = await dialog.confirm(
                    t("scripts.importConfirm", { count: data.scripts.length }),
                );
                if (!ok) return;
                await store.importScripts(data);
            };
            reader.onerror = () => dialog.alert(t("scripts.readFailed"));
            reader.readAsText(file);
        }

        // ------------------------------------------------------------------ lote

        function targets() {
            return [...selected.value];
        }

        function applyToSelected() {
            return store.applyScript(targets());
        }

        function removeFromSelected() {
            return store.removeScript(targets());
        }

        function applyToTemplate() {
            return store.applyScript([], true);
        }

        function removeFromTemplate() {
            return store.removeScript([], true);
        }

        const detail = computed(() => {
            if (!current.value) return null;
            return {
                title: current.value.title,
                description: current.value.description || "",
                onBack: closeDetail,
                actions: [
                    {
                        id: "edit",
                        label: t("scripts.edit"),
                        icon: "bi-pencil",
                        disabled: running.value,
                        onClick: openEdit,
                    },
                    {
                        id: "delete",
                        label: t("scripts.delete"),
                        icon: "bi-trash",
                        danger: true,
                        disabled: running.value,
                        onClick: removeScript,
                    },
                ],
                edit: { active: false },
            };
        });
        useDetailContext(() => detail.value);

        function syncViewport() {
            viewportHeight.value = window.visualViewport
                ? window.visualViewport.height
                : window.innerHeight;
        }

        onMounted(() => {
            syncViewport();
            window.visualViewport?.addEventListener("resize", syncViewport);
            if (!store.scripts.length) store.loadScripts();
            else if (!store.scriptStatus && store.selectedScriptId) {
                store.loadScriptStatus(store.selectedScriptId);
            }
        });

        onUnmounted(() => {
            window.visualViewport?.removeEventListener("resize", syncViewport);
        });

        return {
            store, selected, modal, importInput, viewportHeight,
            current, items, template,
            selectable, allSelected, inUseItems, conflictSelected, running,
            select, closeDetail,
            badgeFor, labelFor, templateLabel, templateBadge,
            openCreate, openEdit, addRow, removeRow, setBool,
            save, removeScript, pickImport, onImportFile,
            applyToSelected, removeFromSelected,
            applyToTemplate, removeFromTemplate, t,
        };
    },
    template: `
      <div class="d-flex flex-column h-100">
        <!-- input fora dos v-if: vazio e grid disparam o mesmo import -->
        <input ref="importInput" type="file"
               accept=".json,application/json" class="d-none"
               @change="onImportFile" />

        <!-- ================================ Catálogo (normalize-ui, D5) -->
        <template v-if="!current">
          <CatalogView :title="t('scripts.catalogTitle')" icon="bi-code-square"
                       :count="store.scripts.length"
                       :empty="!store.scripts.length"
                       empty-icon="bi-code-square"
                       :empty-text="t('scripts.empty')">
            <template #actions>
              <button class="btn btn-sm btn-outline-success"
                      :disabled="running" @click="store.exportScripts()">
                <i class="bi bi-download me-1"></i>{{ t("scripts.export") }}
              </button>
              <button class="btn btn-sm btn-outline-primary"
                      :disabled="running" @click="pickImport">
                <i class="bi bi-upload me-1"></i>{{ t("scripts.import") }}
              </button>
              <button class="btn btn-sm btn-primary"
                      :disabled="running" @click="openCreate">
                <i class="bi bi-plus-lg me-1"></i>{{ t("scripts.new") }}
              </button>
            </template>

            <template #empty>
              <button class="btn btn-sm btn-primary" @click="openCreate">
                <i class="bi bi-plus-lg me-1"></i>{{ t("scripts.createFirst") }}
              </button>
              <button class="btn btn-sm btn-outline-primary" @click="pickImport">
                <i class="bi bi-upload me-1"></i>{{ t("scripts.importJson") }}
              </button>
            </template>

            <div class="row row-cols-1 row-cols-md-2 row-cols-xl-3 g-3">
              <div class="col" v-for="s in store.sortedScripts" :key="s.id">
                <button type="button"
                        class="card script-card h-100 text-start w-100"
                        :title="s.description || s.title"
                        @click="select(s.id)">
                  <div class="card-body">
                    <div class="d-flex justify-content-between align-items-start gap-2">
                      <h6 class="card-title mb-1 text-truncate">{{ s.title }}</h6>
                      <span class="badge bg-secondary flex-shrink-0">
                        {{ s.prefs.length }}
                      </span>
                    </div>
                    <p class="card-text small text-secondary script-desc mb-0">
                      {{ s.description || t("scripts.noDescription") }}
                    </p>
                  </div>
                </button>
              </div>
            </div>
          </CatalogView>
        </template>

        <!-- ========================================================== Detalhe -->
        <template v-else>
          <div class="detail-header px-3 pt-2 border-bottom flex-shrink-0">
            <div class="d-flex align-items-center justify-content-between gap-2 flex-wrap mb-1">
              <div class="d-flex align-items-center gap-2 min-w-0">
                <button class="btn btn-sm btn-outline-secondary flex-shrink-0"
                        :disabled="running" @click="closeDetail">
                  <i class="bi bi-arrow-left me-1"></i>{{ t("common.back") }}
                </button>
                <div class="min-w-0">
                  <h6 class="mb-0 text-truncate">{{ current.title }}</h6>
                  <div v-if="current.description"
                       class="small text-secondary text-truncate">
                    {{ current.description }}
                  </div>
                </div>
              </div>
              <div class="d-flex gap-2">
                <button class="btn btn-sm btn-outline-secondary"
                        @click="openEdit" :disabled="running">
                  <i class="bi bi-pencil me-1"></i>{{ t("scripts.edit") }}
                </button>
                <button class="btn btn-sm btn-outline-danger"
                        @click="removeScript" :disabled="running">
                  <i class="bi bi-trash me-1"></i>{{ t("scripts.delete") }}
                </button>
              </div>
            </div>
          </div>

          <div class="flex-grow-1 overflow-auto p-3 scripts-detail-list" style="min-height:0;">
            <div class="detail-compact-heading">
              <h1 class="h5 mb-1">{{ current.title }}</h1>
              <p v-if="current.description" class="small text-secondary mb-2">
                {{ current.description }}
              </p>
            </div>
            <!-- Linha fixa do template (D1: fora do checkbox em lote) -->
            <div class="app-row scripts-template-row">
              <span class="app-name">
                <i class="bi bi-window me-1"></i>{{ t("scripts.templateTitle") }}
              </span>
              <span class="badge" :class="templateBadge()"
                    style="font-size:0.65rem;">{{ templateLabel() }}</span>
              <span class="ms-auto d-flex gap-2">
                <button class="btn btn-sm btn-outline-primary template-add-btn"
                        :disabled="running || !template"
                        @click="applyToTemplate">
                  <span class="compact-only">{{ t("scripts.templateAddShort") }}</span>
                  <span class="desktop-only">{{ t("scripts.templateAdd") }}</span>
                </button>
                <button class="btn btn-sm btn-outline-danger template-remove-btn"
                        :disabled="running || !template"
                        @click="removeFromTemplate">
                  <span class="compact-only">{{ t("scripts.templateRemoveShort") }}</span>
                  <span class="desktop-only">{{ t("scripts.templateRemove") }}</span>
                </button>
              </span>
            </div>
            <div class="small text-secondary mb-3">
              {{ t("scripts.templateHint") }}
            </div>

            <!-- Sites -->
            <div class="scripts-selection-bar d-flex align-items-center justify-content-between gap-2 flex-wrap mb-2">
              <label class="small mb-0 text-secondary scripts-select-all">
                <input type="checkbox" v-model="allSelected"
                       :disabled="running || !selectable.length" />
                {{ t("scripts.selectAll", { count: selectable.length }) }}
              </label>
              <div class="d-flex gap-2 align-items-center flex-wrap">
                <span v-if="conflictSelected" class="badge bg-warning text-dark">
                  {{ t("scripts.conflictDetected") }}
                </span>
                <button class="btn btn-sm btn-primary"
                        :disabled="running || !selected.length"
                        @click="applyToSelected">
                  <span class="compact-only">{{ t("scripts.addSelectedShort", { count: selected.length }) }}</span>
                  <span class="desktop-only">{{ t("scripts.addSelected", { count: selected.length }) }}</span>
                </button>
                <button class="btn btn-sm btn-outline-danger"
                        :disabled="running || !selected.length"
                        @click="removeFromSelected">
                  <span class="compact-only">{{ t("scripts.removeSelectedShort", { count: selected.length }) }}</span>
                  <span class="desktop-only">{{ t("scripts.removeSelected", { count: selected.length }) }}</span>
                </button>
              </div>
            </div>

            <!-- Perfil em uso não bloqueia a gravação: user.js só é lido na
                 inicialização (docs/refactor-async-life-cycles.md, §2.3) -->
            <div v-if="inUseItems.length" class="alert alert-info py-2 small mb-2">
              <i class="bi bi-info-circle-fill me-1"></i>
              {{ t("scripts.inUseWarning", { count: inUseItems.length }) }}
            </div>

            <div v-if="!items.length" class="text-center text-secondary py-5">
              {{ t("scripts.noneAvailable") }}
            </div>
            <div v-for="it in items" :key="it.app_id" class="app-row">
              <label class="row-check-hit" :aria-label="it.name">
                <input type="checkbox" :value="it.app_id" v-model="selected"
                       :aria-label="it.name"
                       :disabled="running || it.status === 'unavailable'" />
              </label>
              <span class="app-name">{{ it.name }}</span>
              <span class="badge" :class="badgeFor(it)"
                    style="font-size:0.65rem;">{{ labelFor(it) }}</span>
              <span v-if="it.in_use" class="badge bg-info text-dark"
                    style="font-size:0.65rem;"
                    :title="t('scripts.inUseTitle')">{{ t("scripts.inUse") }}</span>
              <span v-if="it.reason && it.status === 'unavailable'"
                    class="small text-secondary">
                {{ UNAVAILABLE_LABEL[it.reason]
                    ? t(UNAVAILABLE_LABEL[it.reason])
                    : it.reason }}
              </span>
            </div>
          </div>
        </template>

        <!-- Modal de CRUD (compacto: bottom sheet full-width; desktop centrado) -->
        <div v-if="modal" class="pwm-modal-backdrop script-modal-backdrop"
             @click.self="modal = null">
          <div class="pwm-modal script-modal" role="dialog" aria-modal="true"
               aria-labelledby="script-modal-title"
               :style="viewportHeight
                   ? { '--pwm-vvh': viewportHeight + 'px' } : null">
            <div class="script-modal-handle" aria-hidden="true"></div>
            <div class="pwm-modal-header script-modal-header">
              <span id="script-modal-title">
                <i class="bi bi-code-square me-2"></i>
                {{ modal.mode === 'create' ? t("scripts.modal.newTitle") : t("scripts.modal.editTitle") }}
              </span>
              <button type="button" class="btn btn-sm btn-outline-secondary script-modal-close"
                      :aria-label="t('common.close')" @click="modal = null">
                <i class="bi bi-x-lg"></i>
              </button>
            </div>
            <div class="pwm-modal-body script-modal-body">
              <div class="mb-2">
                <label class="form-label small mb-1" for="script-modal-title-field">
                  {{ t("scripts.modal.title") }}
                </label>
                <input id="script-modal-title-field"
                       class="form-control form-control-sm" v-model="modal.title"
                       :placeholder="t('scripts.modal.titlePlaceholder')" />
              </div>
              <div class="mb-3">
                <label class="form-label small mb-1" for="script-modal-description">
                  {{ t("scripts.modal.description") }}
                </label>
                <textarea id="script-modal-description" rows="2"
                          class="form-control form-control-sm"
                          v-model="modal.description"
                          :placeholder="t('scripts.modal.descriptionPlaceholder')"></textarea>
              </div>
              <div class="prefs-head d-flex justify-content-between align-items-center mb-2">
                <label class="form-label small mb-0">
                  {{ t("scripts.modal.prefs") }}
                  <span class="badge bg-secondary ms-1 modal-prefs-count">
                    {{ modal.rows.length }}
                  </span>
                </label>
                <button type="button" class="btn btn-sm btn-outline-secondary desktop-only"
                        @click="addRow">
                  <i class="bi bi-plus-lg me-1"></i>{{ t("scripts.modal.addRow") }}
                </button>
              </div>
              <div v-for="(r, i) in modal.rows" :key="i" class="pref-card mb-2">
                <button type="button" class="pref-remove-btn"
                        :aria-label="t('scripts.modal.removePref')"
                        :title="t('scripts.modal.removePref')"
                        @click="removeRow(i)">
                  <i class="bi bi-trash"></i>
                </button>
                <div class="pref-field pref-key">
                  <label class="pref-label" :for="'pref-key-' + i">
                    {{ t("scripts.modal.keyLabel") }}
                  </label>
                  <input :id="'pref-key-' + i"
                         class="form-control form-control-sm pref-mono" v-model="r.key"
                         :placeholder="t('scripts.modal.keyPlaceholder')"
                         autocapitalize="off" autocorrect="off" spellcheck="false" />
                </div>
                <div class="pref-grid">
                  <div class="pref-field">
                    <label class="pref-label" :for="'pref-type-' + i">
                      {{ t("scripts.modal.typeLabel") }}
                    </label>
                    <select :id="'pref-type-' + i"
                            class="form-select form-select-sm" v-model="r.type">
                      <option value="text">{{ t("scripts.type.text") }}</option>
                      <option value="integer">{{ t("scripts.type.integer") }}</option>
                      <option value="boolean">{{ t("scripts.type.boolean") }}</option>
                    </select>
                  </div>
                  <div class="pref-field pref-value">
                    <label class="pref-label" :for="'pref-value-' + i">
                      {{ t("scripts.modal.valueLabel") }}
                    </label>
                    <label v-if="r.type === 'boolean'" class="pref-switch"
                           :for="'pref-value-' + i">
                      <input :id="'pref-value-' + i" class="form-check-input"
                             type="checkbox" role="switch"
                             :checked="r.raw === 'true'"
                             @change="setBool(r, $event)" />
                      <span>{{ r.raw === 'true'
                          ? t("scripts.modal.enabled")
                          : t("scripts.modal.disabled") }}</span>
                      <code class="pref-bool-literal">
                        {{ r.raw === 'true' ? 'true' : 'false' }}
                      </code>
                    </label>
                    <input v-else :id="'pref-value-' + i"
                           class="form-control form-control-sm pref-mono"
                           v-model="r.raw"
                           :inputmode="r.type === 'integer' ? 'numeric' : null"
                           :placeholder="r.type === 'integer'
                               ? t('scripts.modal.integerPlaceholder')
                               : t('scripts.modal.valuePlaceholder')" />
                  </div>
                </div>
              </div>
              <button type="button" class="btn pref-add-btn w-100" @click="addRow">
                <i class="bi bi-plus-lg me-1"></i>{{ t("scripts.modal.addPref") }}
              </button>
            </div>
            <div class="pwm-modal-footer script-modal-footer">
              <button type="button" class="btn btn-outline-secondary"
                      @click="modal = null">
                {{ t("common.cancel") }}
              </button>
              <button type="button" class="btn btn-primary" :disabled="running" @click="save">
                <i class="bi bi-check-lg me-1"></i>{{ t("common.save") }}
              </button>
            </div>
          </div>
        </div>
      </div>
    `,
};
