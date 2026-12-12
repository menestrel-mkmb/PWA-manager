// Indicador de atividade na sidebar (Fase 10/F10-D7): spinner + X/total.
import { computed } from "vue";
import { useDashboardStore } from "../stores/dashboard.js";
import { t } from "../lib/i18n.js";

export default {
    name: "ActivityIndicator",
    setup() {
        const store = useDashboardStore();
        const pct = computed(() => {
            const a = store.activity;
            if (!a.total) return 0;
            return Math.min(((a.current + 1) / a.total) * 100, 100);
        });
        const counter = computed(() => {
            const a = store.activity;
            if (!a.total) return "";
            return `${Math.min(a.current + 1, a.total)}/${a.total}`;
        });
        return { store, pct, counter, t };
    },
    template: `
      <div v-if="store.activity.running" class="px-3 py-2 border-top activity-indicator">
        <div class="d-flex align-items-center gap-2 mb-1">
          <span class="spinner-border spinner-border-sm text-info" role="status"></span>
          <small class="text-info text-truncate flex-grow-1">
            {{ store.activity.message || t("common.working") }}
          </small>
          <small v-if="counter" class="text-secondary">{{ counter }}</small>
        </div>
        <div class="progress" style="height:4px;" v-if="store.activity.total">
          <div class="progress-bar bg-info" :style="{ width: pct + '%' }"></div>
        </div>
      </div>
    `,
};
