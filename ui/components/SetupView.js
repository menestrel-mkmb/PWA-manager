// SetupView — onboarding web (web-first-run Fase C): criação de senha
// única (admin+master), reset de admin (S3/S4), restore de backup com
// cara-crachá de salt (D7) e guias de estado bloqueado (S5/S6).
import { computed, ref, watch } from "vue";
import { useAuthStore } from "../stores/auth.js";
import { Api } from "../lib/api.js";
import { CryptoUtil, trimPasswordEdges } from "../lib/crypto.js";
import { t } from "../lib/i18n.js";
import { scorePassword } from "../lib/strength.js";
import PasswordPairFields from "./PasswordPairFields.js";

// Mesmo helper do CLI (pwm/vault.py: salt[:8].hex()) — "cara-crachá"
function saltFp(saltB64) {
    try {
        const bytes = Uint8Array.from(atob(saltB64), c => c.charCodeAt(0));
        return [...bytes.slice(0, 8)].map(b => b.toString(16).padStart(2, "0")).join("");
    } catch { return "?"; }
}

export default {
    name: "SetupView",
    components: { PasswordPairFields },
    setup() {
        const auth = useAuthStore();

        const tab = ref("password"); // password | restore
        const samePassword = ref(true); // D-d: pré-marcado
        const pwd = ref("");
        const pwd2 = ref("");
        const adminPwd = ref("");
        const adminPwd2 = ref("");
        const masterPwd = ref("");
        const masterPwd2 = ref("");
        const busy = ref(false);
        const phase = ref("");
        const errorMsg = ref("");
        const successMsg = ref("");

        // Restore (etapa herda o contrato D7 do /setup/inspect + restore)
        const bundleFile = ref(null);
        const bundleInfo = ref(null);  // {salt_b64, iterations, …} do inspect
        const localSaltFp = ref(null);
        const restorePwd = ref("");
        const restoreBusy = ref(false);
        const restoreError = ref("");
        const restoreSuccess = ref("");

        const boot = computed(() => auth.setupState);
        const bootState = computed(() => boot.value?.state || {});
        const mode = computed(() => boot.value?.mode || "onboarding");
        const vaultPresent = computed(() => !!bootState.value.vault_present);
        const aesTotal = computed(() => {
            const a = bootState.value.archives || {};
            return (a.manager || 0) + (a.real || 0);
        });
        const encryptedProfiles = computed(() => aesTotal.value > 0);

        const meter = computed(() => scorePassword(pwd.value));
        const meterAdmin = computed(() => scorePassword(adminPwd.value));
        const meterMaster = computed(() => scorePassword(masterPwd.value));

        const passwordFormOk = computed(() => {
            if (samePassword.value) {
                return meter.value.ok && pwd.value === pwd2.value && pwd.value !== "";
            }
            return meterAdmin.value.ok && meterMaster.value.ok
                && adminPwd.value === adminPwd2.value
                && masterPwd.value === masterPwd2.value
                && adminPwd.value !== "" && masterPwd.value !== "";
        });

        // Guia de estado bloqueado (nunca oferece "continuar")
        const guide = computed(() => {
            if (mode.value !== "blocked") return null;
            if (!vaultPresent.value && aesTotal.value > 0) {
                return {
                    title: t("setup.blocked.vaultMissing.title"),
                    body: t("setup.blocked.vaultMissing.body"),
                };
            }
            return {
                title: t("setup.blocked.incomplete.title"),
                body: t("setup.blocked.incomplete.body"),
            };
        });

        async function submitPassword() {
            if (busy.value || !passwordFormOk.value) return;
            busy.value = true;
            errorMsg.value = "";
            successMsg.value = "";
            try {
                // F2 (plano change-master-password-cycle-v2): trim de \r\n
                // nas pontas — nunca espaços (senha legítima pode contê-los).
                const admin = trimPasswordEdges(
                    samePassword.value ? pwd.value : adminPwd.value,
                );
                const master = trimPasswordEdges(
                    samePassword.value ? pwd.value : masterPwd.value,
                );
                let params;
                if (!vaultPresent.value) {
                    phase.value = t("setup.phase.creatingVault");
                    const res = await Api.post("/setup/initialize", {
                        admin_password: admin,
                    });
                    params = res.crypto_params;
                } else {
                    phase.value = t("setup.phase.writingAdmin");
                    await Api.post("/setup/admin-password", { admin_password: admin });
                    params = await Api.get("/config/crypto-params");
                }
                phase.value = t("setup.phase.deriving");
                const aesKey = await CryptoUtil.deriveKey(
                    master, params.salt_b64, params.iterations,
                );
                await Api.post("/auth/unlock", {
                    aes_key_b64: CryptoUtil.toBase64(aesKey),
                    confirmed: true,
                });
                await auth.finishUnlock();
            } catch (e) {
                errorMsg.value = e.message;
                phase.value = "";
            }
            busy.value = false;
        }

        // Reset de admin (S3/S4): só o hash muda; login normal em seguida.
        async function submitAdminReset() {
            if (busy.value || !meter.value.ok || pwd.value !== pwd2.value) return;
            busy.value = true;
            errorMsg.value = "";
            try {
                await Api.post("/setup/admin-password", {
                    admin_password: trimPasswordEdges(pwd.value),
                });
                successMsg.value = t("setup.adminReset.success");
            } catch (e) {
                errorMsg.value = e.message;
            }
            busy.value = false;
        }

        async function onBundlePicked(ev) {
            bundleInfo.value = null;
            localSaltFp.value = null;
            restoreError.value = "";
            restoreSuccess.value = "";
            const file = ev.target.files?.[0];
            bundleFile.value = file || null;
            if (!file) return;
            try {
                const fd = new FormData();
                fd.append("bundle", file);
                bundleInfo.value = await Api.request("/setup/inspect", {
                    method: "POST", body: fd, headers: {},
                });
                // Cara-crachá: compara com o salt LOCAL quando há cofre
                const local = await Api.get("/config/crypto-params")
                    .then(p => saltFp(p.salt_b64)).catch(() => null);
                localSaltFp.value = local;
            } catch (e) {
                restoreError.value = e.message;
            }
        }

        const saltMismatch = computed(() => {
            if (!bundleInfo.value || !localSaltFp.value) return false;
            return saltFp(bundleInfo.value.salt_b64) !== localSaltFp.value;
        });

        async function submitRestore() {
            if (restoreBusy.value || !bundleFile.value || !restorePwd.value) return;
            restoreBusy.value = true;
            restoreError.value = "";
            restoreSuccess.value = "";
            try {
                phase.value = t("setup.phase.derivingBackup");
                const aesKey = await CryptoUtil.deriveKey(
                    trimPasswordEdges(restorePwd.value),
                    bundleInfo.value.salt_b64,
                    bundleInfo.value.iterations || 600000,
                );
                const fd = new FormData();
                fd.append("bundle", bundleFile.value);
                fd.append("aes_key_b64", CryptoUtil.toBase64(aesKey));
                await Api.request("/setup/restore-backup", {
                    method: "POST", body: fd, headers: {},
                });
                restoreSuccess.value = t("setup.restoreSuccess");
                // Recarrega a matriz: com vault restaurado o próximo passo é
                // admin-password (S4), não initialize.
                const st = await Api.get("/setup/state");
                auth.setupState = { mode: st.vault_state?.mode ? "admin_reset" : "onboarding", state: st };
                if (!st.admin_hash_present) tab.value = "password";
            } catch (e) {
                restoreError.value = e.message
                    + (e.message.includes("senha") || e.message.includes("salt")
                        ? t("setup.restoreErrorHint")
                        : "");
            }
            restoreBusy.value = false;
            phase.value = "";
        }

        watch(() => auth.setupState, () => {
            pwd.value = pwd2.value = adminPwd.value = adminPwd2.value = "";
            masterPwd.value = masterPwd2.value = "";
            errorMsg.value = successMsg.value = "";
        });

        return {
            auth, tab, samePassword, pwd, pwd2, adminPwd, adminPwd2,
            masterPwd, masterPwd2, busy, phase, errorMsg, successMsg,
            bundleInfo, localSaltFp, restorePwd, restoreBusy, restoreError,
            restoreSuccess, mode, vaultPresent, aesTotal, encryptedProfiles,
            meter, meterAdmin, meterMaster, passwordFormOk, guide,
            saltMismatch,
            submitPassword, submitAdminReset, onBundlePicked, submitRestore,
            saltFp, t,
        };
    },
    template: `
      <div class="d-flex align-items-center justify-content-center py-4"
           style="min-height:100vh;">
        <div class="card shadow" style="width:100%; max-width:520px;">
          <div class="card-body p-4">
            <div class="pwm-auth-brand">
              <img src="./assets/mark.svg" alt="" width="26" height="26">
              <span>{{ t("app.title") }}</span>
            </div>

            <!-- Estado bloqueado (S5/S6): só guia, sem "continuar" -->
            <template v-if="guide">
              <h4 class="card-title text-center mb-3">
                <i class="bi bi-exclamation-triangle me-2"></i>{{ guide.title }}
              </h4>
              <div class="alert alert-danger">{{ guide.body }}</div>
            </template>

            <!-- Reset de admin (S3/S4) -->
            <template v-else-if="mode === 'admin_reset' && !successMsg">
              <h4 class="card-title text-center mb-2">
                <i class="bi bi-person-lock me-2"></i>{{ t("setup.adminReset.title") }}
              </h4>
              <p class="text-secondary small mb-3">{{ t("setup.adminReset.description") }}</p>
              <div v-if="encryptedProfiles" class="alert alert-warning py-2 small">
                {{ t("setup.encryptedProfiles") }}
                <div class="mt-1">{{ t("setup.adminReset.hashOnly") }}</div>
              </div>
              <form @submit.prevent="submitAdminReset">
                <PasswordPairFields v-model="pwd" v-model:second="pwd2"
                                    :label="t('setup.adminReset.newPassword')"
                                    class="mb-3" :disabled="busy" />
                <button type="submit" class="btn btn-primary w-100"
                        :disabled="busy || !meter.ok || pwd !== pwd2 || !pwd">
                  {{ busy ? t("setup.adminReset.saving") : t("setup.adminReset.submit") }}
                </button>
              </form>
              <div v-if="errorMsg" class="alert alert-danger mt-3 py-2 mb-0">
                {{ errorMsg }}
              </div>
            </template>

            <template v-else-if="mode === 'admin_reset' && successMsg">
              <div class="alert alert-success">{{ successMsg }}</div>
              <button class="btn btn-primary w-100" @click="auth.backToLogin()">
                {{ t("setup.goToLogin") }}
              </button>
            </template>

            <!-- Onboarding (S1, ou S4 pós-restore) -->
            <template v-else>
              <h4 class="card-title text-center mb-2">
                {{ t("setup.title") }}
              </h4>
              <p class="text-secondary small text-center mb-3">{{ t("setup.intro") }}</p>

              <ul class="nav nav-pills nav-fill mb-3">
                <li class="nav-item">
                  <button class="nav-link py-1" :class="{ active: tab === 'password' }"
                          @click="tab = 'password'">{{ t("setup.tab.createPassword") }}</button>
                </li>
                <li class="nav-item">
                  <button class="nav-link py-1" :class="{ active: tab === 'restore' }"
                          @click="tab = 'restore'">{{ t("setup.tab.restoreBackup") }}</button>
                </li>
              </ul>

              <div v-if="tab === 'password' && encryptedProfiles"
                   class="alert alert-warning">
                <div><strong>{{ t("setup.encryptedProfiles") }}</strong></div>
                <div class="small mt-1">{{ t("setup.encrypted.warning") }}</div>
              </div>

              <form v-if="tab === 'password' && !encryptedProfiles"
                    @submit.prevent="submitPassword">
                <div class="form-check mb-3">
                  <input class="form-check-input" type="checkbox"
                         id="same-pwd" v-model="samePassword">
                  <label class="form-check-label" for="same-pwd">
                    {{ t("setup.samePassword") }}
                    <span class="badge bg-primary">{{ t("setup.recommended") }}</span>
                  </label>
                </div>

                <PasswordPairFields v-if="samePassword"
                                    v-model="pwd" v-model:second="pwd2"
                                    :label="t('setup.singlePassword')"
                                    class="mb-3" :disabled="busy" />

                <template v-else>
                  <PasswordPairFields v-model="adminPwd"
                                      v-model:second="adminPwd2"
                                      :label="t('setup.adminPassword')"
                                      :confirm-label="t('setup.confirmAdminPassword')"
                                      class="mb-2" :disabled="busy" />
                  <PasswordPairFields v-model="masterPwd"
                                      v-model:second="masterPwd2"
                                      :label="t('setup.masterPassword')"
                                      :confirm-label="t('setup.confirmMasterPassword')"
                                      class="mb-3" :disabled="busy" />
                </template>

                <button type="submit" class="btn btn-primary w-100"
                        :disabled="busy || !passwordFormOk">
                  {{ busy ? (phase || t("common.processing")) : t("setup.createAndEnter") }}
                </button>
              </form>

              <div v-if="tab === 'restore'">
                <div class="mb-2">
                  <label class="form-label">{{ t("setup.backupFile") }}</label>
                  <input type="file" class="form-control" accept=".gz,.tar.gz"
                         :disabled="restoreBusy" @change="onBundlePicked">
                </div>

                <div v-if="bundleInfo" class="alert alert-info py-2 small">
                  <div><strong>{{ t("setup.backupFingerprint") }}</strong>
                    <code>{{ saltFp(bundleInfo.salt_b64) }}</code></div>
                  <div v-if="localSaltFp">
                    <strong>{{ t("setup.localFingerprint") }}</strong> <code>{{ localSaltFp }}</code>
                  </div>
                  <div v-if="saltMismatch" class="text-warning mt-1">
                    <i class="bi bi-exclamation-triangle me-1"></i>
                    {{ t("setup.saltMismatch") }}
                  </div>
                </div>

                <div class="mb-2">
                  <label class="form-label">{{ t("setup.backupPassword") }}</label>
                  <input type="password" class="form-control" v-model="restorePwd"
                         autocomplete="off" :disabled="restoreBusy"
                         placeholder="********" required>
                </div>
                <p class="form-text mb-3">{{ t("setup.changePasswordHint") }}</p>
                <button class="btn btn-primary w-100"
                        :disabled="restoreBusy || !bundleInfo || !restorePwd"
                        @click="submitRestore">
                  {{ restoreBusy ? t("setup.restoring") : t("setup.restoreBackup") }}
                </button>
              </div>

              <div v-if="errorMsg" class="alert alert-danger mt-3 py-2 mb-0">
                {{ errorMsg }}
              </div>
              <div v-if="restoreError" class="alert alert-danger mt-3 py-2 mb-0">
                {{ restoreError }}
              </div>
              <div v-if="restoreSuccess" class="alert alert-success mt-3 py-2 mb-0">
                {{ restoreSuccess }}
              </div>
            </template>

          </div>
        </div>
      </div>
    `,
};
