// ChangePasswordWizard — aba "Segurança": troca da senha mestra pós-login
// (plano web-first-run Fase D-4/D-8 + saga change-master-password-cycle).
// Saga em passos: 1) backup de personas+scripts (forçado, data/backups/
// pre-switch-*) → 2) verificação (sha256) → 3) nova senha derivada no
// browser (PBKDF2) + POST /vault/password-switch em SSE → 4) re-login
// (reauth_required). O POST exige backup_id (guard server-side); a flag
// do saga é só no cliente — recarregar recomeça com backup novo.
import { computed, onMounted, onUnmounted, ref } from "vue";
import { useAuthStore } from "../stores/auth.js";
import { Api } from "../lib/api.js";
import { CryptoUtil } from "../lib/crypto.js";
import { passwordRequirements, scorePassword } from "../lib/strength.js";
import PasswordRequirements from "./PasswordRequirements.js";

const STEPS = ["Backup", "Verificar", "Nova senha", "Conclusão"];

// Fases ao vivo (eventos SSE `stage`) — o dono acompanha o que o backend
// está fazendo SEM recorrer ao journalctl (feedback 2026-10-18).
const STAGE_LABELS = {
    decrypt: "Abrindo artefatos protegidos…",
    rekey: "Criando o novo banco cifrado (SQLCipher)…",
    reconfirm: "Gravando a sentinela da chave nova…",
};

