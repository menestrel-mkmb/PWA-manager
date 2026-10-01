// Tela de unlock: derivação PBKDF2 no browser
import { onMounted, ref } from "vue";
import { useAuthStore } from "../stores/auth.js";

export default {
    name: "UnlockView",
    setup() {
        const auth = useAuthStore();
        const masterPassword = ref("");
        const busy = ref(false);
        const phase = ref("Digite a master password");
        const field = ref(null);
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

        async function submit() {
            if (!masterPassword.value || busy.value) return;
            busy.value = true;
            try {
                if (!cryptoParams) await fetchParams();
                phase.value = "Derivando chave (PBKDF2)...";
                await auth.unlock(masterPassword.value);
            } catch { /* erro no store */ }
            masterPassword.value = "";
            busy.value = false;
            phase.value = "Digite a master password";
        }

        return { auth, masterPassword, busy, phase, submit, field };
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
                        @click="auth.state = 'login'" :disabled="busy">
                  Voltar
                </button>
              </div>
            </form>
            <div v-if="auth.errorMessage" class="alert alert-danger mt-3 py-2 mb-0">
              {{ auth.errorMessage }}
            </div>
          </div>
        </div>
      </div>
    `,
};
