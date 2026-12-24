// Configuração → Backups: Cópias de Quarentena (listar/restaurar/apagar)
// e inventário somente leitura das cópias legadas.
import { computed, onMounted, ref } from "vue";
import { useDashboardStore } from "../stores/dashboard.js";
import { useDialogStore } from "../stores/dialog.js";
import { t } from "../lib/i18n.js";
import {
    STATUS_KEYS, TYPE_KEYS, formatBytes,
} from "../lib/recovery.js";

export default {
    name: "ConfigBackupsView",
    setup() {
        const store = useDashboardStore();
        const dialog = useDialogStore();
        const busy = ref("");

        const items = computed(() => store.backups?.items || []);
        const legacy = computed(() => store.backups?.legacy || []);
        const totalBytes = computed(() => store.backups?.total_bytes || 0);
        const legacyBytes = computed(() => store.backups?.legacy_total_bytes || 0);

        onMounted(() => store.loadBackups());

        function statusLabel(status) {
            return STATUS_KEYS[status] ? t(STATUS_KEYS[status]) : status;
        }

        function typeLabel(type) {
            return TYPE_KEYS[type] ? t(TYPE_KEYS[type]) : type;
        }

        function originLabel(origin) {
            return t(`backups.origin.${origin}`);
        }

        function displayName(item) {
            return item.entity_name || item.entity_id || t("backups.defaultName");
        }

        function fmtDate(value) {
            if (!value) return "";
            try {
                return new Date(value).toLocaleString();
            } catch {
                return value;
            }
        }

        async function restore(item) {
            if (item.status !== "available") return;
            const ok = await dialog.confirm(
                t("backups.restoreConfirm", { name: displayName(item) }),
                { label: t("backups.restore"), title: t("backups.restore") },
            );
            if (!ok) return;
            busy.value = item.id;
            try {
                await store.restoreBackup(item.id, displayName(item));
            } finally {
                busy.value = "";
            }
        }

        async function remove(item) {
            const missing = item.status !== "available";
            const ok = await dialog.confirm(
                t("backups.deleteConfirm", { name: displayName(item) }),
                {
                    danger: true,
                    label: missing
                        ? t("backups.removeReference")
                        : t("backups.delete"),
                },
            );
            if (!ok) return;
            busy.value = item.id;
            try {
                await store.deleteBackup(item.id);
            } finally {
                busy.value = "";
            }
        }

        async function deleteOld() {
            busy.value = "__old__";
            try {
                const preview = await store.deleteOldBackups(true);
                if (!preview?.count) {
                    store.pushToast(t("backups.deleteOldNone"));
                    return;
                }
                const ok = await dialog.confirm(
                    t("backups.deleteOldConfirm", {
                        count: preview.count,
                        size: formatBytes(preview.size_bytes),
                    }),
                    { danger: true, label: t("backups.deleteOld") },
                );
                if (!ok) return;
                await store.deleteOldBackups(false);
            } finally {
                busy.value = "";
            }
        }

        return {
            store, busy, items, legacy, totalBytes, legacyBytes,
            statusLabel, typeLabel, originLabel, displayName, fmtDate,
            restore, remove, deleteOld, formatBytes, t,
        };
    },
    template: `
      <div class="p-3 overflow-auto" style="height:100%;">
        <div class="mx-auto" style="max-width:900px;">
          <div class="d-flex flex-wrap align-items-center gap-2 mb-1">
            <h5 class="mb-0">
              <i class="bi bi-archive me-2"></i>{{ t("backups.title") }}
            </h5>
            <span class="badge bg-secondary ms-auto">
              {{ t("backups.total", { size: formatBytes(totalBytes) }) }}
            </span>
          </div>
          <p class="small text-secondary">{{ t("backups.description") }}</p>

          <div v-if="store.backupsLoading" class="text-secondary py-4 text-center">
            {{ t("backups.loading") }}
          </div>

          <template v-else>
            <div class="d-flex justify-content-end mb-2">
              <button type="button" class="btn btn-sm btn-outline-danger"
                      :disabled="busy !== '' || !items.length"
                      @click="deleteOld">
                <i class="bi bi-trash me-1"></i>{{ t("backups.deleteOld") }}
              </button>
            </div>

            <p v-if="!items.length" class="text-secondary py-3">
              {{ t("backups.empty") }}
            </p>

            <div v-for="item in items" :key="item.id"
                 class="card shadow-sm mb-3">
              <div class="card-body py-2 px-3">
                <div class="d-flex flex-wrap align-items-center gap-2 mb-1">
                  <h6 class="mb-0">{{ displayName(item) }}</h6>
                  <span class="badge"
                        :class="item.status === 'available'
                            ? 'bg-success' : 'bg-danger text-light'">
                    {{ statusLabel(item.status) }}
                  </span>
                  <span class="badge bg-secondary">{{ typeLabel(item.anomaly_type) }}</span>
                  <span class="badge bg-outline-secondary">{{ originLabel(item.origin) }}</span>
                </div>
                <p class="small text-secondary mb-1">
                  {{ fmtDate(item.created_at) }}
                  <span class="ms-2">{{ formatBytes(item.size_bytes) }}</span>
                </p>
                <p class="small mb-1">
                  <strong>{{ t("backups.path") }}</strong>
                  <code style="word-break:break-all;">{{ item.path }}</code>
                </p>
                <p v-if="item.restored_at" class="small text-success mb-1">
                  {{ t("backups.restoredAt", { ts: fmtDate(item.restored_at) }) }}
                </p>
                <div class="d-flex flex-wrap gap-2">
                  <button v-if="item.status === 'available'" type="button"
                          class="btn btn-sm btn-primary"
                          :disabled="busy !== ''"
                          @click="restore(item)">
                    <i class="bi bi-arrow-counterclockwise me-1"></i>
                    {{ t("backups.restore") }}
                  </button>
                  <button type="button" class="btn btn-sm btn-outline-danger"
                          :disabled="busy !== ''"
                          @click="remove(item)">
                    <i class="bi bi-trash me-1"></i>
                    {{ item.status === "available"
                        ? t("backups.delete") : t("backups.removeReference") }}
                  </button>
                </div>
              </div>
            </div>

            <h6 class="small text-uppercase text-secondary mt-4">
              <i class="bi bi-clock-history me-1"></i>{{ t("backups.legacyTitle") }}
            </h6>
            <p class="small text-secondary">{{ t("backups.legacyHelp") }}</p>
            <p v-if="!legacy.length" class="small text-secondary">
              {{ t("backups.legacyEmpty") }}
            </p>
            <div v-if="legacy.length" class="card shadow-sm mb-3">
              <div v-for="entry in legacy" :key="entry.name" class="app-row">
                <span class="app-name">{{ entry.name }}</span>
                <code class="small text-secondary">{{ entry.path }}</code>
                <span class="small text-secondary ms-auto">
                  {{ entry.entries }}
                </span>
                <span class="badge bg-secondary">{{ formatBytes(entry.size_bytes) }}</span>
              </div>
              <div class="px-3 py-2 small text-secondary">
                {{ t("backups.total", { size: formatBytes(legacyBytes) }) }}
              </div>
            </div>
          </template>
        </div>
      </div>
    `,
};
