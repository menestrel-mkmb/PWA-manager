// Sidebar de personas com CRUD completo: criar, renomear (inline), toggle, excluir
import { computed, ref } from "vue";
import { useDashboardStore } from "../stores/dashboard.js";
import ActivityIndicator from "./ActivityIndicator.js";

export default {
    name: "PersonaSidebar",
    components: { ActivityIndicator },
    setup() {
        const store = useDashboardStore();
        const newName = ref("");
        const editingId = ref(null);
        const editName = ref("");

        // Badge da entrada fixa "Estado atual" (movido da barra de abas)
        const pendingCount = computed(() => {
            const s = store.resultante?.summary;
            return s ? s.pending_encrypt + s.pending_decrypt : 0;
        });

        function startRename(p) {
            if (p.id === 'all') return;
            editingId.value = p.id;
            editName.value = p.name;
        }

        function saveRename(p) {
            if (editName.value.trim() && editName.value.trim() !== p.name) {
                store.renamePersona(p.id, editName.value.trim());
            }
            editingId.value = null;
        }

        function create() {
            if (!newName.value.trim()) return;
            store.createPersona(newName.value.trim());
            newName.value = "";
        }

        return { store, newName, editingId, editName, pendingCount,
                 startRename, saveRename, create };
    },
    template: `
      <div class="d-flex flex-column h-100">
        <div class="px-3 pt-3 pb-2">
          <h6 class="text-uppercase text-secondary mb-2" style="font-size:0.75rem; letter-spacing:0.05em;">
            <i class="bi bi-people-fill me-1"></i> Personas
          </h6>
          <div class="input-group input-group-sm">
            <input type="text" class="form-control" placeholder="Nova persona..."
                   v-model="newName" @keyup.enter="create">
            <button class="btn btn-outline-primary" @click="create" :disabled="!newName.trim()">
              <i class="bi bi-plus-lg"></i>
            </button>
          </div>
        </div>

        <div class="flex-grow-1 overflow-auto px-2 pb-2">
          <!-- Página inicial da seção Personas (docs/sidebar-reimagined.md, D2) -->
          <div class="persona-item"
               :class="{ active: store.personaPage === 'estado' }"
               @click="store.selectEstadoAtual()">
            <i class="bi bi-speedometer2"></i>
            <span class="persona-name">Estado atual</span>
            <span v-if="pendingCount" class="badge bg-warning text-dark">
              {{ pendingCount }}
            </span>
          </div>

          <div v-for="p in store.sortedPersonas" :key="p.id"
               class="persona-item"
               :class="{ active: store.personaPage === 'lista' && store.activePersonaId === p.id, disabled: !p.enabled && store.currentMode === 'runtime' }"
               @click="store.selectPersona(p.id)">

            <input v-if="store.currentMode === 'runtime'" class="form-check-input"
                   type="checkbox" :checked="p.enabled"
                   @click.stop @change="store.togglePersona(p.id)">

            <input v-if="editingId === p.id"
                   class="form-control form-control-sm flex-grow-1"
                   v-model="editName"
                   @click.stop
                   @keyup.enter="saveRename(p)"
                   @keyup.escape="editingId = null"
                   @blur="saveRename(p)"
                   autofocus>

            <span v-else class="persona-name">{{ p.name }}</span>

            <div class="persona-actions" v-if="store.currentMode === 'runtime'">
              <template v-if="p.id !== 'all'">
                <button v-if="editingId !== p.id" class="btn btn-sm p-0 text-secondary"
                        title="Renomear" @click.stop="startRename(p)"
                        style="background:none;border:none;">
                  <i class="bi bi-pencil" style="font-size:0.8rem;"></i>
                </button>
                <button v-if="editingId !== p.id && !p.enabled" class="btn btn-sm p-0 text-info"
                        title="Editar apps" @click.stop="store.enterEditMode(p.id)"
                        style="background:none;border:none;">
                  <i class="bi bi-list-check" style="font-size:0.8rem;"></i>
                </button>
                <button v-if="editingId !== p.id" class="btn btn-sm p-0 text-danger"
                        title="Excluir" @click.stop="store.deletePersona(p.id)"
                        style="background:none;border:none;">
                  <i class="bi bi-trash" style="font-size:0.8rem;"></i>
                </button>
              </template>
              <span v-else class="text-muted" style="font-size:0.7rem;">todos</span>
            </div>
          </div>

          <div v-if="!store.sortedPersonas.length" class="text-center text-secondary py-4">
            <small>Nenhuma persona. Crie uma acima.</small>
          </div>
        </div>

        <!-- F10-D7: progresso de criptografia/descriptografia -->
        <ActivityIndicator />
      </div>
    `,
};
