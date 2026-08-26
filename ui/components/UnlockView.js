// Tela de unlock: derivação PBKDF2 no BROWSER com salt do backend
import { onMounted, ref } from "vue";
import { useAuthStore } from "../stores/auth.js";

export default {
    name: "UnlockView",
    setup() {
        const auth = useAuthStore();
        const masterPassword = ref("");
        const busy = ref(false);
        const phase = ref("Digite a master password");
        let cryptoParams = null;

        async function fetchCryptoParams() {
            phase.value = "Carregando parâmetros...";
            const params = await (await import("../lib/api.js")).Api
                .get("/config/crypto-params");
            cryptoParams = params;
            phase.value = "Digite a master password";
        }

        onMounted(() => {
            // pré-busca dos parâmetros enquanto o usuário digita
            fetchCryptoParams().catch(() => {});
        });

        async function submit() {
            if (!masterPassword.value || busy.value) return;
            busy.value = true;
            try {
                if (!cryptoParams) await fetchCryptoParams();
                phase.value = "Derivando chave (PBKDF2)...";
                await auth.unlock(masterPassword.value);
            } catch { /* erro no store */ }
            masterPassword.value = "";  // zero imediato; nunca em reactive state
            busy.value = false;
            phase.value = "Digite a master password";
        }

        return { auth, masterPassword, busy, phase, submit };
    },
    template: `
      <div class="flow-container">
        <h1>🔓 Desbloquear sessão</h1>
        <p>A chave AES será derivada <em>neste navegador</em> e nunca sai dele em texto puro.</p>

        <form @submit.prevent="submit">
          <label>
            Master password
            <input type="password" v-model="masterPassword"
                   autocomplete="current-password"
                   :disabled="busy" placeholder="********" required />
          </label>
          <p><small>{{ phase }}</small></p>
          <div class="actions">
            <button type="submit" :disabled="busy || !masterPassword" :aria-busy="busy">
              {{ busy ? 'Derivando...' : 'Desbloquear' }}
            </button>
            <button type="button" class="outline" @click="auth.state = 'login'"
                    :disabled="busy">Voltar</button>
          </div>
        </form>

        <article v-if="auth.errorMessage" style="border-color: var(--pico-danger);">
          <p><strong>{{ auth.errorMessage }}</strong></p>
        </article>
      </div>
    `,
};
