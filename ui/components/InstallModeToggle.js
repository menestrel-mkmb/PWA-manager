// Modo instalação com feedback imediato (estado vem sempre do servidor)
import { watch } from "vue";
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
                ev.target.checked = !ev.target.checked; // rollback visual
            }
        }

        return { store, onChange };
    },
    template: `
      <label style="display:flex; align-items:center; gap:0.5rem; margin:0;">
        <input type="checkbox" role="switch"
               :checked="store.installMode"
               @change="onChange" />
        <small>Modo instalação</small>
      </label>
    `,
};
