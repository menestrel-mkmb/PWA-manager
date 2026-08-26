// Secure lock com progresso real dirigido por SSE (nunca fake)
import { onUnmounted, ref } from "vue";
import { Api } from "../lib/api.js";
import { useAuthStore } from "../stores/auth.js";
import { useDashboardStore } from "../stores/dashboard.js";

export default {
    name: "SecureLockBtn",
    setup() {
        const auth = useAuthStore();
        const dashboard = useDashboardStore();
        const isLocking = ref(false);
        const progressPercent = ref(0);
        const progressMessage = ref("");
        let cancelled = false;

        async function startLock() {
            if (isLocking.value) return;
            isLocking.value = true;
            auth.enterLockingMode();
            progressPercent.value = 0;
            progressMessage.value = "Iniciando criptografia...";

            try {
                await Api.streamSSE("/actions/lock", {}, {
                    progress: data => {
                        progressPercent.value =
                            data.total ? ((data.current + 1) / data.total) * 100 : 100;
                        progressMessage.value = data.message;
                    },
                    complete: data => {
                        const n = data.encrypted?.length ?? 0;
                        const f = data.failed?.length ?? 0;
                        const s = data.skipped?.length ?? 0;
                        progressPercent.value = 100;
                        progressMessage.value =
                            `✅ ${n} perfis criptografados` +
                            (f ? ` · ❌ ${f} falharam` : "") +
                            (s ? ` · ⏸️ ${s} pulados` : "");
                    },
                    error: data => {
                        progressMessage.value = `❌ ${data.error}`;
                    },
                    wiped: () => {
                        progressMessage.value = "🧹 Chave removida da RAM.";
                    },
                });
            } catch (e) {
                progressMessage.value = `❌ ${e.message}`;
            }

            // Delay para feedback visual antes do redirect ao login
            setTimeout(() => {
                if (!cancelled) auth.onLockComplete();
                isLocking.value = false;
            }, 1500);
        }

        onUnmounted(() => { cancelled = true; }); // sem leak de estado

        return { isLocking, progressPercent, progressMessage, startLock };
    },
    template: `
      <div>
        <button @click="startLock" :disabled="isLocking" class="contrast">
          {{ isLocking ? 'Criptografando...' : '🔒 Encerrar sessão segura' }}
        </button>

        <div v-if="isLocking" style="margin-top: 0.5rem;">
          <div class="progress-bar">
            <div class="progress-fill" :style="{ width: progressPercent + '%' }"></div>
          </div>
          <p><small>{{ progressMessage }}</small></p>
        </div>
      </div>
    `,
};