export default {
    name: "ChangePasswordWizard",
    components: { PasswordRequirements },
    setup() {
        const auth = useAuthStore();

        const status = ref(null);
        const loading = ref(true);
        const step = ref(1);
        const backup = ref(null);   // payload do step 1 (backup_id, dir…)
        const verified = ref(null); // payload do step 2 (prova sha256)
        const pwd = ref("");
        const pwd2 = ref("");
        const busy = ref(false);
        const phase = ref("");
        const liveStage = ref("");
        const errorMsg = ref("");
        const result = ref(null);      // payload do evento `complete`
        const confirmed = ref(false);  // etapa de confirmação (D-d)
        let pollTimer = null;

        const meter = computed(() => scorePassword(pwd.value));
        const pre = computed(() => status.value?.preconditions);
        const stage = computed(() => status.value?.stage);
        // Retomada pós-reconfirm: a senha ATUAL (a nova) prova a sessão.
        const resumeMode = computed(() => stage.value === "reconfirm");
        const running = computed(() => !!stage.value && !result.value);
        // Checklist sempre visível (X/check): o item "coincidem" só quando
        // o campo de confirmação existe (resumeMode não o tem).
        const requirements = computed(() => passwordRequirements(
            pwd.value, resumeMode.value ? null : pwd2.value,
        ));

        const formOk = computed(() => {
            if (busy.value || result.value) return false;
            if (pre.value && !pre.value.ok) return false;
            if (resumeMode.value) return pwd.value !== "";
            return meter.value.ok && pwd.value === pwd2.value && pwd.value !== "";
        });

        function hintOf(e) {
            return e?.detail?.hint || e?.detail?.message || e?.message || "Erro.";
        }

        function badgeClass(n) {
            if (n < step.value) return "bg-success";
            return n === step.value ? "bg-primary" : "bg-secondary";
        }

        async function loadStatus() {
            try {
                status.value = await Api.get("/vault/password-switch/status");
            } catch (e) {
                errorMsg.value = e.message;
            } finally {
                loading.value = false;
            }
        }

        onMounted(() => {
            loadStatus();
            // Stage ativo (retomada): acompanha até sair do `running`
            pollTimer = setInterval(() => {
                if (status.value?.active && !result.value) loadStatus();
            }, 5000);
        });
        onUnmounted(() => pollTimer && clearInterval(pollTimer));

        // Saga step 1: backup de personas+scripts (forçado pelo backend no POST)
        async function createBackup() {
            busy.value = true;
            errorMsg.value = "";
            try {
                backup.value = await Api.post("/vault/password-switch/backup");
                step.value = 2;
            } catch (e) {
                errorMsg.value = hintOf(e);
            }
            busy.value = false;
        }

        // Saga step 2: verificação do backup (sha256 + contagens)
        async function verifyBackup() {
            busy.value = true;
            errorMsg.value = "";
            try {
                verified.value = await Api.post(
                    "/vault/password-switch/verify-backup",
                    { backup_id: backup.value.backup_id },
                );
                step.value = 3;
            } catch (e) {
                errorMsg.value = hintOf(e);
            }
            busy.value = false;
        }

        function startConfirm() {
            if (!formOk.value) return;
            errorMsg.value = "";
            confirmed.value = true;
        }

        async function submit() {
            if (!confirmed.value || busy.value || !formOk.value) return;
            if (!backup.value?.backup_id) {
                errorMsg.value = "Backup pré-troca ausente — recomece no step 1.";
                step.value = 1;
                return;
            }
            busy.value = true;
            errorMsg.value = "";
            result.value = null;
            liveStage.value = "";
            try {
                const params = await Api.get("/config/crypto-params");
                phase.value = "Derivando a nova chave (neste navegador)…";
                const newKey = await CryptoUtil.deriveKey(
                    pwd.value, params.salt_b64, params.iterations,
                );
                phase.value = "Trocando senha mestra (fases ao vivo)…";
                await Api.streamSSE(
                    "/vault/password-switch",
                    {
                        new_aes_key_b64: CryptoUtil.toBase64(newKey),
                        backup_id: backup.value.backup_id,
                    },
                    {
                        stage: (data) => {
                            liveStage.value = data.stage;
                            phase.value = STAGE_LABELS[data.stage]
                                || "Trocando senha mestra…";
                        },
                        complete: (data) => {
                            result.value = data;
                            phase.value = "";
                            liveStage.value = "";
                            if (data.reauth_required) {
                                // Sessão invalidada de propósito: limpa o erro
                                // para o próximo login não herdar a mensagem.
                                auth.errorMessage = "";
                            }
                        },
                        error: (data) => {
                            const msg = data?.error || "Falha na troca.";
                            errorMsg.value = msg
                                + " — o cofre fica na senha ANTIGA; o backup "
                                + "pré-troca permite restaurar personas/scripts.";
                            phase.value = "";
                        },
                    },
                );
            } catch (e) {
                errorMsg.value = hintOf(e);
                phase.value = "";
            }
            busy.value = false;
            confirmed.value = false;
            pwd.value = pwd2.value = "";
            loadStatus();
        }

        function backToLogin() {
            auth.backToLogin();
        }

        return {
            auth, status, loading, step, steps: STEPS, backup, verified,
            pwd, pwd2, busy, phase, liveStage, errorMsg, result, confirmed,
            meter, requirements, pre, stage, resumeMode, running, formOk,
            badgeClass, loadStatus, createBackup, verifyBackup,
            startConfirm, submit, backToLogin,
        };
    },
    template: `
      <div class="p-3 overflow-auto" style="height:100%;">
        <div class="card shadow-sm mx-auto" style="max-width:560px;">
          <div class="card-body p-4">
            <h5 class="card-title mb-2">
              <i class="bi bi-key me-2"></i>Trocar senha mestra
            </h5>

            <div v-if="loading" class="text-secondary">Verificando pré-condições…</div>

            <!-- Sucesso: sessão antiga invalidada (reauth_required) -->
            <template v-else-if="result && result.reauth_required">
              <div class="alert alert-success">
                <i class="bi bi-check-circle me-1"></i>
                {{ result.message || 'Senha mestre alterada.' }}
              </div>
              <p class="small text-secondary" v-if="result.rekeyed !== undefined">
                Banco re-chaveado: <strong>{{ result.rekeyed ? 'sim' : 'não precisou' }}</strong>.
              </p>
              <p class="small text-secondary">
                Perfis <strong>não foram re-cifrados</strong>: seguem
                desbloqueados (ciclo pós-first-run) — o próximo lock normal
                re-sela com a chave nova.
              </p>
              <div class="alert alert-light border py-2 small" v-if="result.backup">
                Backup pré-troca em <code>{{ result.backup.dir }}</code> —
                guarde-o: ele restaura personas e scripts se algo falhar depois.
              </div>
              <button class="btn btn-primary w-100" @click="backToLogin">
                Entrar de novo
              </button>
            </template>

            <!-- Falha parcial do run: guia "senha antiga ainda vale" -->
            <template v-else-if="result && !result.complete">
              <div class="alert alert-danger">
                A troca <strong>não concluiu</strong>. O cofre continua na
                senha ANTIGA (outra fase pode ser retomada). Não apague nada —
                restaure personas e scripts do backup pré-troca
                ({{ result.backup?.dir || 'data/backups/' }}) se preciso.
              </div>
              <pre class="small bg-dark text-light p-2 rounded">{{ JSON.stringify(result, null, 1) }}</pre>
              <button class="btn btn-outline-secondary w-100" @click="result = null; loadStatus()">
                Tentar de novo
              </button>
            </template>

            <!-- Pré-condição bloqueada: só guia, sem executar -->
            <template v-else-if="pre && !pre.ok">
              <div class="alert alert-warning">
                <strong>Bloqueio:</strong> {{ pre.hint }}
                <div class="form-text mt-1">Código: <code>{{ pre.reason }}</code></div>
              </div>
              <button class="btn btn-outline-secondary w-100" @click="loadStatus()">
                <i class="bi bi-arrow-clockwise me-1"></i>Verificar de novo
              </button>
            </template>

            <template v-else>
              <ol class="d-flex gap-2 list-unstyled small mb-3">
                <li v-for="(label, i) in steps" :key="label"
                    class="badge rounded-pill" :class="badgeClass(i + 1)">
                  {{ i + 1 }}. {{ label }}
                </li>
              </ol>

              <div v-if="running"
                   class="alert alert-info py-2">
                Uma troca anterior parou na fase
                <code>{{ stage }}</code> — faça o backup pré-troca e informe a senha
                <strong>{{ resumeMode ? 'ATUAL (a nova, já aplicada)' : 'NOVA' }}</strong>
                para concluir.
              </div>

              <!-- Saga step 1: backup forçado de personas+scripts -->
              <template v-if="step === 1">
                <p class="text-secondary small">
                  Antes de re-chavear, um backup de <strong>personas e
                  scripts</strong> é gravado em <code>data/backups/</code>.
                  Ele é a rede de segurança: se a troca falhar no meio,
                  é dele que se restauram personas e scripts.
                </p>
                <button class="btn btn-primary w-100" :disabled="busy"
                        @click="createBackup">
                  <i class="bi bi-download me-1"></i>
                  {{ busy ? 'Criando backup…' : 'Criar backup de personas e scripts' }}
                </button>
                <div v-if="backup" class="alert alert-light border py-2 small mt-3">
                  <code>{{ backup.dir }}</code>
                  ({{ backup.personas }} persona(s), {{ backup.scripts }} script(s))
                </div>
              </template>

              <!-- Saga step 2: verificação do backup -->
              <template v-else-if="step === 2">
                <p class="text-secondary small">
                  Backup criado em <code>{{ backup.dir }}</code>.
                  Agora o servidor <strong>relê os arquivos do disco</strong>
                  (sha256 + contagens) para provar que o backup está íntegro.
                </p>
                <button class="btn btn-primary w-100" :disabled="busy"
                        @click="verifyBackup">
                  <i class="bi bi-check2-square me-1"></i>
                  {{ busy ? 'Verificando…' : 'Verificar backup' }}
                </button>
                <div v-if="verified" class="alert alert-success py-2 small mt-3">
                  Backup verificado — pronto para trocar.
                </div>
              </template>

              <!-- Saga step 3: nova senha (derivação no browser + SSE) -->
              <template v-else-if="step === 3">
                <p class="text-secondary small">
                  A chave nova é derivada <em>neste navegador</em> e troca o
                  banco (SQLCipher) e a sentinela. Os perfis <strong>não são
                  re-cifrados</strong> — seguem desbloqueados (ciclo
                  pós-first-run). A senha <strong>não pode ser recuperada</strong>:
                  guarde o backup dos dados ({{ backup?.dir }}) e a nova senha.
                </p>

                <!-- Fases ao vivo (eventos SSE "stage"): troca nunca muda na UI -->
                <div v-if="busy" class="alert alert-primary py-2">
                  <span class="spinner-border spinner-border-sm me-2"></span>
                  <strong>Trocando senha mestra</strong>
                  — {{ phase || 'preparando…' }}
                </div>

                <form @submit.prevent="startConfirm">
                  <div class="mb-2">
                    <label class="form-label">
                      {{ resumeMode ? 'Senha atual (a nova)' : 'Nova senha mestra' }}
                    </label>
                    <input type="password" class="form-control" v-model="pwd"
                           autocomplete="new-password" :disabled="busy" required>
                    <div class="progress mt-1" style="height:6px;" v-if="!resumeMode">
                      <div class="progress-bar" :class="{
                          'bg-danger': meter.score <= 1,
                          'bg-warning': meter.score === 2 || (!meter.ok && meter.score > 2),
                          'bg-success': meter.ok && meter.score >= 3}"
                        :style="{ width: meter.percent + '%' }"></div>
                    </div>
                  </div>

                  <div class="mb-3" v-if="!resumeMode">
                    <label class="form-label">Confirmar nova senha</label>
                    <input type="password" class="form-control" v-model="pwd2"
                           autocomplete="new-password" :disabled="busy" required>
                  </div>

                  <!-- Requisitos sempre visíveis: X vermelho / check verde -->
                  <PasswordRequirements :items="requirements" class="d-block mb-2" />

                  <!-- Confirmação explícita (D-d): nada roda sem este passo -->
                  <div class="alert alert-warning py-2 small" v-if="confirmed && !busy">
                    Confirmar agora? Os arquivos protegidos serão re-chaveados
                    com esta senha; a sessão atual será encerrada.
                  </div>

                  <div class="d-flex gap-2">
                    <button v-if="!confirmed" type="submit" class="btn btn-primary flex-fill"
                            :disabled="!formOk || busy">
                      Revisar troca
                    </button>
                    <template v-else>
                      <button type="button" class="btn btn-danger flex-fill"
                              :disabled="busy || !formOk" @click="submit">
                        {{ busy ? (phase || 'Executando…') : 'Confirmar e trocar' }}
                      </button>
                      <button type="button" class="btn btn-outline-secondary"
                              :disabled="busy" @click="confirmed = false">
                        Voltar
                      </button>
                    </template>
                  </div>
                </form>
              </template>
            </template>

            <div v-if="errorMsg" class="alert alert-danger mt-3 py-2 mb-0">
              {{ errorMsg }}
            </div>

          </div>
        </div>
      </div>
    `,
};
