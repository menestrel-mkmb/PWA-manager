// Aba Scripts: prefs declarativas (user.js) aplicadas em lote nos perfis
// reais dos sites + linha fixa do template (docs/scripts-tab.md, decisão D1).
// Status vem do disco (D4): applied | missing | divergent | indisponível.
import { computed, onMounted, ref, watch } from "vue";
import { useDashboardStore } from "../stores/dashboard.js";
import { useDialogStore } from "../stores/dialog.js";

const UNAVAILABLE_LABEL = {
    criptografado: "cifrado",
    "em uso": "em uso",
    "perfil ausente": "sem perfil",
    "sem profile": "sem profile",
    "sem template": "sem template",
};

const STATUS_LABEL = {
    applied: "aplicado",
    missing: "ausente",
    divergent: "divergente",
};

function toRow(p) {
    const isBool = typeof p.value === "boolean";
    const isInt = typeof p.value === "number";
    return {
        key: p.key,
        type: isBool ? "booleano" : isInt ? "inteiro" : "texto",
        raw: String(p.value),
    };
}

export default {
    name: "ScriptsView",
    setup() {
        const store = useDashboardStore();
        const dialog = useDialogStore();
        const selected = ref([]);
        const modal = ref(null); // {mode, id?, title, description, rows}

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
            () => items.value.filter(i => i.reason === "em uso")
        );
        const running = computed(() => store.activity.running);

        watch(() => store.selectedScriptId, () => { selected.value = []; });

        function select(id) {
            store.selectedScriptId = id;
            store.loadScriptStatus(id);
        }

        function badgeFor(it) {
            switch (it.status) {
                case "applied": return "bg-success";
                case "divergent": return "bg-warning text-dark";
                case "missing": return "bg-secondary";
                default:
                    if (it.reason === "criptografado") return "bg-dark";
                    if (it.reason === "em uso") return "bg-danger";
                    return "bg-secondary";
            }
        }

        function labelFor(it) {
            if (it.status !== "unavailable") return STATUS_LABEL[it.status] || it.status;
            return UNAVAILABLE_LABEL[it.reason] || it.reason || "indisponível";
        }

        function templateLabel() {
            const t = template.value;
            if (!t) return "…";
            if (t.status === "unavailable") return t.reason || "indisponível";
            return STATUS_LABEL[t.status] || t.status;
        }

        function templateBadge() {
            const t = template.value;
            if (!t) return "bg-secondary";
            if (t.status === "applied") return "bg-success";
            if (t.status === "divergent") return "bg-warning text-dark";
            if (t.status === "unavailable") return "bg-dark";
            return "bg-secondary";
        }

        // ------------------------------------------------------------------ CRUD

        function openCreate() {
            modal.value = {
                mode: "create",
                title: "",
                description: "",
                rows: [{ key: "", type: "texto", raw: "" }],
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
            modal.value.rows.push({ key: "", type: "texto", raw: "" });
        }

        function removeRow(i) {
            modal.value.rows.splice(i, 1);
            if (!modal.value.rows.length) addRow();
        }

        function buildPrefs() {
            const prefs = [];
            for (let i = 0; i < modal.value.rows.length; i++) {
                const r = modal.value.rows[i];
                const key = (r.key || "").trim();
                const hasValue = (r.raw || "").length > 0;
                if (!key && !hasValue) continue; // linha vazia: ignora
                if (!key) return { error: `Linha ${i + 1}: informe a chave da pref.` };
                let value;
                if (r.type === "booleano") {
                    value = r.raw === "true";
                } else if (r.type === "inteiro") {
                    if (!/^[+-]?\d+$/.test((r.raw || "").trim())) {
                        return { error: `Linha ${i + 1}: o valor não é um inteiro.` };
                    }
                    value = Number(r.raw.trim());
                } else {
                    value = r.raw;
                }
                prefs.push({ key, value });
            }
            if (!prefs.length) return { error: "Informe ao menos uma pref." };
            return { prefs };
        }

        async function save() {
            const title = (modal.value.title || "").trim();
            if (!title) {
                await dialog.alert("Informe o título do script.");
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

        onMounted(() => {
            if (!store.scripts.length) store.loadScripts();
            else if (!store.scriptStatus && store.selectedScriptId) {
                store.loadScriptStatus(store.selectedScriptId);
            }
        });

        return {
            store, selected, modal, current, items, template, selectable,
            allSelected, inUseItems, running, select, badgeFor, labelFor,
            templateLabel, templateBadge, openCreate, openEdit, addRow, removeRow,
            save, removeScript, applyToSelected, removeFromSelected,
            applyToTemplate, removeFromTemplate,
        };
    },
    template: `
      <div class="d-flex flex-column h-100">
        <!-- Catálogo de scripts (pills) + ações de CRUD -->
        <div class="px-3 pt-2 border-bottom flex-shrink-0">
          <div class="d-flex align-items-start justify-content-between gap-2 flex-wrap mb-2">
            <ul class="nav nav-pills mb-0 gap-1 flex-wrap">
              <li class="nav-item" v-for="s in store.scripts" :key="s.id">
                <button class="nav-link py-1 px-2"
                        :class="{ active: s.id === store.selectedScriptId }"
                        :title="s.description || s.title"
                        @click="select(s.id)">
                  {{ s.title }}
                  <span class="badge bg-secondary ms-1" style="font-size:0.65rem;">
                    {{ s.prefs.length }}
                  </span>
                </button>
              </li>
            </ul>
            <div class="d-flex gap-2">
              <button class="btn btn-sm btn-outline-primary" @click="openCreate"
                      :disabled="running">
                <i class="bi bi-plus-lg me-1"></i>Novo
              </button>
              <button class="btn btn-sm btn-outline-secondary" @click="openEdit"
                      :disabled="!current || running">
                <i class="bi bi-pencil me-1"></i>Editar
              </button>
              <button class="btn btn-sm btn-outline-danger" @click="removeScript"
                      :disabled="!current || running">
                <i class="bi bi-trash me-1"></i>Excluir
              </button>
            </div>
          </div>
          <div v-if="current && current.description"
               class="small text-secondary mb-2">
            {{ current.description }}
          </div>
        </div>

        <div class="flex-grow-1 overflow-auto p-3" style="min-height:0;">
          <!-- Vazio: nenhum script -->
          <div v-if="!store.scripts.length" class="text-center text-secondary py-5">
            <i class="bi bi-code-square display-4 d-block mb-3"></i>
            Nenhum script cadastrado.
            <div class="mt-2">
              <button class="btn btn-sm btn-primary" @click="openCreate">
                <i class="bi bi-plus-lg me-1"></i>Criar o primeiro script
              </button>
            </div>
          </div>

          <template v-else-if="current">
            <!-- Linha fixa do template (D1: fora do checkbox em lote) -->
            <div class="app-row">
              <span class="app-name">
                <i class="bi bi-window me-1"></i>Template — perfis novos
              </span>
              <span class="badge" :class="templateBadge()"
                    style="font-size:0.65rem;">{{ templateLabel() }}</span>
              <span class="ms-auto d-flex gap-2">
                <button class="btn btn-sm btn-outline-primary"
                        :disabled="running || !template"
                        @click="applyToTemplate">
                  Adicionar ao template
                </button>
                <button class="btn btn-sm btn-outline-danger"
                        :disabled="running || !template"
                        @click="removeFromTemplate">
                  Remover do template
                </button>
              </span>
            </div>
            <div class="small text-secondary mb-3">
              Perfis criados a partir do template herdam este user.js
              (o template participa sozinho, fora da seleção em lote).
            </div>

            <!-- Sites -->
            <div class="d-flex align-items-center justify-content-between gap-2 flex-wrap mb-2">
              <label class="small mb-0 text-secondary">
                <input type="checkbox" v-model="allSelected"
                       :disabled="running || !selectable.length" />
                Selecionar todos ({{ selectable.length }})
              </label>
              <div class="d-flex gap-2">
                <button class="btn btn-sm btn-primary"
                        :disabled="running || !selected.length"
                        @click="applyToSelected">
                  Adicionar aos selecionados ({{ selected.length }})
                </button>
                <button class="btn btn-sm btn-outline-danger"
                        :disabled="running || !selected.length"
                        @click="removeFromSelected">
                  Remover dos selecionados ({{ selected.length }})
                </button>
              </div>
            </div>

            <!-- D2: alvos em uso são pulados — orientação p/ o usuário -->
            <div v-if="inUseItems.length" class="alert alert-warning py-2 small mb-2">
              <i class="bi bi-exclamation-triangle-fill me-1"></i>
              {{ inUseItems.length }} site(s) estão em uso e serão pulados.
              Feche e reabra o PWA (reinicie o app) para que as prefs tenham efeito.
            </div>

            <div v-if="!items.length" class="text-center text-secondary py-5">
              Nenhum site disponível.
            </div>
            <div v-for="it in items" :key="it.app_id" class="app-row">
              <input type="checkbox" :value="it.app_id" v-model="selected"
                     :disabled="running || it.status === 'unavailable'" />
              <span class="app-name">{{ it.name }}</span>
              <span class="badge" :class="badgeFor(it)"
                    style="font-size:0.65rem;">{{ labelFor(it) }}</span>
              <span v-if="it.reason && it.status === 'unavailable'"
                    class="small text-secondary">
                {{ it.reason }}
              </span>
            </div>
          </template>
        </div>

        <!-- Modal de CRUD (interno: nada de alert/confirm/prompt nativos) -->
        <div v-if="modal" class="pwm-modal-backdrop" @click.self="modal = null">
          <div class="pwm-modal">
            <div class="pwm-modal-header">
              <span>
                <i class="bi bi-code-square me-2"></i>
                {{ modal.mode === 'create' ? 'Novo script' : 'Editar script' }}
              </span>
              <button class="btn btn-sm btn-outline-secondary" @click="modal = null">
                <i class="bi bi-x-lg"></i>
              </button>
            </div>
            <div class="pwm-modal-body">
              <div class="mb-2">
                <label class="form-label small mb-1">Título</label>
                <input class="form-control form-control-sm" v-model="modal.title"
                       placeholder="Ex.: Bloquear permissões" />
              </div>
              <div class="mb-3">
                <label class="form-label small mb-1">Descrição</label>
                <input class="form-control form-control-sm" v-model="modal.description"
                       placeholder="O que este script faz" />
              </div>
              <div class="d-flex justify-content-between align-items-center mb-1">
                <label class="form-label small mb-0">Prefs (about:config)</label>
                <button class="btn btn-sm btn-outline-secondary" @click="addRow">
                  <i class="bi bi-plus-lg me-1"></i>Linha
                </button>
              </div>
              <div v-for="(r, i) in modal.rows" :key="i"
                   class="d-flex gap-2 mb-2 align-items-center">
                <input class="form-control form-control-sm" v-model="r.key"
                       placeholder="chave" style="flex:2; min-width:0;" />
                <select class="form-select form-select-sm" v-model="r.type"
                        style="flex:1; min-width:0;">
                  <option value="texto">texto</option>
                  <option value="inteiro">inteiro</option>
                  <option value="booleano">booleano</option>
                </select>
                <select v-if="r.type === 'booleano'" class="form-select form-select-sm"
                        v-model="r.raw" style="flex:1; min-width:0;">
                  <option value="true">true</option>
                  <option value="false">false</option>
                </select>
                <input v-else class="form-control form-control-sm" v-model="r.raw"
                       :placeholder="r.type === 'inteiro' ? 'número' : 'valor'"
                       style="flex:2; min-width:0;" />
                <button class="btn btn-sm btn-outline-danger" title="Remover linha"
                        @click="removeRow(i)">
                  <i class="bi bi-x-lg"></i>
                </button>
              </div>
            </div>
            <div class="pwm-modal-footer">
              <button class="btn btn-sm btn-outline-secondary me-2"
                      @click="modal = null">
                Cancelar
              </button>
              <button class="btn btn-sm btn-primary" :disabled="running" @click="save">
                <i class="bi bi-check-lg me-1"></i>Salvar
              </button>
            </div>
          </div>
        </div>
      </div>
    `,
};
