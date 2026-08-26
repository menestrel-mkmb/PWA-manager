// Tela de login (senha admin -> JWT httponly)
import { ref } from "vue";
import { useAuthStore } from "../stores/auth.js";

export default {
    name: "LoginView",
    setup() {
        const auth = useAuthStore();
        const password = ref(""); // apenas campo de formulário
        const busy = ref(false);

        async function submit() {
            if (!password.value || busy.value) return;
            busy.value = true;
            try {
                await auth.login(password.value);
            } catch { /* erro já exposto no store */ }
            password.value = ""; // zera imediatamente após uso
            busy.value = false;
        }

        return { auth, password, busy, submit };
    },
    template: `
      <div class="flow-container">
        <h1>🔐 PWA Manager</h1>
        <p>Sessão protegida. Entre com a senha de administrador.</p>

        <form @submit.prevent="submit">
          <label>
            Senha de admin
            <input type="password" v-model="password" autocomplete="current-password"
                   :disabled="busy" placeholder="********" required />
          </label>
          <button type="submit" :disabled="busy || !password" aria-busy="busy">
            {{ busy ? 'Entrando...' : 'Entrar' }}
          </button>
        </form>

        <article v-if="auth.errorMessage" style="border-color: var(--pico-danger);">
          <p><strong>{{ auth.errorMessage }}</strong></p>
        </article>
      </div>
    `,
};
