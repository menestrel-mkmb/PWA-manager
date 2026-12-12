// Aviso persistente de locks adiados por app em uso (Fase 6/D4, Fase 8/F8-D3,
// Fase 9/F9-D6/D7). Banner compacto (altura limitada) + modal acionável:
// nome humano, estado "em uso/obsoleto" e ações de Fechar/Forçar fechar via
// PendingActions (compartilhado com a aba Resultante — §3.2 do plano de UX).
import { computed, ref } from "vue";
import { useDashboardStore } from "../stores/dashboard.js";
import { t } from "../lib/i18n.js";
import PendingActions from "./PendingActions.js";

export default {
    name: "PendingPanel",
    components: { PendingActions },
    setup() {
        const store = useDashboardStore();
        const showModal = ref(false);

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
            return item.in_use ? t("pending.inUse") : t("pending.stale");
        }

        // "Ver todas": mantém o modal E leva à página Estado Atual da
        // seção Personas (docs/sidebar-reimagined.md, D2)
        function showAll() {
            showModal.value = true;
            store.mainTab = "personas";
            store.personaPage = "estado";
            store.loadResultante();
        }

        return {
            store, showModal, hasPending, count, preview,
            label, apps, status, showAll, t,
        };
    },
    template: `
      <div v-if="hasPending">
        <div class="alert alert-warning rounded-0 mb-0 py-2 px-3 d-flex gap-3 pending-banner"
             role="alert">
          <i class="bi bi-exclamation-triangle-fill fs-5 align-self-center"></i>
          <div class="flex-grow-1">
            <strong>{{ t("pending.count", { count }) }}</strong>
            {{ t("pending.closeHint") }}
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
            <button class="btn btn-sm btn-outline-dark" @click="showAll">
              <i class="bi bi-list-ul me-1"></i> {{ t("pending.showAll") }}
            </button>
            <button class="btn btn-sm btn-dark" @click="store.retryPending()">
              <i class="bi bi-arrow-clockwise me-1"></i> {{ t("common.retry") }}
            </button>
          </div>
        </div>

        <div v-if="showModal" class="pwm-modal-backdrop" @click.self="showModal = false">
          <div class="pwm-modal">
            <div class="pwm-modal-header">
              <span>
                <i class="bi bi-exclamation-triangle-fill me-2"></i>
                {{ t("pending.title", { count }) }}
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
                    {{ t("pending.openApps", { apps: apps(it).join(", ") }) }}
                  </div>
                </div>
                <PendingActions :item="it" />
              </div>
            </div>
            <div class="pwm-modal-footer">
              <button class="btn btn-sm btn-outline-secondary" @click="store.retryPending()">
                <i class="bi bi-arrow-clockwise me-1"></i> {{ t("common.retry") }}
              </button>
            </div>
          </div>
        </div>
      </div>
    `,
};
