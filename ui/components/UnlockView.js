// Tela de unlock: derivação PBKDF2 no browser
import { onMounted, ref } from "vue";
import { useAuthStore } from "../stores/auth.js";
import { trimPasswordEdges } from "../lib/crypto.js";
import { t } from "../lib/i18n.js";

export default {
    name: "UnlockView",
    setup() {
        const auth = useAuthStore();
        const masterPassword = ref("");
        const busy = ref(false);
        const phase = ref(t("unlock.phase.enter"));
        const field = ref(null);
        // F3: diagnóstico honesto no 401 — quantos caracteres a tentativa tinha.
        const attemptedLen = ref(0);
        // 409 {replacable:true} = sentinela órfã de restore manual antigo:
        // o MESMO valor de senha pode recriar a sentinela sem perda de dados
        // (o cofre continua abrindo — só a confirmação estava faltando).
        const canReplaceSentinel = ref(false);
        let cryptoParams = null;

        async function fetchParams() {
            phase.value = t("unlock.phase.loading");
            const { Api } = await import("../lib/api.js");
            cryptoParams = await Api.get("/config/crypto-params");
            phase.value = t("unlock.phase.enter");
        }

        // Foco automático no mount (mesma razão do LoginView): a view monta
        // dinamicamente e sem foco o Enter não dispara o submit do form.
        onMounted(() => field.value?.focus());
        onMounted(() => fetchParams().catch(() => {}));

        async function submit(force = false) {
            // @submit.prevent="submit" chama com o Event — só booleano true
            // conta como replace explícito.
            force = force === true;
            if (!masterPassword.value || busy.value) return;
            busy.value = true;
            canReplaceSentinel.value = false;
            attemptedLen.value = masterPassword.value.length;
            try {
                if (!cryptoParams) await fetchParams();
                phase.value = t("unlock.phase.deriving");
                await auth.unlock(
                    trimPasswordEdges(masterPassword.value),
                    force ? { replaceSentinel: true } : {},
                );
            } catch (e) {
                // erro no store; sentinela órfã → oferece o replace explícito
                canReplaceSentinel.value = auth.unlockDetail?.replacable === true;
            }
            masterPassword.value = "";
            busy.value = false;
            phase.value = t("unlock.phase.enter");
        }

        return {
            auth, masterPassword, busy, phase, submit, field,
            canReplaceSentinel, attemptedLen, t,
        };
    },
    template: `
      <div class="d-flex align-items-center justify-content-center" style="height:100vh;">
        <div class="card shadow" style="width:100%; max-width:380px;">
          <div class="card-body p-4">
            <div class="pwm-auth-brand">
              <img src="./assets/mark.svg" alt="" width="26" height="26">
              <span>{{ t("app.title") }}</span>
            </div>
            <h4 class="card-title text-center mb-3">
              <i class="bi bi-unlock me-2"></i>{{ t("unlock.title") }}
            </h4>
            <p class="text-secondary small text-center mb-3">
              {{ t("unlock.descriptionPrefix") }}
              <em>{{ t("unlock.descriptionEm") }}</em>
              {{ t("unlock.descriptionSuffix") }}
            </p>
            <form @submit.prevent="submit">
              <div class="mb-2">
                <label class="form-label">{{ t("unlock.masterPasswordLabel") }}</label>
                <input type="password" class="form-control" v-model="masterPassword"
                       ref="field" autofocus
                       autocomplete="current-password" :disabled="busy"
                       placeholder="********" required>
              </div>
              <p class="text-secondary small">{{ phase }}</p>
              <div class="d-flex gap-2">
                <button type="submit" class="btn btn-primary flex-fill"
                        :disabled="busy || !masterPassword">
                  {{ busy ? t("unlock.submitting") : t("unlock.submit") }}
                </button>
                <button type="button" class="btn btn-outline-secondary"
                        @click="auth.backToLogin()" :disabled="busy">
                  {{ t("unlock.back") }}
                </button>
              </div>
            </form>
              <p class="form-text text-warning small text-center mb-2" v-if="canReplaceSentinel">
                {{ t("unlock.sentinelHint") }}
              </p>
              <button type="button" class="btn btn-outline-warning w-100 mb-2"
                      v-if="canReplaceSentinel" :disabled="busy || !masterPassword"
                      @click="submit(true)">
                <i class="bi bi-arrow-repeat me-1"></i>{{ t("unlock.sentinelButton") }}
              </button>
              <div v-if="auth.errorMessage" class="alert mt-3 py-2 mb-0"
                   :class="auth.errorTone === 'warning' ? 'alert-warning' : 'alert-danger'">
                {{ auth.errorMessage }}
              </div>
              <p v-if="auth.errorMessage && attemptedLen"
                 class="form-text text-secondary small mt-1 mb-0">
                {{ t("auth.attemptHint", { count: attemptedLen }) }}
              </p>
          </div>
        </div>
      </div>
    `,
};
