// Aviso persistente de locks adiados por app em uso (Fase 6, decisão D4).
// Diferente do ActionLog, este banner NÃO some sozinho: só quando zera.
import { computed } from "vue";
import { useDashboardStore } from "../stores/dashboard.js";

export default {
    name: "PendingPanel",
    setup() {
        const store = useDashboardStore();
        const hasPending = computed(() => (store.pending?.length || 0) > 0);

        function label(item) {
            const nome = item.app_id || item.id;
            return `${nome} (${item.reason || "em uso"})`;
        }

        return { store, hasPending, label };
    },
    template: `
      <div v-if="hasPending" class="alert alert-warning rounded-0 mb-0 py-2 px-3 d-flex align-items-center gap-3"
           role="alert">
        <i class="bi bi-exclamation-triangle-fill fs-5"></i>
        <div class="flex-grow-1">
          <strong>{{ store.pending.length }} pendência(s) de lock.</strong>
          Feche o(s) app(s) e clique em "Tentar novamente":
          <ul class="list-inline mb-0 d-inline">
            <li class="list-inline-item" v-for="it in store.pending" :key="it.id">
              <span class="badge text-bg-dark">{{ label(it) }}</span>
            </li>
          </ul>
        </div>
        <button class="btn btn-sm btn-dark" @click="store.retryPending()">
          <i class="bi bi-arrow-clockwise me-1"></i> Tentar novamente
        </button>
      </div>
    `,
};
