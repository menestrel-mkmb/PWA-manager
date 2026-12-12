// Tela de login (senha admin -> sessão)
import { onMounted, ref } from "vue";
import { useAuthStore } from "../stores/auth.js";
import { trimPasswordEdges } from "../lib/crypto.js";

export default {
    name: "LoginView",
    setup() {
        const auth = useAuthStore();
        const password = ref("");
        const busy = ref(false);
        const field = ref(null);
        // F3: diagnóstico honesto no 401 — quantos caracteres a tentativa tinha.
        const attemptedLen = ref(0);

        // Foco automático no mount: a view é montada/desmontada dinamicamente
        // (troca de view), então o atributo `autofocus` sozinho não garante —
        // e sem foco o Enter não dispara o submit do form.
        onMounted(() => field.value?.focus());

        async function submit() {
            if (!password.value || busy.value) return;
            busy.value = true;
            attemptedLen.value = password.value.length;
            try { await auth.login(trimPasswordEdges(password.value)); }
            catch { /* erro no store */ }
            password.value = "";
            busy.value = false;
        }

        return { auth, password, busy, submit, field, attemptedLen };
    },
    template: `
      <div class="d-flex align-items-center justify-content-center" style="height:100vh;">
        <div class="card shadow" style="width:100%; max-width:380px;">
          <div class="card-body p-4">
            <h4 class="card-title text-center mb-4">
              <i class="bi bi-shield-lock me-2"></i>PWA Manager
            </h4>
            <form @submit.prevent="submit">
              <div class="mb-3">
                <label class="form-label">Senha de administrador</label>
                <input type="password" class="form-control" v-model="password"
                       ref="field" autofocus
                       autocomplete="current-password" :disabled="busy"
                       placeholder="********" required>
              </div>
              <button type="submit" class="btn btn-primary w-100" :disabled="busy || !password">
                {{ busy ? 'Entrando...' : 'Entrar' }}
              </button>
            </form>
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
