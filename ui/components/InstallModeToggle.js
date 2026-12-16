// Toggle de modo instalação
import { useDashboardStore } from "../stores/dashboard.js";
import { t } from "../lib/i18n.js";

export default {
    name: "InstallModeToggle",
    setup() {
        const store = useDashboardStore();

        async function onChange(ev) {
            try {
                await store.setInstallMode(ev.target.checked);
            } catch (e) {
                store.pushToast(
                    t("installMode.error", { error: e.message }), "danger",
                );
                ev.target.checked = !ev.target.checked;
            }
        }

        return { store, onChange, t };
    },
    template: `
      <div class="form-check form-switch text-white mb-0">
        <input class="form-check-input" type="checkbox" role="switch"
               :checked="store.installMode"
               :disabled="store.activity.running"
               @change="onChange" id="installSwitch">
        <label class="form-check-label small" for="installSwitch">
          <span v-if="store.activity.running"
                class="spinner-border spinner-border-sm me-1"
                role="status" :aria-label="t('installMode.applying')"></span>
          {{ store.installMode ? t("installMode.install") : t("installMode.normal") }}
        </label>
      </div>
    `,
};
