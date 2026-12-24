// Recuperação: relatório de auto-resoluções + decisões manuais + backups.
import { computed, onMounted, ref } from "vue";
import { Api } from "../lib/api.js";
import { t } from "../lib/i18n.js";
import {
    AUTO_ACTION_KEYS, DESC_KEYS, IMPACT_KEYS, STATUS_KEYS, TYPE_KEYS,
} from "../lib/recovery.js";
import { useAuthStore } from "../stores/auth.js";
import { useDashboardStore } from "../stores/dashboard.js";
import { useDialogStore } from "../stores/dialog.js";

function actionKey(type, action) {
    switch (type) {
        case "unmanaged_decrypted":
            return action === "import"
                ? "recovery.action.importPersona"
                : "recovery.action.archiveEncrypt";
        case "orphan_archive":
            return "recovery.action.moveBackups";
        case "missing_profile":
            return action === "relink"
                ? "recovery.action.relinkFolder"
                : action === "restore_archive"
                    ? "recovery.action.restoreAes"
                    : "recovery.action.forgetPersona";
        case "config_drift":
            return action === "regenerate"
                ? "recovery.action.regenerateDb"
                : "recovery.action.restoreSnapshot";
        case "pending_decrypt":
            return "recovery.action.keepArchive";
        case "desktop_visibility_drift":
            return "recovery.action.reapplyVisibility";
        case "real_pending_decrypt":
            return "recovery.action.quarantineSensitive";
        case "real_missing_profile":
            return "recovery.action.removeDb";
        case "catalog_drift":
            return "recovery.action.reapplyCatalog";
        default:
            return "recovery.action.moveBackups";
    }
}

