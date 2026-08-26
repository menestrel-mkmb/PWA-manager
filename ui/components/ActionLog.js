// Log de eventos observáveis (chamadas API) em tempo real
import { useDashboardStore } from "../stores/dashboard.js";

export default {
    name: "ActionLog",
    setup() {
        const store = useDashboardStore();
        return { store };
    },
    template: `
      <ul class="action-log" aria-live="polite">
        <li v-for="(entry, i) in store.log" :key="i"
            :style="{ color: entry.ok ? 'var(--pico-primary)' : 'var(--pico-danger)' }">
          [{{ entry.time }}] {{ entry.method }} {{ entry.path }} → {{ entry.status || '...' }}
        </li>
        <li v-if="!store.log.length" style="opacity:.6">
          Aguardando ações...
        </li>
      </ul>
    `,
};
