// Log de atividade estilo terminal (dark, monospace, auto-scroll)
import { nextTick, ref, watch } from "vue";
import { useDashboardStore } from "../stores/dashboard.js";
import { t } from "../lib/i18n.js";

export default {
    name: "ActionLog",
    props: {
        embedded: { type: Boolean, default: false },
    },
    setup() {
        const store = useDashboardStore();
        const container = ref(null);

        watch(() => store.log.length, () => {
            nextTick(() => {
                if (container.value) container.value.scrollTop = 0;
            });
        });

        return { store, container, t };
    },
    template: `
      <div class="d-flex flex-column action-log"
           :class="{ 'h-100': !embedded, 'is-embedded': embedded }">
        <div v-if="!embedded"
             class="px-3 py-1 d-flex align-items-center"
             style="flex-shrink:0; background: var(--bs-tertiary-bg);">
          <i class="bi bi-terminal-fill text-success me-2" style="font-size:0.8rem;"></i>
          <small class="text-secondary text-uppercase" style="font-size:0.7rem; letter-spacing:0.05em;">{{ t("actionLog.title") }}</small>
        </div>
        <div ref="container" class="log-scroll flex-grow-1 p-2" style="background:#0d1117; min-height:0;">
          <div v-for="(entry, i) in store.log" :key="i" class="log-entry">
            <span class="log-time">[{{ entry.time }}]</span>
            <span v-if="entry.message" :class="entry.ok ? 'text-success' : 'text-danger'">
              {{ entry.message }}
            </span>
            <span v-else :class="entry.ok ? 'text-info' : 'text-danger'">
              {{ entry.method }} {{ entry.path }} <span class="text-secondary">→</span> {{ entry.status || '...' }}
            </span>
          </div>
          <div v-if="!store.log.length" class="text-secondary">
            {{ t("actionLog.empty") }}
          </div>
        </div>
      </div>
    `,
};
