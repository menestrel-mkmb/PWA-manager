// Secure lock com progresso (Fase 10/F10-D7): usa o activity compartilhado.
import { computed, onUnmounted, ref } from "vue";
import { useAuthStore } from "../stores/auth.js";
import { useDashboardStore } from "../stores/dashboard.js";
import { t } from "../lib/i18n.js";

export default {
    name: "SecureLockBtn",
    setup() {
        const auth = useAuthStore();
        const store = useDashboardStore();
        const isLocking = ref(false);
        let cancelled = false;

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

        async function startLock() {
            if (isLocking.value) return;
            isLocking.value = true;
            auth.enterLockingMode();
            try {
                await store.runLock();
            } catch { /* erro já logado no store */ }
            setTimeout(() => {
                if (!cancelled) auth.onLockComplete();
                isLocking.value = false;
            }, 1500);
        }

        onUnmounted(() => { cancelled = true; });

        return { store, isLocking, pct, counter, startLock, t };
    },
    template: `
      <div>
        <button @click="startLock" class="btn btn-sm"
                :class="isLocking ? 'btn-outline-light' : 'btn-outline-danger'"
                :disabled="isLocking">
          <i class="bi me-1" :class="isLocking ? 'bi-hourglass-split' : 'bi-lock'"></i>
          {{ isLocking ? t("secureLock.locking") : t("secureLock.lock") }}
        </button>
        <div v-if="store.activity.running && store.activity.phase === 'lock'"
             class="mt-2" style="width:200px;">
          <div class="progress" style="height:4px;">
            <div class="progress-bar bg-danger" :style="{ width: pct + '%' }"></div>
          </div>
          <small class="text-secondary">
            {{ store.activity.message }} <span v-if="counter">{{ counter }}</span>
          </small>
        </div>
      </div>
    `,
};
