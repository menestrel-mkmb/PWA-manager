// Tela de unlock: derivação PBKDF2 no browser
import { onMounted, ref } from "vue";
import { useAuthStore } from "../stores/auth.js";
import { trimPasswordEdges } from "../lib/crypto.js";

export default {
    name: "UnlockView",
    setup() {
        const auth = useAuthStore();
        const masterPassword = ref("");
        const busy = ref(false);
        const phase = ref("Digite a master password");
        const field = ref(null);
        // F3: diagnóstico honesto no 401 — quantos caracteres a tentativa tinha.
        const attemptedLen = ref(0);
        // 409 {replacable:true} = sentinela órfã de restore manual antigo:
        // o MESMO valor de senha pode recriar a sentinela sem perda de dados
        // (o cofre continua abrindo — só a confirmação estava faltando).
        const canReplaceSentinel = ref(false);
        let cryptoParams = null;

        async function fetchParams() {
            phase.value = "Carregando parâmetros...";
            const { Api } = await import("../lib/api.js");
            cryptoParams = await Api.get("/config/crypto-params");
            phase.value = "Digite a master password";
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
                phase.value = "Derivando chave (PBKDF2)...";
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
            phase.value = "Digite a master password";
        }

        return { auth, masterPassword, busy, phase, submit, field, canReplaceSentinel, attemptedLen };
    },
    template: `
      <div class="d-flex align-items-center justify-content-center" style="height:100vh;">
        <div class="card shadow" style="width:100%; max-width:380px;">
          <div class="card-body p-4">
            <h4 class="card-title text-center mb-3">
              <i class="bi bi-unlock me-2"></i>Desbloquear sessão
            </h4>
            <p class="text-secondary small text-center mb-3">
              A chave AES é derivada <em>neste navegador</em> e nunca sai dele em texto puro.
            </p>
            <form @submit.prevent="submit">
              <div class="mb-2">
                <label class="form-label">Master password</label>
                <input type="password" class="form-control" v-model="masterPassword"
                       ref="field" autofocus
                       autocomplete="current-password" :disabled="busy"
                       placeholder="********" required>
              </div>
              <p class="text-secondary small">{{ phase }}</p>
              <div class="d-flex gap-2">
                <button type="submit" class="btn btn-primary flex-fill"
                        :disabled="busy || !masterPassword">
                  {{ busy ? 'Derivando...' : 'Desbloquear' }}
                </button>
                <button type="button" class="btn btn-outline-secondary"
                        @click="auth.backToLogin()" :disabled="busy">
                  Voltar
                </button>
              </div>
            </form>
              <p class="form-text text-warning small text-center mb-2" v-if="canReplaceSentinel">
                Primeira execução / sentinela ausente: se a senha estiver
                certa, ela será confirmada agora (sem tocar nos arquivos).
              </p>
              <button type="button" class="btn btn-outline-warning w-100 mb-2"
                      v-if="canReplaceSentinel" :disabled="busy || !masterPassword"
                      @click="submit(true)">
                <i class="bi bi-arrow-repeat me-1"></i>Confirmar / substituir sentinela
              </button>
              <div v-if="auth.errorMessage" class="alert alert-danger mt-3 py-2 mb-0">
                {{ auth.errorMessage }}
              </div>
              <p v-if="auth.errorMessage && attemptedLen"
                 class="form-text text-secondary small mt-1 mb-0">
                Tentativa: {{ attemptedLen }} caracteres — se colou, confira o
                conteúdo do campo (quebras de linha nas pontas são removidas).
              </p>
          </div>
        </div>
      </div>
    `,
};
