// Aviso persistente de locks adiados por app em uso (Fase 6/D4, Fase 8/F8-D3,
// Fase 9/F9-D6/D7). Banner compacto (altura limitada) + modal acionável:
// nome humano, estado "em uso/obsoleto" e botões Fechar (SIGTERM, cooldown de
// 3s) e Forçar fechar (SIGKILL) quando o app não fecha.
import { computed, onUnmounted, reactive, ref } from "vue";
import { useDashboardStore } from "../stores/dashboard.js";

const COOLDOWN_SECONDS = 3;

export default {
    name: "PendingPanel",
    setup() {
        const store = useDashboardStore();
        const showModal = ref(false);
        const cooldowns = reactive({});
        const busy = reactive({});
        const forceVisible = reactive({});
        const timers = new Set();

        const hasPending = computed(() => (store.pending?.length || 0) > 0);
        const count = computed(() => store.pending?.length || 0);
        const preview = computed(() => (store.pending || []).slice(0, 3));

        // F8-D3: expõe o NOME humano do PWA, não o ULID da pasta.
        function label(item) {
            return item.label || item.app_id || item.id;
        }

        function apps(item) {
            return (item.apps || []).map(a => a.name || a.app_id);
        }

        function status(item) {
            return item.in_use ? "em uso" : "obsoleto";
        }

        function startCooldown(id) {
            cooldowns[id] = COOLDOWN_SECONDS;
            const t = setInterval(() => {
                cooldowns[id] -= 1;
                if (cooldowns[id] <= 0) {
                    clearInterval(t);
                    timers.delete(t);
                    delete cooldowns[id];
                    forceVisible[id] = true; // libera o SIGKILL
                }
            }, 1000);
            timers.add(t);
        }

        async function close(item, force) {
            if (busy[item.id]) return;
            busy[item.id] = true;
            const wasInUse = !!item.in_use;
            const r = await store.closePending(item, force);
            busy[item.id] = false;
            if (r && !force && wasInUse) startCooldown(item.id);
        }

        onUnmounted(() => {
            timers.forEach(t => clearInterval(t));
            timers.clear();
        });

        return {
            store, showModal, cooldowns, busy, forceVisible,
            hasPending, count, preview, label, apps, status, close,
        };
    },
    template: `
      <div v-if="hasPending">
        <div class="alert alert-warning rounded-0 mb-0 py-2 px-3 d-flex gap-3 pending-banner"
             role="alert">
          <i class="bi bi-exclamation-triangle-fill fs-5 align-self-center"></i>
          <div class="flex-grow-1">
            <strong>{{ count }} pendência(s) de lock.</strong>
            Feche o(s) app(s) ou use "Fechar" na lista.
            <ul class="mb-0 ps-3 mt-1">
              <li v-for="it in preview" :key="it.id">
                <span class="badge text-bg-dark">{{ label(it) }}</span>
                <span class="badge ms-1"
                      :class="it.in_use ? 'text-bg-danger' : 'text-bg-secondary'">
                  {{ status(it) }}
                </span>
              </li>
            </ul>
          </div>
          <div class="d-flex align-items-center gap-2">
            <button class="btn btn-sm btn-outline-dark" @click="showModal = true">
              <i class="bi bi-list-ul me-1"></i> Ver todas
            </button>
            <button class="btn btn-sm btn-dark" @click="store.retryPending()">
              <i class="bi bi-arrow-clockwise me-1"></i> Tentar novamente
            </button>
          </div>
        </div>

        <div v-if="showModal" class="pwm-modal-backdrop" @click.self="showModal = false">
          <div class="pwm-modal">
            <div class="pwm-modal-header">
              <span>
                <i class="bi bi-exclamation-triangle-fill me-2"></i>
                Pendências de lock ({{ count }})
              </span>
              <button class="btn btn-sm btn-outline-secondary" @click="showModal = false">
                <i class="bi bi-x-lg"></i>
              </button>
            </div>
            <div class="pwm-modal-body">
              <div v-for="it in store.pending" :key="it.id" class="pending-row">
                <div class="flex-grow-1">
                  <strong>{{ label(it) }}</strong>
                  <span class="badge ms-1"
                        :class="it.in_use ? 'text-bg-danger' : 'text-bg-secondary'">
                    {{ status(it) }}
                  </span>
                  <div v-if="apps(it).length" class="text-muted small">
                    abertos: {{ apps(it).join(", ") }}
                  </div>
                </div>
                <div class="d-flex gap-2 align-items-center">
                  <button class="btn btn-sm btn-dark"
                          :disabled="busy[it.id] || !!cooldowns[it.id]"
                          @click="close(it, false)">
                    <i class="bi bi-x-circle me-1"></i>
                    {{ cooldowns[it.id] ? 'Aguarde ' + cooldowns[it.id] + 's' : 'Fechar' }}
                  </button>
                  <button v-if="forceVisible[it.id]" class="btn btn-sm btn-danger"
                          :disabled="busy[it.id]" @click="close(it, true)">
                    <i class="bi bi-lightning-charge-fill me-1"></i> Forçar fechar
                  </button>
                </div>
              </div>
            </div>
            <div class="pwm-modal-footer">
              <button class="btn btn-sm btn-outline-secondary" @click="store.retryPending()">
                <i class="bi bi-arrow-clockwise me-1"></i> Tentar novamente
              </button>
            </div>
          </div>
        </div>
      </div>
    `,
};
