// Ações por pendência: Fechar (SIGTERM, cooldown de 3s), Forçar fechar
// (SIGKILL) e Tentar novamente — extraídas do PendingPanel para serem
// reutilizadas na aba Resultante sem duplicar a lógica de cooldown
// (docs/uxui-enhance-loading-state.md §3.2).
//
// Estado por item no escopo do módulo: abrir/fechar o modal ou trocar de aba
// não zera o cooldown nem o "busy" (mesmo comportamento do PendingPanel
// antes da extração).
import { reactive } from "vue";
import { useDashboardStore } from "../stores/dashboard.js";

const COOLDOWN_SECONDS = 3;
const cooldowns = reactive({});
const busy = reactive({});
const forceVisible = reactive({});
const timers = new Set();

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

export default {
    name: "PendingActions",
    props: {
        item: { type: Object, required: true },
        showRetry: { type: Boolean, default: false },
    },
    setup(props) {
        const store = useDashboardStore();

        async function close(force) {
            const item = props.item;
            if (busy[item.id]) return;
            busy[item.id] = true;
            const wasInUse = !!item.in_use;
            const r = await store.closePending(item, force);
            busy[item.id] = false;
            if (r && !force && wasInUse) startCooldown(item.id);
        }

        return { store, cooldowns, busy, forceVisible, close };
    },
    template: `
      <div class="d-flex gap-2 align-items-center">
        <button class="btn btn-sm btn-dark"
                :disabled="busy[item.id] || !!cooldowns[item.id]"
                @click="close(false)">
          <i class="bi bi-x-circle me-1"></i>
          {{ cooldowns[item.id] ? 'Aguarde ' + cooldowns[item.id] + 's' : 'Fechar' }}
        </button>
        <button v-if="forceVisible[item.id]" class="btn btn-sm btn-danger"
                :disabled="busy[item.id]" @click="close(true)">
          <i class="bi bi-lightning-charge-fill me-1"></i> Forçar fechar
        </button>
        <button v-if="showRetry" class="btn btn-sm btn-outline-dark"
                @click="store.retryPending()">
          <i class="bi bi-arrow-clockwise me-1"></i> Tentar novamente
        </button>
      </div>
    `,
};
