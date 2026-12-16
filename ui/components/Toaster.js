// Toaster global (Fase 10/F10-D7): progresso ao vivo + notificações.
// Visível mesmo com a sidebar oculta.
import { computed } from "vue";
import { useDashboardStore } from "../stores/dashboard.js";
import { t } from "../lib/i18n.js";

const TYPE_CLASS = {
    info: "text-bg-secondary",
    success: "text-bg-success",
    warning: "text-bg-warning",
    danger: "text-bg-danger",
};

export default {
    name: "Toaster",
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
        return {
            store, pct, counter, t,
            typeClass: type => TYPE_CLASS[type] || TYPE_CLASS.info,
        };
    },
    template: `
      <div class="pwm-toaster">
        <div v-if="store.activity.running" class="toast show pwm-toast text-bg-dark">
          <div class="toast-body">
            <div class="d-flex align-items-center gap-2">
              <span class="spinner-border spinner-border-sm text-info" role="status"></span>
              <span class="flex-grow-1">{{ store.activity.message || t("common.working") }}</span>
              <span v-if="counter" class="text-secondary small">{{ counter }}</span>
            </div>
            <div class="progress mt-2" style="height:4px;" v-if="store.activity.total">
              <div class="progress-bar bg-info" :style="{ width: pct + '%' }"></div>
            </div>
          </div>
        </div>

        <div v-for="t in store.toasts" :key="t.id"
             class="toast show pwm-toast" :class="typeClass(t.type)">
          <div class="toast-body d-flex align-items-start gap-2">
            <i class="bi bi-info-circle mt-1"></i>
            <span class="flex-grow-1">{{ t.message }}</span>
          </div>
        </div>
      </div>
    `,
};
