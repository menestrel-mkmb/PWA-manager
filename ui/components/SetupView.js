// SetupView — onboarding web (web-first-run Fase C): criação de senha
// única (admin+master), reset de admin (S3/S4), restore de backup com
// cara-crachá de salt (D7) e guias de estado bloqueado (S5/S6).
import { computed, ref, watch } from "vue";
import { useAuthStore } from "../stores/auth.js";
import { Api } from "../lib/api.js";
import { CryptoUtil, trimPasswordEdges } from "../lib/crypto.js";
import { passwordRequirements, scorePassword } from "../lib/strength.js";
import PasswordRequirements from "./PasswordRequirements.js";

// Mesmo helper do CLI (pwm/vault.py: salt[:8].hex()) — "cara-crachá"
function saltFp(saltB64) {
    try {
        const bytes = Uint8Array.from(atob(saltB64), c => c.charCodeAt(0));
        return [...bytes.slice(0, 8)].map(b => b.toString(16).padStart(2, "0")).join("");
    } catch { return "?"; }
}

export default {
    name: "SetupView",
    components: { PasswordRequirements },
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

        const meter = computed(() => scorePassword(pwd.value));
        const meterAdmin = computed(() => scorePassword(adminPwd.value));
        const meterMaster = computed(() => scorePassword(masterPwd.value));
        // Checklist sempre visível (X vermelho / check verde) por par de
        // senha — mesma fonte do `ok` que trava os botões.
        const reqs = computed(() => passwordRequirements(pwd.value, pwd2.value));
        const reqsAdmin = computed(() =>
            passwordRequirements(adminPwd.value, adminPwd2.value));
        const reqsMaster = computed(() =>
            passwordRequirements(masterPwd.value, masterPwd2.value));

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
                    title: "Bloqueio: cofre ausente com arquivos protegidos",
                    body: "O vault.json está ausente, mas existem arquivos "
                        + ".aes criptografados neste diretório de dados. "
                        + "Avançar causaria perda irrecuperável dos dados. "
                        + "Escape: recolocar vault.json e key-sentinel.aes "
                        + "(do backup dos dados) ou recomeçar manualmente — "
                        + "apague os .aes e recrie o cofre do zero.",
                };
            }
            return {
                title: "Bloqueio: backup incompleto",
                body: "Existem arquivos .aes, mas a sentinela nunca foi "
                    + "confirmada nesta instalação (backup restaurado pela "
                    + "metade ou cofre divergente). Não avance às cegas: "
                    + "restaure também vault.json/key-sentinel.aes, ou "
                    + "recomece manualmente.",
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
                    phase.value = "Criando cofre e senha de administrador…";
                    const res = await Api.post("/setup/initialize", {
                        admin_password: admin,
                    });
                    params = res.crypto_params;
                } else {
                    phase.value = "Gravando nova senha de administrador…";
                    await Api.post("/setup/admin-password", { admin_password: admin });
                    params = await Api.get("/config/crypto-params");
                }
                phase.value = "Derivando chave (PBKDF2, neste navegador)…";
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
                successMsg.value = "Senha de administrador atualizada.";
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
                phase.value = "Derivando chave do backup (neste navegador)…";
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
                restoreSuccess.value = "Backup restaurado. Agora defina a senha "
                    + "(a MESMA do backup, para os dados continuar abrindo).";
                // Recarrega a matriz: com vault restaurado o próximo passo é
                // admin-password (S4), não initialize.
                const st = await Api.get("/setup/state");
                auth.setupState = { mode: st.vault_state?.mode ? "admin_reset" : "onboarding", state: st };
                if (!st.admin_hash_present) tab.value = "password";
            } catch (e) {
                restoreError.value = e.message
                    + (e.message.includes("senha") || e.message.includes("salt")
                        ? " — se você restaurou um backup antigo, as senhas não "
                          + "coincidem: é preciso a senha ANTIGA do backup."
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
            restoreSuccess, mode, vaultPresent, aesTotal, meter, meterAdmin,
            meterMaster, reqs, reqsAdmin, reqsMaster, passwordFormOk, guide,
            saltMismatch,
            submitPassword, submitAdminReset, onBundlePicked, submitRestore,
            saltFp,
        };
    },
    template: `
      <div class="d-flex align-items-center justify-content-center py-4"
           style="min-height:100vh;">
        <div class="card shadow" style="width:100%; max-width:520px;">
          <div class="card-body p-4">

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
                <i class="bi bi-person-lock me-2"></i>Redefinir senha de administrador
              </h4>
              <p class="text-secondary small mb-3">
                O cofre está íntegro — falta só a senha de administrador.
                A senha mestre NÃO muda aqui.
              </p>
              <form @submit.prevent="submitAdminReset">
                <div class="mb-2">
                  <label class="form-label">Nova senha de administrador</label>
                  <input type="password" class="form-control" v-model="pwd"
                         autocomplete="new-password" :disabled="busy" required>
                  <div class="progress mt-1" style="height:6px;">
                    <div class="progress-bar" :class="{
                        'bg-danger': meter.score <= 1,
                        'bg-warning': meter.score === 2 || (!meter.ok && meter.score > 2),
                        'bg-success': meter.ok && meter.score >= 3}"
                      :style="{ width: meter.percent + '%' }"></div>
                  </div>
                  <PasswordRequirements :items="reqs" class="d-block mt-1" />
                </div>
                <div class="mb-3">
                  <label class="form-label">Confirmar senha</label>
                  <input type="password" class="form-control" v-model="pwd2"
                         autocomplete="new-password" :disabled="busy" required>
                </div>
                <button type="submit" class="btn btn-primary w-100"
                        :disabled="busy || !meter.ok || pwd !== pwd2 || !pwd">
                  {{ busy ? 'Gravando…' : 'Definir senha' }}
                </button>
              </form>
              <div v-if="errorMsg" class="alert alert-danger mt-3 py-2 mb-0">
                {{ errorMsg }}
              </div>
            </template>

            <template v-else-if="mode === 'admin_reset' && successMsg">
              <div class="alert alert-success">{{ successMsg }}</div>
              <button class="btn btn-primary w-100" @click="auth.backToLogin()">
                Ir para o login
              </button>
            </template>

            <!-- Onboarding (S1, ou S4 pós-restore) -->
            <template v-else>
              <h4 class="card-title text-center mb-2">
                <i class="bi bi-shield-lock me-2"></i>Configuração inicial
              </h4>
              <p class="text-secondary small text-center mb-3">
                A senha <strong>mestre</strong> é derivada <em>neste navegador</em>
                (zero-knowledge): <strong>não pode ser recuperada</strong> —
                guarde também <code>vault.json</code> e <code>key-sentinel.aes</code>
                (backup dos dados) além de lembrar a senha.
              </p>

              <ul class="nav nav-pills nav-fill mb-3">
                <li class="nav-item">
                  <button class="nav-link py-1" :class="{ active: tab === 'password' }"
                          @click="tab = 'password'">Criar senha</button>
                </li>
                <li class="nav-item">
                  <button class="nav-link py-1" :class="{ active: tab === 'restore' }"
                          @click="tab = 'restore'">Restaurar backup</button>
                </li>
              </ul>

              <form v-if="tab === 'password'" @submit.prevent="submitPassword">
                <div class="form-check mb-3">
                  <input class="form-check-input" type="checkbox"
                         id="same-pwd" v-model="samePassword">
                  <label class="form-check-label" for="same-pwd">
                    Usar a mesma senha para administrador e mestre
                    <span class="badge bg-primary">recomendado</span>
                  </label>
                </div>

                <template v-if="samePassword">
                  <div class="mb-2">
                    <label class="form-label">Senha única</label>
                    <input type="password" class="form-control" v-model="pwd"
                           autocomplete="new-password" :disabled="busy" required>
                    <div class="progress mt-1" style="height:6px;">
                      <div class="progress-bar" :class="{
                          'bg-danger': meter.score <= 1,
                          'bg-warning': meter.score === 2 || (!meter.ok && meter.score > 2),
                          'bg-success': meter.ok && meter.score >= 3}"
                        :style="{ width: meter.percent + '%' }"></div>
                    </div>
                  </div>
                  <div class="mb-3">
                    <label class="form-label">Confirmar senha</label>
                    <input type="password" class="form-control" v-model="pwd2"
                           autocomplete="new-password" :disabled="busy" required>
                    <PasswordRequirements :items="reqs" class="d-block mt-1" />
                  </div>
                </template>

                <template v-else>
                  <div class="mb-2">
                    <label class="form-label">Senha de administrador (login)</label>
                    <input type="password" class="form-control" v-model="adminPwd"
                           autocomplete="new-password" :disabled="busy" required>
                    <div class="progress mt-1" style="height:6px;">
                      <div class="progress-bar" :class="{
                          'bg-danger': meterAdmin.score <= 1,
                          'bg-warning': meterAdmin.score === 2 || (!meterAdmin.ok && meterAdmin.score > 2),
                          'bg-success': meterAdmin.ok && meterAdmin.score >= 3}"
                        :style="{ width: meterAdmin.percent + '%' }"></div>
                    </div>
                  </div>
                  <div class="mb-2">
                    <label class="form-label">Confirmar senha de administrador</label>
                    <input type="password" class="form-control" v-model="adminPwd2"
                           autocomplete="new-password" :disabled="busy" required>
                    <PasswordRequirements :items="reqsAdmin" class="d-block mt-1" />
                  </div>
                  <div class="mb-2">
                    <label class="form-label">Senha mestre (cofre)</label>
                    <input type="password" class="form-control" v-model="masterPwd"
                           autocomplete="new-password" :disabled="busy" required>
                    <div class="progress mt-1" style="height:6px;">
                      <div class="progress-bar" :class="{
                          'bg-danger': meterMaster.score <= 1,
                          'bg-warning': meterMaster.score === 2 || (!meterMaster.ok && meterMaster.score > 2),
                          'bg-success': meterMaster.ok && meterMaster.score >= 3}"
                        :style="{ width: meterMaster.percent + '%' }"></div>
                    </div>
                  </div>
                  <div class="mb-3">
                    <label class="form-label">Confirmar senha mestre</label>
                    <input type="password" class="form-control" v-model="masterPwd2"
                           autocomplete="new-password" :disabled="busy" required>
                    <PasswordRequirements :items="reqsMaster" class="d-block mt-1" />
                  </div>
                </template>

                <button type="submit" class="btn btn-primary w-100"
                        :disabled="busy || !passwordFormOk">
                  {{ busy ? (phase || 'Processando…') : 'Criar e entrar' }}
                </button>
              </form>

              <div v-if="tab === 'restore'">
                <div class="mb-2">
                  <label class="form-label">Arquivo do backup (.tar.gz)</label>
                  <input type="file" class="form-control" accept=".gz,.tar.gz"
                         :disabled="restoreBusy" @change="onBundlePicked">
                </div>

                <div v-if="bundleInfo" class="alert alert-info py-2 small">
                  <div><strong>Cara-crachá do backup:</strong>
                    <code>{{ saltFp(bundleInfo.salt_b64) }}</code></div>
                  <div v-if="localSaltFp">
                    <strong>Cara-crachá local:</strong> <code>{{ localSaltFp }}</code>
                  </div>
                  <div v-if="saltMismatch" class="text-warning mt-1">
                    <i class="bi bi-exclamation-triangle me-1"></i>
                    Salt divergente — este backup veio de OUTRA instalação.
                    Restaurar é possível, mas os dados só abrem com a senha
                    ANTIGA deste backup.
                  </div>
                </div>

                <div class="mb-2">
                  <label class="form-label">Senha do backup (a mesma de quando exportou)</label>
                  <input type="password" class="form-control" v-model="restorePwd"
                         autocomplete="off" :disabled="restoreBusy"
                         placeholder="********" required>
                </div>
                <p class="form-text mb-3">
                  Trocar a senha NÃO acontece aqui — depois do login, em
                  <strong>Segurança</strong>.
                </p>
                <button class="btn btn-primary w-100"
                        :disabled="restoreBusy || !bundleInfo || !restorePwd"
                        @click="submitRestore">
                  {{ restoreBusy ? 'Restaurando…' : 'Restaurar backup' }}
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
