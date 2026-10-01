// Aba "Resultante": conferência de estado (sites ativos + chips de resumo)
// e pendências de cripto/descriptografia com ações (docs/uxui-enhance-
// loading-state.md §3.2). Sub-aba "Estado atual" fica oculta no modo
// instalação (decisão 1) e o conteúdo se atualiza sozinho porque a store
// recarrega /effective/state a cada progresso/complete do apply.
import { computed, onMounted, ref, watch } from "vue";
import { useDashboardStore } from "../stores/dashboard.js";
import PendingActions from "./PendingActions.js";

export default {
    name: "ResultanteView",
    components: { PendingActions },
    setup() {
        const store = useDashboardStore();
        const sub = ref("estado"); // "estado" | "pendentes"

        const v = computed(() => store.resultante);

        const encryptRows = computed(() =>
            (v.value?.pending_encrypt || []).map(r => ({ ...r, id: r.profile_id }))
        );
        const decryptRows = computed(() => v.value?.pending_decrypt || []);
        const pendingCount = computed(
            () => encryptRows.value.length + decryptRows.value.length
        );
        const activeSites = computed(
            () => (v.value?.sites || []).filter(s => s.active)
        );
        const summary = computed(() => v.value?.summary || {});

        const chips = computed(() => {
            const s = summary.value;
            return [
                { label: "ativos", n: s.active, cls: "bg-success" },
                { label: "inativos", n: s.inactive, cls: "bg-secondary" },
                { label: "descifrados", n: s.decrypted, cls: "bg-primary" },
                { label: "cifrados", n: s.encrypted, cls: "bg-dark" },
                { label: "faltantes", n: s.missing, cls: "bg-danger" },
            ];
        });

        function stateBadge(site) {
            switch (site.profile_state) {
                case "decrypted":
                    return { cls: "bg-success", text: "Descifrada \u2713" };
                case "encrypted":
                    return site.active
                        ? { cls: "bg-warning text-dark", text: "Cifrada \u2192 pendente" }
                        : { cls: "bg-secondary", text: "Cifrada" };
                case "both":
                    return { cls: "bg-danger", text: "Conflito (dir + .aes)" };
                default:
                    return { cls: "bg-secondary", text: "Sem perfil" };
            }
        }

        function appNames(item) {
            return (item.apps || []).map(a => a.name || a.app_id).join(", ");
        }

        function status(item) {
            return item.in_use ? "em uso" : "obsoleto";
        }

        onMounted(async () => {
            await store.loadResultante();
            // Decisão 1: no modo instalação "Estado atual" não existe;
            // com pendências o foco é o que falta fechar.
            if (store.installMode || pendingCount.value) sub.value = "pendentes";
        });

        watch(() => store.installMode, on => {
            if (on) sub.value = "pendentes";
        });

        return {
            store, sub, v, encryptRows, decryptRows, pendingCount,
            activeSites, summary, chips, stateBadge, appNames, status,
        };
    },
    template: `
      <div class="d-flex flex-column h-100">
        <!-- Sub-abas -->
        <div class="px-3 pt-2 border-bottom flex-shrink-0">
          <ul class="nav nav-pills mb-2 gap-1">
            <li class="nav-item" v-if="!store.installMode">
              <button class="nav-link py-1 px-2"
                      :class="{ active: sub === 'estado' }"
                      @click="sub = 'estado'">Estado atual</button>
            </li>
            <li class="nav-item">
              <button class="nav-link py-1 px-2"
                      :class="{ active: sub === 'pendentes' }"
                      @click="sub = 'pendentes'">
                Pendentes ({{ pendingCount }})
              </button>
            </li>
          </ul>
        </div>

        <div class="flex-grow-1 overflow-auto p-3" style="min-height:0;">
          <!-- Estado atual (oculto em modo instalação — decisão 1) -->
          <template v-if="sub === 'estado' && !store.installMode && v">
            <div class="d-flex flex-wrap gap-2 mb-3">
              <span v-for="c in chips" :key="c.label" :class="['badge', c.cls]">
                {{ c.n ?? 0 }} {{ c.label }}
              </span>
            </div>

            <div v-if="v.last_apply" class="small text-secondary mb-3">
              Última reconciliação:
              <strong>{{ v.last_apply.ok ? 'concluída' : 'com falha' }}</strong>
              <span v-if="summary.failed_last">
                — {{ summary.failed_last }} falha(s)
              </span>
            </div>

            <div v-if="activeSites.length">
              <div v-for="s in activeSites" :key="s.app_id" class="app-row">
                <span class="app-name">{{ s.name }}</span>
                <span v-if="s.orphan" class="badge bg-warning text-dark"
                      style="font-size:0.65rem;">sem persona</span>
                <span v-else class="badge bg-secondary" style="font-size:0.65rem;"
                      :title="s.personas.join(', ')">
                  {{ s.personas.length }} {{ s.personas.length === 1 ? 'persona' : 'personas' }}
                </span>
                <span class="badge ms-1" :class="stateBadge(s).cls"
                      style="font-size:0.65rem;">
                  {{ stateBadge(s).text }}
                </span>
              </div>
            </div>
            <div v-else class="text-center text-secondary py-5">
              Nenhum site ativo.
            </div>
          </template>

          <!-- Pendentes -->
          <template v-else>
            <div v-if="pendingCount === 0" class="text-center text-secondary py-5">
              <i class="bi bi-check2-circle display-4 d-block mb-3"></i>
              Nada pendente — estado convergido
            </div>

            <template v-else>
              <div v-if="encryptRows.length" class="mb-4">
                <h6 class="border-bottom pb-1">
                  <i class="bi bi-shield-lock-fill me-1"></i>
                  Pendentes de criptografia ({{ encryptRows.length }})
                </h6>
                <div v-for="it in encryptRows" :key="it.id" class="app-row">
                  <div class="flex-grow-1">
                    <strong>{{ it.label }}</strong>
                    <span class="badge ms-1"
                          :class="it.in_use ? 'text-bg-danger' : 'text-bg-secondary'">
                      {{ status(it) }}
                    </span>
                    <div v-if="appNames(it)" class="text-muted small">
                      {{ appNames(it) }}
                    </div>
                  </div>
                  <PendingActions :item="it" :show-retry="true" />
                </div>
              </div>

              <div v-if="decryptRows.length">
                <h6 class="border-bottom pb-1">
                  <i class="bi bi-unlock me-1"></i>
                  Pendentes de descriptografia ({{ decryptRows.length }})
                </h6>
                <div v-for="it in decryptRows" :key="it.profile_id" class="app-row">
                  <div class="flex-grow-1">
                    <strong>{{ it.label }}</strong>
                    <span class="badge bg-info text-dark ms-1">aguardando descriptografar</span>
                    <div v-if="appNames(it)" class="text-muted small">
                      {{ appNames(it) }}
                    </div>
                  </div>
                </div>
              </div>
            </template>
          </template>
        </div>
      </div>
    `,
};
