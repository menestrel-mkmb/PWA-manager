// Geral (Configuração): cifra ao sair e modo de instalação de add-ons com a
// explicação longa do modo silencioso + policies gerenciadas (backend state).
import { onMounted, ref } from "vue";
import { useDashboardStore } from "../stores/dashboard.js";
import { useDialogStore } from "../stores/dialog.js";
import { t } from "../lib/i18n.js";
import LockOnLogoutToggle from "./LockOnLogoutToggle.js";

export default {
    name: "ConfigGeneralView",
    components: { LockOnLogoutToggle },
    setup() {
        const store = useDashboardStore();
        const dialog = useDialogStore();
        const busy = ref(false);

        async function consentSilent() {
            await store.syncAddonInstallMode();
            if (store.silentConsent) return true;
            const ok = await dialog.confirm(t("addons.silentWarning"), {
                danger: true,
                label: t("addons.consent.understand"),
                cancelLabel: t("addons.consent.cancel"),
            });
            if (!ok) return false;
            try {
                await store.setSilentConsent(true);
            } catch (e) {
                store.pushToast(
                    t("addons.toast.modeFailed", { error: e.message }), "danger",
                );
                return false;
            }
            return true;
        }

        async function toggleMode(mode) {
            if (busy.value) return;
            busy.value = true;
            try {
                await store.syncAddonInstallMode();
                if (mode === store.addonInstallMode) return;
                if (mode === "dialog") {
                    await store.setAddonInstallMode("dialog");
                    return;
                }
                if (await consentSilent()) {
                    await store.setAddonInstallMode("silent");
                }
            } catch (e) {
                store.pushToast(
                    t("addons.toast.modeFailed", { error: e.message }), "danger",
                );
            } finally {
                busy.value = false;
                await store.syncAddonInstallMode();
            }
        }

        onMounted(() => store.syncAddonInstallMode());

        return { store, busy, toggleMode, t };
    },
    template: `
      <div class="p-3 overflow-auto" style="height:100%;">
        <div class="mx-auto" style="max-width:760px;">
          <h5 class="mb-3">
            <i class="bi bi-sliders me-2"></i>{{ t("config.generalTitle") }}
          </h5>

          <div class="card shadow-sm mb-3">
            <div class="card-body">
              <h6 class="card-title">
                <i class="bi bi-shield-lock me-1"></i>{{ t("lockOnLogout.title") }}
              </h6>
              <LockOnLogoutToggle />
            </div>
          </div>

          <div class="card shadow-sm mb-3">
            <div class="card-body">
              <h6 class="card-title">
                <i class="bi bi-puzzle me-1"></i>{{ t("config.addonModeTitle") }}
              </h6>
              <p class="small text-secondary">{{ t("config.addonModeHelp") }}</p>
              <div class="d-flex align-items-center gap-2 flex-wrap mb-2">
                <div class="btn-group btn-group-sm" role="group"
                     :aria-label="t('addons.mode.aria')">
                  <button type="button" class="btn"
                          :class="store.addonInstallMode === 'dialog'
                              ? 'btn-success' : 'btn-outline-success'"
                          :title="t('addons.mode.dialogTitle')"
                          :disabled="busy"
                          @click="toggleMode('dialog')">
                    <i class="bi bi-window-dock me-1"></i>{{ t("addons.mode.dialog") }}
                  </button>
                  <button type="button" class="btn"
                          :class="store.addonInstallMode === 'silent'
                              ? 'btn-warning' : 'btn-outline-warning'"
                          :title="t('addons.mode.silentTitle')"
                          :disabled="busy"
                          @click="toggleMode('silent')">
                    <i class="bi bi-shield-lock me-1"></i>{{ t("addons.mode.silent") }}
                  </button>
                </div>
                <span class="badge"
                      :class="store.silentConsent ? 'bg-success' : 'bg-secondary'">
                  {{ store.silentConsent
                      ? t("config.consentGranted")
                      : t("config.consentNotGranted") }}
                </span>
              </div>
              <p class="small text-secondary mb-0">{{ t("addons.silentWarning") }}</p>
            </div>
          </div>

          <div class="card shadow-sm mb-3">
            <div class="card-body">
              <h6 class="card-title">
                <i class="bi bi-shield-check me-1"></i>{{ t("config.managedPolicies") }}
              </h6>
              <ul v-if="store.addonManagedPolicies.length"
                  class="list-unstyled small mb-0">
                <li v-for="pol in store.addonManagedPolicies" :key="pol.addon_id"
                    class="d-flex align-items-center justify-content-between gap-2 py-1">
                  <code class="text-truncate">{{ pol.addon_id }}</code>
                  <span class="badge flex-shrink-0"
                        :class="pol.active ? 'bg-success' : 'bg-secondary'">
                    {{ pol.active ? t("config.policyActive") : t("config.policyInactive") }}
                  </span>
                </li>
              </ul>
              <p v-else class="small text-secondary mb-0">
                {{ t("config.managedPoliciesEmpty") }}
              </p>
            </div>
          </div>
        </div>
      </div>
    `,
};
