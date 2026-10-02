// Fase 11 (F11-E1): opcional "criptografar tudo ao encerrar sessão"
import { useDashboardStore } from "../stores/dashboard.js";

export default {
    name: "LockOnLogoutToggle",
    setup() {
        const store = useDashboardStore();

        async function onChange(ev) {
            try {
                await store.setLockOnLogout(ev.target.checked);
            } catch (e) {
                store.pushToast(`Falha ao alternar lock no logout: ${e.message}`, "danger");
                ev.target.checked = !ev.target.checked;
            }
        }

        return { store, onChange };
    },
    template: `
      <div class="form-check form-switch text-white mb-0"
           title="Cifra todos os perfis quando a sessão é encerrada/PC desliga.">
        <input class="form-check-input" type="checkbox" role="switch"
               :checked="store.lockOnLogout"
               @change="onChange" id="lockLogoutSwitch">
        <label class="form-check-label small" for="lockLogoutSwitch">
          <i class="bi bi-shield-lock me-1"></i>{{ store.lockOnLogout ? 'Cifra ao sair' : 'Sem cifra ao sair' }}
        </label>
      </div>
    `,
};
