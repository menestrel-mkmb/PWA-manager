// Secure lock com progresso SSE
import { onUnmounted, ref } from "vue";
import { Api } from "../lib/api.js";
import { useAuthStore } from "../stores/auth.js";

export default {
    name: "SecureLockBtn",
    setup() {
        const auth = useAuthStore();
        const isLocking = ref(false);
        const progress = ref(0);
        const message = ref("");
        let cancelled = false;

        async function startLock() {
            if (isLocking.value) return;
            isLocking.value = true;
            auth.enterLockingMode();
            progress.value = 0;
            message.value = "Iniciando criptografia...";

            try {
                await Api.streamSSE("/actions/lock", {}, {
                    progress: data => {
                        progress.value = data.total ? ((data.current + 1) / data.total) * 100 : 100;
                        message.value = data.message;
                    },
                    complete: data => {
                        const n = data.encrypted?.length ?? 0;
                        const f = data.failed?.length ?? 0;
                        const s = data.skipped?.length ?? 0;
                        progress.value = 100;
                        message.value = `${n} perfis criptografados`
                            + (f ? ` · ${f} falharam` : "")
                            + (s ? ` · ${s} pulados` : "");
                    },
                    error: data => { message.value = `Erro: ${data.error}`; },
                    wiped: () => { message.value = "Chave removida da RAM."; },
                });
            } catch (e) {
                message.value = `Erro: ${e.message}`;
            }

            setTimeout(() => {
                if (!cancelled) auth.onLockComplete();
                isLocking.value = false;
            }, 1500);
        }

        onUnmounted(() => { cancelled = true; });

        return { isLocking, progress, message, startLock };
    },
    template: `
      <div>
        <button @click="startLock" class="btn btn-sm"
                :class="isLocking ? 'btn-outline-light' : 'btn-outline-danger'"
                :disabled="isLocking">
          <i class="bi me-1" :class="isLocking ? 'bi-hourglass-split' : 'bi-lock'"></i>
          {{ isLocking ? 'Criptografando...' : 'Encerrar sessão' }}
        </button>
        <div v-if="isLocking" class="mt-2" style="width:200px;">
          <div class="progress" style="height:4px;">
            <div class="progress-bar bg-danger" :style="{ width: progress + '%' }"></div>
          </div>
          <small class="text-secondary">{{ message }}</small>
        </div>
      </div>
    `,
};
