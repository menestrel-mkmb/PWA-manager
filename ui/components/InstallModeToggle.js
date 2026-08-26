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
                alert(`Falha ao alternar modo instalação: ${e.message}`);
                ev.target.checked = !ev.target.checked;
            }
        }

        return { store, onChange };
    },
    template: `
      <div class="form-check form-switch text-white mb-0">
        <input class="form-check-input" type="checkbox" role="switch"
               :checked="store.installMode" :disabled="store.currentMode === 'edit'"
               @change="onChange" id="installSwitch">
        <label class="form-check-label small" for="installSwitch">
          {{ store.installMode ? 'Instalação' : 'Normal' }}
        </label>
      </div>
    `,
};
