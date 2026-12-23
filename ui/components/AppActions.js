// Ações globais (responsive-ui D4): renderizadas no header desktop ou no
// bottom sheet do modo compacto, com os mesmos handlers da store/auth.
import { nextTick, onMounted, onUnmounted, ref } from "vue";
import { useDashboardStore } from "../stores/dashboard.js";
import { t } from "../lib/i18n.js";
import LocaleSwitch from "./LocaleSwitch.js";
import ThemeSwitch from "./ThemeSwitch.js";
import SecureLockBtn from "./SecureLockBtn.js";

export default {
    name: "AppActions",
    components: { LocaleSwitch, ThemeSwitch, SecureLockBtn },
    props: {
        variant: { type: String, default: "header" }, // header | sheet
        sheetId: { type: String, default: "pwm-actions-sheet" },
    },
    emits: ["close"],
    setup(props, { emit }) {
        const store = useDashboardStore();
        const syncing = ref(false);
        const sheetEl = ref(null);
        let previousFocus = null;

        async function syncSites() {
            syncing.value = true;
            try {
                await store.syncSites();
            } finally {
                syncing.value = false;
            }
        }

        function cancelEdit() {
            emit("close");
            store.exitEditMode();
        }

        function focusables() {
            if (!sheetEl.value) return [];
            return [...sheetEl.value.querySelectorAll(
                'button,[href],input,select,textarea,[tabindex]:not([tabindex="-1"])'
            )].filter(el => !el.disabled && el.offsetParent !== null);
        }

        function onKeydown(e) {
            if (e.key === "Escape") {
                e.preventDefault();
                emit("close");
                return;
            }
            if (e.key !== "Tab") return;
            const nodes = focusables();
            if (!nodes.length) return;
            const first = nodes[0];
            const last = nodes[nodes.length - 1];
            if (e.shiftKey && document.activeElement === first) {
                e.preventDefault();
                last.focus();
            } else if (!e.shiftKey && document.activeElement === last) {
                e.preventDefault();
                first.focus();
            }
        }

        onMounted(() => {
            if (props.variant !== "sheet") return;
            previousFocus = document.activeElement;
            document.addEventListener("keydown", onKeydown);
            nextTick(() => {
                const target = sheetEl.value?.querySelector("[data-autofocus]")
                    || focusables()[0];
                target?.focus();
            });
        });

        onUnmounted(() => {
            if (props.variant !== "sheet") return;
            document.removeEventListener("keydown", onKeydown);
            if (previousFocus && previousFocus.isConnected
                && typeof previousFocus.focus === "function") {
                previousFocus.focus();
            }
        });

        return {
            store, syncing, sheetEl, syncSites, cancelEdit, t,
        };
    },
    template: `
      <div v-if="variant === 'header'" class="d-flex align-items-center gap-3 app-actions-header">
        <button v-if="store.currentMode === 'edit'"
                class="btn btn-sm btn-outline-warning" @click="store.exitEditMode">
          <i class="bi bi-x-lg"></i> {{ t("dashboard.cancelEdit") }}
        </button>
        <button class="btn btn-sm btn-outline-secondary" @click="syncSites" :disabled="syncing">
          <i class="bi" :class="syncing ? 'bi-arrow-clockwise spin' : 'bi-arrow-repeat'"></i>
          {{ syncing ? t("dashboard.syncing") : t("dashboard.sync") }}
        </button>
        <LocaleSwitch />
        <ThemeSwitch />
        <SecureLockBtn />
      </div>

      <div v-else class="actions-sheet-backdrop" @click.self="$emit('close')">
        <div :id="sheetId" ref="sheetEl" class="actions-sheet safe-bottom"
             role="dialog" aria-modal="true" :aria-label="t('common.actions')">
          <div class="sheet-handle" aria-hidden="true"></div>
          <div class="actions-sheet-header">
            <h6 class="mb-0">{{ t("common.actions") }}</h6>
            <button type="button" class="btn btn-sm btn-outline-secondary"
                    :aria-label="t('common.close')" @click="$emit('close')">
              <i class="bi bi-x-lg"></i>
            </button>
          </div>
          <div class="actions-sheet-body">
            <button v-if="store.currentMode === 'edit'"
                    class="btn btn-outline-warning w-100" data-autofocus
                    @click="cancelEdit">
              <i class="bi bi-x-lg"></i> {{ t("dashboard.cancelEdit") }}
            </button>
            <button class="btn btn-primary w-100 actions-primary"
                    :data-autofocus="store.currentMode === 'edit' ? null : ''"
                    @click="syncSites" :disabled="syncing">
              <i class="bi" :class="syncing ? 'bi-arrow-clockwise spin' : 'bi-arrow-repeat'"></i>
              {{ syncing ? t("dashboard.syncing") : t("dashboard.sync") }}
            </button>
            <div class="actions-sheet-row">
              <span class="actions-sheet-label">
                <i class="bi bi-translate me-2"></i>{{ t("common.language") }}
              </span>
              <LocaleSwitch variant="row" />
            </div>
            <div class="actions-sheet-row">
              <span class="actions-sheet-label">
                <i class="bi bi-circle-half me-2"></i>{{ t("common.theme") }}
              </span>
              <ThemeSwitch variant="row" />
            </div>
            <div class="actions-sheet-divider"></div>
            <SecureLockBtn :confirm-lock="true" :block="true" />
          </div>
        </div>
      </div>
    `,
};