export default {
    name: "RecoveryView",
    setup() {
        const auth = useAuthStore();
        const dashboard = useDashboardStore();
        const dialog = useDialogStore();
        const manifest = ref({
            anomalies: [], auto_resolved: [], report_pending: false, backup_issues: [],
        });
        const resolvedIds = ref(new Set());
        const busyId = ref("");
        const loadError = ref("");

        async function loadManifest() {
            try {
                manifest.value = await Api.get("/recovery/manifest");
            } catch (e) {
                loadError.value = e.message;
            }
        }

        onMounted(loadManifest);

        function keyOf(anomaly) {
            return anomaly.type + ":" + anomaly.entity_id;
        }

        function busyKey(a) {
            return keyOf(a);
        }

        function isResolved(anomaly) {
            return resolvedIds.value.has(keyOf(anomaly));
        }

        const pendingAnomalies = computed(() =>
            (manifest.value.anomalies || []).filter(a => !isResolved(a)),
        );
        const hasUnresolved = computed(() => pendingAnomalies.value.length > 0);

        function actionsFor(anomaly) {
            switch (anomaly.type) {
                case "unmanaged_decrypted":
                    return [
                        { action: "import", cls: "primary" },
                        { action: "archive", cls: "outline-secondary" },
                    ];
                case "missing_profile":
                    return [
                        { action: "relink", cls: "primary" },
                        { action: "restore_archive", cls: "outline-secondary" },
                        { action: "forget", cls: "outline-danger" },
                    ];
                case "real_missing_profile":
                    return [{ action: "forget", cls: "outline-danger" }];
                case "config_drift":
                    return [{ action: "regenerate", cls: "primary" }];
                case "pending_decrypt":
                case "real_pending_decrypt":
                    return [{ action: "quarantine", cls: "primary" }];
                case "desktop_visibility_drift":
                    return [{ action: "reapply", cls: "primary" }];
                case "catalog_drift":
                    return [{ action: "reapply", cls: "primary" }];
                case "orphan_archive":
                    return [{ action: "archive", cls: "primary" }];
                default:
                    return [];
            }
        }

        function actionLabel(anomaly, action) {
            return t(actionKey(anomaly.type, action));
        }

        function actionImpact(anomaly, action) {
            const key = `recovery.actionImpact.${anomaly.type}.${action}`;
            return t(key);
        }

        function typeLabel(type) {
            return TYPE_KEYS[type] ? t(TYPE_KEYS[type]) : type;
        }

        function descLabel(type) {
            return DESC_KEYS[type] ? t(DESC_KEYS[type]) : "";
        }

        function autoActionLabel(action) {
            return AUTO_ACTION_KEYS[action] ? t(AUTO_ACTION_KEYS[action]) : action;
        }

        function impactLabel(impact) {
            return IMPACT_KEYS[impact] ? t(IMPACT_KEYS[impact]) : impact;
        }

        function backupStatusLabel(status) {
            return STATUS_KEYS[status] ? t(STATUS_KEYS[status]) : t("recovery.backupStatus.none");
        }

        function entityName(anomaly) {
            return anomaly.subject?.name || anomaly.entity_id;
        }

        function subjectDetails(anomaly) {
            const sites = anomaly.subject?.sites || [];
            if (!sites.length) return "";
            return sites.map(s => s.name + (s.url ? ` (${s.url})` : "")).join(", ");
        }

        async function postResolve(anomaly, action, target) {
            busyId.value = busyKey(anomaly);
            try {
                await Api.post("/recovery/resolve", {
                    type: anomaly.type,
                    entity_id: anomaly.entity_id,
                    action,
                    target,
                });
                resolvedIds.value.add(keyOf(anomaly));
                return true;
            } catch (e) {
                await dialog.alert(t("recovery.resolveFailed", { error: e.message }));
                return false;
            } finally {
                busyId.value = "";
            }
        }

        async function resolve(anomaly, action) {
            if (anomaly.type === "missing_profile" && action === "relink") {
                const target = await dialog.prompt(t("recovery.relinkPrompt"));
                if (!target) return;
                await postResolve(anomaly, action, target);
                return;
            }
            const destructive = action === "forget";
            if (destructive) {
                const impact = actionImpact(anomaly, action);
                const ok = await dialog.confirm(
                    impact,
                    { danger: true, label: actionLabel(anomaly, action) },
                );
                if (!ok) return;
            }
            await postResolve(anomaly, action);
        }

        async function acknowledge() {
            if (!manifest.value.report_pending) return;
            try {
                await Api.post("/recovery/report/ack");
                manifest.value.report_pending = false;
            } catch (e) {
                await dialog.alert(t("recovery.resolveFailed", { error: e.message }));
            }
        }

        async function finishRecovery() {
            if (hasUnresolved.value) return;
            await acknowledge();
            try {
                const result = await Api.post("/recovery/finalize");
                if (result.requires_auth) {
                    resolvedIds.value = new Set();
                    await loadManifest();
                    return;
                }
            } catch (e) {
                await dialog.alert(t("recovery.resolveFailed", { error: e.message }));
                return;
            }
            dashboard.load();
            auth.state = "dashboard";
        }

        async function goBackups() {
            await acknowledge();
            dashboard.mainTab = "config";
            dashboard.selectConfigPage("backups");
            dashboard.load();
            auth.state = "dashboard";
        }

        return {
            auth, manifest, resolvedIds, busyId, loadError,
            hasUnresolved, pendingAnomalies, isResolved, busyKey, actionsFor,
            actionLabel, actionImpact, typeLabel, descLabel, autoActionLabel,
            impactLabel, backupStatusLabel, entityName, subjectDetails,
            resolve, finishRecovery, goBackups, t,
        };
    },
    template: `
      <div class="d-flex align-items-center justify-content-center" style="height:100vh;">
        <div class="card shadow" style="width:100%; max-width:760px; max-height:92vh; overflow-y:auto;">
          <div class="card-body p-4">
            <div class="pwm-auth-brand pwm-auth-brand--start">
              <img src="./assets/mark.svg" alt="" width="26" height="26">
              <span>{{ t("app.title") }}</span>
            </div>
            <h4 class="card-title mb-3">
              <i class="bi bi-exclamation-triangle text-warning me-2"></i>{{ t("recovery.title") }}
            </h4>
            <p class="text-secondary small">{{ t("recovery.description") }}</p>

            <div v-if="loadError" class="alert alert-danger py-2">{{ loadError }}</div>

            <div v-if="manifest.auto_resolved?.length" class="mb-4">
              <h6 class="text-uppercase text-secondary small">{{ t("recovery.autoTitle") }}</h6>
              <div v-for="a in manifest.auto_resolved" :key="a.id"
                   class="card mb-3 border-success">
                <div class="card-body py-2 px-3">
                  <div class="d-flex flex-wrap align-items-center gap-2 mb-1">
                    <h6 class="card-title mb-0">{{ a.entity_name || a.entity_id }}</h6>
                    <span class="badge bg-success">{{ typeLabel(a.type) }}</span>
                  </div>
                  <p class="small text-secondary mb-1">{{ descLabel(a.type) }}</p>
                  <p class="small mb-1">
                    <strong>{{ t("recovery.actionTaken") }}</strong>
                    {{ autoActionLabel(a.action) }}
                  </p>
                  <p class="small mb-1">
                    <strong>{{ t("recovery.impact") }}</strong> {{ impactLabel(a.impact) }}
                  </p>
                  <p v-if="a.quarantine_id" class="small mb-1">
                    <strong>{{ t("recovery.backupPath") }}</strong>
                    <code style="word-break:break-all;">{{ a.quarantine_path || a.quarantine_id }}</code>
                    <span class="badge ms-1"
                          :class="a.quarantine_status === 'available' ? 'bg-secondary' : 'bg-danger text-light'">
                      {{ backupStatusLabel(a.quarantine_status) }}
                    </span>
                  </p>
                  <p v-else class="small text-secondary mb-1">{{ t("recovery.backupStatus.none") }}</p>
                </div>
              </div>
            </div>

            <div v-if="manifest.backup_issues?.length" class="alert alert-warning py-2">
              <h6 class="alert-heading mb-1">{{ t("recovery.backupIssuesTitle") }}</h6>
              <p class="small mb-1">{{ t("recovery.backupIssuesHelp") }}</p>
              <ul class="small mb-0">
                <li v-for="b in manifest.backup_issues" :key="b.id">
                  {{ b.entity_name || b.entity_id }} — {{ backupStatusLabel(b.status) }}
                  <code>{{ b.path }}</code>
                </li>
              </ul>
            </div>

            <div v-if="pendingAnomalies.length" class="mb-2">
              <h6 class="text-uppercase text-secondary small">{{ t("recovery.manualTitle") }}</h6>
              <div v-for="a in pendingAnomalies" :key="keyOf(a)"
                   class="card mb-3" :class="isResolved(a) ? 'border-success' : 'border-warning'">
                <div class="card-body py-2 px-3">
                  <div class="d-flex flex-wrap align-items-center gap-2 mb-1">
                    <h6 class="card-title mb-0">{{ entityName(a) }}</h6>
                    <span class="badge bg-warning text-dark">{{ typeLabel(a.type) }}</span>
                  </div>
                  <p class="small text-secondary mb-1">{{ descLabel(a.type) }}</p>
                  <p v-if="subjectDetails(a)" class="small mb-1">{{ subjectDetails(a) }}</p>
                  <p v-if="a.auto_failure" class="small text-danger mb-1">
                    {{ t("recovery.autoFailure", { error: a.auto_failure }) }}
                  </p>
                  <p v-if="a.auto_paused" class="small text-warning-emphasis mb-1">
                    {{ t("recovery.autoPaused") }}
                  </p>

                  <details class="small mb-2">
                    <summary>{{ t("common.details") }}</summary>
                    <pre class="small bg-dark text-light p-2 rounded mb-0 mt-1"
                         style="white-space:pre-wrap; word-break:break-all; font-size:0.72rem;">{{ JSON.stringify(a.details) }}</pre>
                    <div class="text-secondary mt-1">{{ t("recovery.entity") }} {{ a.entity_id }}</div>
                  </details>

                  <div v-if="!isResolved(a)" class="d-flex flex-wrap gap-2">
                    <div v-for="act in actionsFor(a)" :key="act.action" class="d-flex flex-column">
                      <button class="btn btn-sm" :class="'btn-' + act.cls"
                              :disabled="busyId === busyKey(a)"
                              @click="resolve(a, act.action)">
                        {{ actionLabel(a, act.action) }}
                      </button>
                      <small class="text-secondary mt-1" style="max-width:15rem;">
                        {{ actionImpact(a, act.action) }}
                      </small>
                    </div>
                  </div>
                  <p v-else class="text-success small mb-0">{{ t("common.resolved") }}</p>
                </div>
              </div>
            </div>

            <div v-if="!manifest.anomalies?.length && !manifest.auto_resolved?.length && !loadError"
                 class="alert alert-success">
              {{ t("recovery.none") }}
            </div>

            <div class="d-flex flex-wrap gap-2 mt-3">
              <button class="btn btn-primary flex-grow-1" @click="finishRecovery"
                      :disabled="hasUnresolved">
                {{ t("recovery.goDashboard") }}
              </button>
              <button class="btn btn-outline-secondary flex-grow-1" @click="goBackups">
                {{ t("recovery.goBackups") }}
              </button>
            </div>
          </div>
        </div>
      </div>
    `,
};
