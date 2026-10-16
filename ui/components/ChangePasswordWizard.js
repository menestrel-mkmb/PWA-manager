// ChangePasswordWizard — aba "Segurança": troca da senha mestra pós-login
// (plano web-first-run Fase D-4/D-8). Deriva a chave NOVA no browser
// (PBKDF2) e chama POST /vault/password-switch em SSE; a sessão é invalidada
// no sucesso (reauth_required) — zero-knowledge intacto, a senha nunca sai
// do navegador em claro.
import { computed, onMounted, onUnmounted, ref } from "vue";
import { useAuthStore } from "../stores/auth.js";
import { Api } from "../lib/api.js";
import { CryptoUtil } from "../lib/crypto.js";
import { scorePassword } from "../lib/strength.js";

export default {
    name: "ChangePasswordWizard",
    setup() {
        const auth = useAuthStore();

        const status = ref(null);
        const loading = ref(true);
        const pwd = ref("");
        const pwd2 = ref("");
        const busy = ref(false);
        const phase = ref("");
        const errorMsg = ref("");
        const result = ref(null);      // payload do evento `complete`
        const confirmed = ref(false);  // etapa de confirmação (D-d)
        let pollTimer = null;

        const meter = computed(() => scorePassword(pwd.value));
        const pre = computed(() => status.value?.preconditions);
        const stage = computed(() => status.value?.stage);
        // Retomada pós-reconfirm: a senha ATUAL (a nova) prova a sessão.
        const resumeMode = computed(() => stage.value === "reencrypt");
        const running = computed(() => !!stage.value && !result.value);

        const formOk = computed(() => {
            if (busy.value || result.value) return false;
            if (pre.value && !pre.value.ok) return false;
            if (resumeMode.value) return pwd.value !== "";
            return meter.value.ok && pwd.value === pwd2.value && pwd.value !== "";
        });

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

        function startConfirm() {
            if (!formOk.value) return;
            errorMsg.value = "";
            confirmed.value = true;
        }

        async function submit() {
            if (!confirmed.value || busy.value || !formOk.value) return;
            busy.value = true;
            errorMsg.value = "";
            result.value = null;
            try {
                const params = await Api.get("/config/crypto-params");
                phase.value = "Derivando a nova chave (neste navegador)…";
                const newKey = await CryptoUtil.deriveKey(
                    pwd.value, params.salt_b64, params.iterations,
                );
                phase.value = "Re-chaveando cofre, sentinelas e banco (fases)…";
                await Api.streamSSE(
                    "/vault/password-switch",
                    { new_aes_key_b64: CryptoUtil.toBase64(newKey) },
                    {
                        complete: (data) => {
                            result.value = data;
                            phase.value = "";
                            if (data.reauth_required) {
                                // Sessão invalidada de propósito: limpa o erro
                                // para o próximo login não herdar a mensagem.
                                auth.errorMessage = "";
                            }
                        },
                        error: (data) => {
                            const msg = data?.error || "Falha na troca.";
                            errorMsg.value = msg
                                + " — o cofre fica na senha ANTIGA; tente de novo.";
                            phase.value = "";
                        },
                    },
                );
            } catch (e) {
                errorMsg.value = e.message;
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
            auth, status, loading, pwd, pwd2, busy, phase, errorMsg, result,
            confirmed, meter, pre, stage, resumeMode, running, formOk,
            loadStatus, startConfirm, submit, backToLogin,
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
              <button class="btn btn-primary w-100" @click="backToLogin">
                Entrar de novo
              </button>
            </template>

            <!-- Falha parcial do run: guia "senha antiga ainda vale" -->
            <template v-else-if="result && !result.complete">
              <div class="alert alert-danger">
                A troca <strong>não concluiu</strong>. O cofre continua na
                senha ANTIGA (outra fase pode ser retomada). Não apague nada —
                use o backup dos dados se preciso.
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
              <p class="text-secondary small">
                A chave nova é derivada <em>neste navegador</em> e re-chaveia
                cofre, sentinelas e banco. <strong>Não pode ser recuperada</strong>:
                guarde o backup dos dados e a nova senha.
              </p>

              <div v-if="running"
                   class="alert alert-info py-2">
                Uma troca anterior parou na fase
                <code>{{ stage }}</code> — informe a senha
                <strong>{{ resumeMode ? 'ATUAL (a nova, já aplicada)' : 'NOVA' }}</strong>
                para concluir.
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
                        'bg-warning': meter.score === 2,
                        'bg-success': meter.score >= 3}"
                      :style="{ width: meter.percent + '%' }"></div>
                  </div>
                  <div class="form-text" v-if="!resumeMode && !meter.ok">{{ meter.reason }}</div>
                </div>

                <div class="mb-3" v-if="!resumeMode">
                  <label class="form-label">Confirmar nova senha</label>
                  <input type="password" class="form-control" v-model="pwd2"
                         autocomplete="new-password" :disabled="busy" required>
                  <div class="form-text text-danger" v-if="pwd2 && pwd !== pwd2">
                    As senhas não coincidem.
                  </div>
                </div>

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

              <div v-if="errorMsg" class="alert alert-danger mt-3 py-2 mb-0">
                {{ errorMsg }}
              </div>
            </template>

          </div>
        </div>
      </div>
    `,
};
