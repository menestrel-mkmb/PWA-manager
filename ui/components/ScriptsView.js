// Aba Scripts: prefs declarativas (user.js) aplicadas em lote nos perfis
// reais dos sites + linha fixa do template (docs/scripts-tab.md, decisão D1).
// Status vem do disco (D4): applied | missing | divergent | indisponível.
// v1.1 (docs/scripts-tab-enhanced.md): grade de cards → detalhe (voltar),
// export/import JSON da lista (E1–E5; UI importa sempre em merge).
import { computed, onMounted, ref, watch } from "vue";
import { useDashboardStore } from "../stores/dashboard.js";
import { useDialogStore } from "../stores/dialog.js";

const UNAVAILABLE_LABEL = {
    criptografado: "cifrado",
    "perfil ausente": "sem perfil",
    "sem profile": "sem profile",
    "sem template": "sem template",
};

const STATUS_LABEL = {
    applied: "aplicado",
    missing: "ausente",
    divergent: "conflito",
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
        const importInput = ref(null);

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
                    if (it.reason === "criptografado") return "bg-dark";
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
                    await dialog.alert("Arquivo JSON inválido.");
                    return;
                }
                if (!data || !Array.isArray(data.scripts)) {
                    await dialog.alert(
                        "Arquivo não parece um export de scripts (falta a lista 'scripts').",
                    );
                    return;
                }
                const ok = await dialog.confirm(
                    `Importar ${data.scripts.length} script(s)? ` +
                    "Mesclando por ID — scripts existentes com o mesmo ID " +
                    "serão sobrescritos. Nada é aplicado aos sites agora.",
                );
                if (!ok) return;
                await store.importScripts(data);
            };
            reader.onerror = () => dialog.alert("Falha ao ler o arquivo.");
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

        onMounted(() => {
            if (!store.scripts.length) store.loadScripts();
            else if (!store.scriptStatus && store.selectedScriptId) {
                store.loadScriptStatus(store.selectedScriptId);
            }
        });

        return {
            store, selected, modal, importInput, current, items, template,
            selectable, allSelected, inUseItems, conflictSelected, running,
            select, closeDetail,
            badgeFor, labelFor, templateLabel, templateBadge,
            openCreate, openEdit, addRow, removeRow,
            save, removeScript, pickImport, onImportFile,
            applyToSelected, removeFromSelected,
            applyToTemplate, removeFromTemplate,
        };
    },
    template: `
      <div class="d-flex flex-column h-100">
        <!-- input fora dos v-if: vazio e grid disparam o mesmo import -->
        <input ref="importInput" type="file"
               accept=".json,application/json" class="d-none"
               @change="onImportFile" />

        <!-- ============================================================ Vazio -->
        <div v-if="!store.scripts.length"
             class="d-flex flex-column h-100">
          <div class="text-center text-secondary py-5 m-auto">
            <i class="bi bi-code-square display-4 d-block mb-3"></i>
            Nenhum script cadastrado.
            <div class="mt-2 d-flex gap-2 justify-content-center">
              <button class="btn btn-sm btn-primary" @click="openCreate">
                <i class="bi bi-plus-lg me-1"></i>Criar o primeiro script
              </button>
              <button class="btn btn-sm btn-outline-primary" @click="pickImport">
                <i class="bi bi-upload me-1"></i>Importar JSON
              </button>
            </div>
          </div>
        </div>

        <!-- ==================================================== Grid de cards -->
        <template v-else-if="!current">
          <div class="px-3 pt-2 border-bottom flex-shrink-0">
            <div class="d-flex align-items-center justify-content-between gap-2 flex-wrap mb-2">
              <span class="small text-secondary">
                <i class="bi bi-code-square me-1"></i>
                {{ store.scripts.length }} script(s)
              </span>
              <div class="d-flex gap-2 flex-wrap">
                <button class="btn btn-sm btn-outline-success"
                        :disabled="running" @click="store.exportScripts()">
                  <i class="bi bi-download me-1"></i>Exportar
                </button>
                <button class="btn btn-sm btn-outline-primary"
                        :disabled="running" @click="pickImport">
                  <i class="bi bi-upload me-1"></i>Importar
                </button>
                <button class="btn btn-sm btn-primary"
                        :disabled="running" @click="openCreate">
                  <i class="bi bi-plus-lg me-1"></i>Novo
                </button>
              </div>
            </div>
          </div>

          <div class="flex-grow-1 overflow-auto p-3" style="min-height:0;">
            <div class="row row-cols-1 row-cols-md-2 row-cols-xl-3 g-3">
              <div class="col" v-for="s in store.scripts" :key="s.id">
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
                      {{ s.description || "Sem descrição." }}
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
                  <i class="bi bi-pencil me-1"></i>Editar
                </button>
                <button class="btn btn-sm btn-outline-danger"
                        @click="removeScript" :disabled="running">
                  <i class="bi bi-trash me-1"></i>Excluir
                </button>
              </div>
            </div>
          </div>

          <div class="flex-grow-1 overflow-auto p-3" style="min-height:0;">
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
              <div class="d-flex gap-2 align-items-center">
                <span v-if="conflictSelected" class="badge bg-warning text-dark">
                  conflito detectado
                </span>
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

            <!-- Perfil em uso não bloqueia a gravação: user.js só é lido na
                 inicialização (docs/refactor-async-life-cycles.md, §2.3) -->
            <div v-if="inUseItems.length" class="alert alert-info py-2 small mb-2">
              <i class="bi bi-info-circle-fill me-1"></i>
              {{ inUseItems.length }} site(s) estão com o PWA aberto — as prefs
              serão gravadas e terão efeito ao reiniciar o app.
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
              <span v-if="it.in_use" class="badge bg-info text-dark"
                    style="font-size:0.65rem;"
                    title="Perfil em uso: efeito ao reiniciar o app">em uso</span>
              <span v-if="it.reason && it.status === 'unavailable'"
                    class="small text-secondary">
                {{ it.reason }}
              </span>
            </div>
          </div>
        </template>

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
