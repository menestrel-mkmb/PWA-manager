// Toggle de modo instalação
import { useDashboardStore } from "../stores/dashboard.js";

export default {
    name: "InstallModeToggle",
    setup() {
        const store = useDashboardStore();

        async function onChange(ev) {
            try {
                await store.setInstallMode(ev.target.checked);
            } catch (e) {
                store.pushToast(`Falha ao alternar modo instalação: ${e.message}`, "danger");
                ev.target.checked = !ev.target.checked;
            }
        }

        return { store, onChange };
    },
    template: `
      <div class="form-check form-switch text-white mb-0">
        <input class="form-check-input" type="checkbox" role="switch"
               :checked="store.installMode"
               :disabled="store.currentMode === 'edit' || store.activity.running"
               @change="onChange" id="installSwitch">
        <label class="form-check-label small" for="installSwitch">
          <span v-if="store.activity.running"
                class="spinner-border spinner-border-sm me-1"
                role="status" aria-label="Aplicando..."></span>
          {{ store.installMode ? 'Instalação' : 'Normal' }}
        </label>
      </div>
    `,
};
