// Aviso persistente de locks adiados por app em uso (Fase 6, D4 + Fase 8/F8-D3).
// Diferente do ActionLog, este banner NÃO some sozinho: só quando zera.
import { computed } from "vue";
import { useDashboardStore } from "../stores/dashboard.js";

export default {
    name: "PendingPanel",
    setup() {
        const store = useDashboardStore();
        const hasPending = computed(() => (store.pending?.length || 0) > 0);

        // F8-D3: expõe o NOME humano do PWA (item.label), não o ULID da pasta.
        function label(item) {
            const nome = item.label || item.app_id || item.id;
            return `${nome} (${item.reason || "em uso"})`;
        }

        function apps(item) {
            return (item.apps || []).map(a => a.name || a.app_id);
        }

        return { store, hasPending, label, apps };
    },
    template: `
      <div v-if="hasPending" class="alert alert-warning rounded-0 mb-0 py-2 px-3 d-flex gap-3"
           role="alert">
        <i class="bi bi-exclamation-triangle-fill fs-5 align-self-center"></i>
        <div class="flex-grow-1">
          <strong>{{ store.pending.length }} pendência(s) de lock.</strong>
          Feche o(s) app(s) abaixo e clique em "Tentar novamente":
          <ul class="mb-0 ps-3 mt-1">
            <li v-for="it in store.pending" :key="it.id">
              <span class="badge text-bg-dark">{{ label(it) }}</span>
              <span v-if="apps(it).length" class="text-muted ms-2 small">
                abertos: {{ apps(it).join(", ") }}
              </span>
            </li>
          </ul>
        </div>
        <div class="d-flex align-items-center">
          <button class="btn btn-sm btn-dark" @click="store.retryPending()">
            <i class="bi bi-arrow-clockwise me-1"></i> Tentar novamente
          </button>
        </div>
      </div>
    `,
};