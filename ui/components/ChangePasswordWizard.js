// ChangePasswordWizard — aba "Segurança": troca de senhas mestra/admin
// (ciclo v3, plano change-master-password-cycle-v2 §4). O wizard pede as
// DUAS senhas ATUAIS com provas reais (mestra via sentinel, admin via
// bcrypt — zero-knowledge impede o servidor comparar) e D-b aproveita o
// MESMO input: passou nas duas = senha única detectada (troca AS DUAS com
// uma senha nova só); falhou no admin = divergentes → decisão
// mestra/admin/ambas. Troca só de admin pula o saga (D-c: toca só o hash).
// Saga da mestra: 1) backup forçado (backup_id obrigatório e re-verificado
// server-side) → 2) verificação (sha256) → 3) troca em SSE (decrypt →
// rekey SQLCipher → reconfirm) → re-login (reauth_required). A senha
// mestra ANTIGA é provada no POST (old_aes_key_b64, §3.4 do plano v3).
// Trim de \r\n nos campos de senha (F2): ui/lib/crypto.js::trimPasswordEdges.
// Remediação do guard (§11): no bloqueio `encrypted_profiles` o painel
// mostra os 2 botões — "Descriptografar tudo" (enable-all + apply) e
// "Restaurar AES legados" (`/actions/restore {all:true}`) — habilitados
// pelo bloco `remediation` do status; sem CLI, sem console.
import { computed, onMounted, onUnmounted, ref } from "vue";
import { useAuthStore } from "../stores/auth.js";
import { useDashboardStore } from "../stores/dashboard.js";
import { Api } from "../lib/api.js";
import { CryptoUtil, trimPasswordEdges } from "../lib/crypto.js";
import { passwordRequirements, scorePassword } from "../lib/strength.js";
import PasswordRequirements from "./PasswordRequirements.js";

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
        const store = useDashboardStore();

        const status = ref(null);
        const loading = ref(true);
        const busy = ref(false);
        const phase = ref("");
        const liveStage = ref("");
        const errorMsg = ref("");
        const result = ref(null);      // payload do evento `complete` (mestra)
        const adminDone = ref(false);  // conclusão do caminho admin-only
        const adminChanged = ref(false); // admin já re-hasheado nesta troca
        const confirmed = ref(false);  // confirmação explícita (D-d)
        let pollTimer = null;

        // ---- passo "Senhas atuais": provas das duas (D-a/D-b) ----
        const curMaster = ref("");
        const curAdmin = ref("");
        const masterOk = ref(false);
        const adminOk = ref(false);
        const replicated = ref(false); // o MESMO string provou as duas
        const divergent = ref(false);  // mestra ok, admin falhou
        const noAdmin = ref(false);    // sem hash admin: só a mestra existe
        const verifying = ref(false);
        let oldKeyB64 = "";            // chave derivada da mestra ATUAL (RAM)

        // ---- decisão (só quando divergentes) ----
        const decision = ref("master"); // master | admin | both

        // ---- novas senhas ----
        const newM = ref("");
        const newM2 = ref("");
        const newA = ref("");
        const newA2 = ref("");

        const pre = computed(() => status.value?.preconditions);
        const stage = computed(() => status.value?.stage);
        const resumeMode = computed(() => stage.value === "reconfirm");
        const running = computed(() => !!stage.value && !result.value);

        // Escopo efetivo da troca (o que realmente vai mudar).
        const scope = computed(() => {
            if (resumeMode.value) return "master";
            if (!masterOk.value) return null;
            if (replicated.value) return "both";
            if (adminOk.value) return decision.value;
            return null;
        });
        const masterIncluded = computed(() =>
            scope.value === "master" || scope.value === "both");
        const adminIncluded = computed(() =>
            scope.value === "admin" || scope.value === "both");

        // Stepper dinâmico (D-c): admin-only pula backup/verificar.
        const steps = computed(() => {
            if (resumeMode.value) return ["Backup", "Verificar", "Concluir"];
            return masterIncluded.value
                ? ["Senhas atuais", "Backup", "Verificar", "Nova senha", "Conclusão"]
                : ["Senhas atuais", "Nova senha", "Conclusão"];
        });
        const currentPhase = ref("senhas"); // senhas|backup|verificar|nova
        const phaseIdx = computed(() => {
            if (currentPhase.value === "senhas") return 1;
            if (currentPhase.value === "backup") return 2;
            if (currentPhase.value === "verificar") return 3;
            if (currentPhase.value === "nova") {
                return masterIncluded.value ? 4 : 2;
            }
            return steps.value.length;
        });

        // Checklist sempre visível (X vermelho/check verde) — um por par.
        const meterM = computed(() => scorePassword(newM.value));
        const meterA = computed(() => scorePassword(newA.value));
        const reqMaster = computed(() => passwordRequirements(newM.value, newM2.value));
        const reqAdmin = computed(() => passwordRequirements(newA.value, newA2.value));

        const formOk = computed(() => {
            if (busy.value || result.value || adminDone.value) return false;
            if (pre.value && !pre.value.ok) return false;
            if (resumeMode.value) return masterOk.value && curMaster.value !== "";
            if (currentPhase.value === "senhas") return true;
            if (currentPhase.value !== "nova") return true;
            if (masterIncluded.value && !(
                meterM.value.ok && newM.value !== "" && newM.value === newM2.value
            )) return false;
            // Replicada: a senha do admin É a da mestra (um par só).
            if (adminIncluded.value && !replicated.value && !(
                meterA.value.ok && newA.value !== "" && newA.value === newA2.value
            )) return false;
            return true;
        });

        function hintOf(e) {
            return e?.detail?.hint || e?.detail?.message || e?.message || "Erro.";
        }

        function badgeClass(n) {
            if (n < phaseIdx.value) return "bg-success";
            return n === phaseIdx.value ? "bg-primary" : "bg-secondary";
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

        // ---- remediação do guard (plano §11): 2 botões do check ----
        // `remedyBusy`: "" | "decrypt" | "restore" (spinner por botão).
        const remedyBusy = ref("");
        const rem = computed(() => status.value?.remediation);

        // "Descriptografar tudo": persona desativada sela o site — ativar
        // tudo + reconcile (SSE, progresso/toast na Atividade) deselibera
        // todos os sites. Pré-requisito da troca (§11.2).
        async function decryptAll() {
            if (remedyBusy.value || !rem.value?.can_decrypt_all) return;
            remedyBusy.value = "decrypt";
            errorMsg.value = "";
            try {
                await Api.post("/personas/enable-all");
                await store.runApply();
            } catch (e) {
                store.pushToast(`Falha ao descriptografar: ${hintOf(e)}`, "danger");
            } finally {
                remedyBusy.value = "";
                loadStatus();
            }
        }

        // "Restaurar AES legados": o apply nunca toca no namespace manager;
        // só `restore_all` consome esses `.aes` (§11.2). Habilitado só com
        // todos os sites descriptografados — sequência A → B sem re-selo.
        async function restoreLegacy() {
            if (remedyBusy.value || !rem.value?.can_restore_legacy) return;
            remedyBusy.value = "restore";
            errorMsg.value = "";
            try {
                const r = await Api.post("/actions/restore", { all: true });
                const n = (r.restored || []).length;
                if (r.failed?.length) {
                    store.pushToast(
                        `Restaurados ${n}; ${r.failed.length} falha(s): ` +
                        r.failed.map(f => f.error).join("; "),
                        "warning",
                    );
                } else {
                    store.pushToast(`AES legados restaurados (${n}).`, "success");
                }
            } catch (e) {
                store.pushToast(`Falha no restore: ${hintOf(e)}`, "danger");
            } finally {
                remedyBusy.value = "";
                loadStatus();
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

        function advanceAfterCurrent() {
            currentPhase.value = masterIncluded.value ? "backup" : "nova";
        }

        // Prova da mestra ATUAL (sentinel) e — D-b — o MESMO string contra
        // o gate do admin: passou nas duas = senha única (as duas mudam).
        async function verifyMaster() {
            if (verifying.value || masterOk.value || !curMaster.value) return;
            verifying.value = true;
            errorMsg.value = "";
            try {
                const params = await Api.get("/config/crypto-params");
                phase.value = "Derivando chave da senha mestra…";
                const key = await CryptoUtil.deriveKey(
                    trimPasswordEdges(curMaster.value),
                    params.salt_b64, params.iterations,
                );
                oldKeyB64 = CryptoUtil.toBase64(key);
                phase.value = "";
                await Api.post("/vault/password-switch/verify-master", {
                    aes_key_b64: oldKeyB64,
                });
                masterOk.value = true;
                if (resumeMode.value) {
                    // Retomada: conclui a mestra; nada de admin aqui.
                    advanceAfterCurrent();
                    return;
                }
                try {
                    await Api.post("/vault/password-switch/verify-admin", {
                        admin_password: trimPasswordEdges(curMaster.value),
                    });
                    replicated.value = true;
                    advanceAfterCurrent();
                } catch (e) {
                    if (e.status === 401) {
                        divergent.value = true; // pede a senha de admin
                    } else if (e.status === 409) {
                        noAdmin.value = true;   // só a mestra existe
                        advanceAfterCurrent();
                    } else {
                        errorMsg.value = hintOf(e);
                    }
                }
            } catch (e) {
                errorMsg.value = hintOf(e);
                phase.value = "";
            }
            verifying.value = false;
        }

        // Prova da admin ATUAL (bcrypt) — caminho do divergente.
        async function verifyAdmin() {
            if (verifying.value || adminOk.value || !curAdmin.value) return;
            verifying.value = true;
            errorMsg.value = "";
            try {
                await Api.post("/vault/password-switch/verify-admin", {
                    admin_password: trimPasswordEdges(curAdmin.value),
                });
                adminOk.value = true;
            } catch (e) {
                errorMsg.value = hintOf(e);
            }
            verifying.value = false;
        }

        function chooseScope() {
            if (!adminOk.value || !decision.value) return;
            advanceAfterCurrent();
        }

        // Saga step 1: backup de personas+scripts (forçado pelo backend no POST)
        const backup = ref(null);   // payload (backup_id, dir…)
        const verified = ref(null); // payload da verificação (sha256)

        async function createBackup() {
            busy.value = true;
            errorMsg.value = "";
            try {
                backup.value = await Api.post("/vault/password-switch/backup");
                currentPhase.value = "verificar";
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
                currentPhase.value = "nova";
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

        // Falha parcial (admin trocado, mestra não): a senha admin ATUAL do
        // usuário é a NOVA. Volta ao passo 1 para provar o estado real.
        function resetCurrentProof() {
            masterOk.value = false;
            adminOk.value = false;
            replicated.value = false;
            divergent.value = false;
            noAdmin.value = false;
            curMaster.value = "";
            curAdmin.value = "";
            oldKeyB64 = "";
            currentPhase.value = "senhas";
            confirmed.value = false;
            adminChanged.value = false;
        }

        async function submit() {
            if (!confirmed.value || busy.value || !formOk.value) return;
            busy.value = true;
            errorMsg.value = "";
            result.value = null;
            liveStage.value = "";
            try {
                // Ordem do plano §4.5: admin PRIMEIRO — a troca da mestra
                // invalida a sessão; admin trocado antes fica consistente.
                if (adminIncluded.value) {
                    phase.value = "Trocando a senha de administrador…";
                    await Api.post("/vault/admin-password", {
                        // Replicada: curAdmin nunca foi preenchido — a prova
                        // do admin é o MESMO string da mestra (D-b).
                        current_admin_password: trimPasswordEdges(
                            replicated.value ? curMaster.value : curAdmin.value,
                        ),
                        new_admin_password: trimPasswordEdges(
                            replicated.value ? newM.value : newA.value,
                        ),
                    });
                    adminChanged.value = true;
                }
                if (masterIncluded.value) {
                    if (!backup.value?.backup_id) {
                        errorMsg.value = "Backup pré-troca ausente — recomece no passo do backup.";
                        currentPhase.value = "backup";
                        confirmed.value = false;
                        busy.value = false;
                        return;
                    }
                    const params = await Api.get("/config/crypto-params");
                    phase.value = "Derivando a nova chave (neste navegador)…";
                    // Retomada: a senha informada é a ATUAL (= a nova já
                    // aplicada) — old == new é o contrato da retomada.
                    const newKey = await CryptoUtil.deriveKey(
                        // §2.1: fora da retomada a chave vem da senha NOVA
                        // (curMaster é a ATUAL, provada no sentinel).
                        trimPasswordEdges(
                            resumeMode.value ? curMaster.value : newM.value,
                        ),
                        params.salt_b64, params.iterations,
                    );
                    phase.value = "Trocando senha mestra (fases ao vivo)…";
                    await Api.streamSSE(
                        "/vault/password-switch",
                        {
                            old_aes_key_b64: oldKeyB64,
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
                                const partial = adminChanged.value;
                                errorMsg.value = msg
                                    + " — o cofre fica na senha ANTIGA; o backup "
                                    + "pré-troca permite restaurar personas/scripts."
                                    + (partial
                                        ? " (A senha de administrador JÁ foi "
                                          + "trocada — recomece com a senha NOVA.)"
                                        : "");
                                phase.value = "";
                                if (partial) resetCurrentProof();
                            },
                        },
                    );
                } else {
                    adminDone.value = true;
                }
            } catch (e) {
                const partial = adminChanged.value;
                errorMsg.value = hintOf(e) + (partial
                    ? " — a senha de administrador JÁ foi trocada; recomece "
                      + "informando a senha de administrador NOVA."
                    : "");
                phase.value = "";
                if (partial) resetCurrentProof();
            }
            busy.value = false;
            confirmed.value = false;
            newM.value = newM2.value = newA.value = newA2.value = "";
            loadStatus();
        }

        function backToLogin() {
            auth.backToLogin();
        }

        return {
            auth, status, loading, busy, phase, liveStage, errorMsg, result,
            adminDone, confirmed, pre, stage, resumeMode, running, steps,
            currentPhase, phaseIdx, formOk, curMaster, curAdmin, masterOk,
            adminOk, replicated, divergent, noAdmin, verifying, decision,
            newM, newM2, newA, newA2, meterM, meterA, reqMaster, reqAdmin,
            badgeClass, loadStatus, verifyMaster, verifyAdmin, chooseScope,
            createBackup, verifyBackup, startConfirm, submit, backToLogin,
            rem, remedyBusy, decryptAll, restoreLegacy,
        };
    },
    template: `
      <div class="p-3 overflow-auto" style="height:100%;">
        <div class="card shadow-sm mx-auto" style="max-width:560px;">
          <div class="card-body p-4">
            <h5 class="card-title mb-2">
              <i class="bi bi-key me-2"></i>Trocar senha
            </h5>

            <div v-if="loading" class="text-secondary">Verificando pré-condições…</div>

            <!-- Sucesso da mestra: sessão antiga invalidada (reauth_required) -->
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

            <!-- Sucesso admin-only: sem saga, sem re-login (D-c) -->
            <template v-else-if="adminDone">
              <div class="alert alert-success">
                <i class="bi bi-check-circle me-1"></i>
                Senha de administrador alterada — as sessões existentes
                seguem válidas (nada do cofre foi tocado).
              </div>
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

            <!-- Pré-condição bloqueada: guia + remédios do próprio guard -->
            <template v-else-if="pre && !pre.ok">
              <div class="alert alert-warning">
                <strong>Bloqueio:</strong> {{ pre.hint }}
                <div class="form-text mt-1">Código: <code>{{ pre.reason }}</code></div>
              </div>

              <!-- §11: remediação SEM CLI/console — ancorada no reason
                   encrypted_profiles (sempre a 1ª precondição). -->
              <div v-if="pre.reason === 'encrypted_profiles'"
                   class="d-grid gap-2 mb-2">
                <button class="btn btn-warning"
                        :disabled="!!remedyBusy || !rem?.can_decrypt_all"
                        @click="decryptAll">
                  <span v-if="remedyBusy === 'decrypt'"
                        class="spinner-border spinner-border-sm me-1"
                        role="status" aria-label="Descriptografando..."></span>
                  <i v-else class="bi bi-unlock me-1"></i>
                  Descriptografar tudo
                </button>
                <div class="form-text" v-if="rem && !rem.can_decrypt_all">
                  Nenhum site está selado — nada a descriptografar aqui.
                </div>
                <button class="btn btn-outline-primary"
                        :disabled="!!remedyBusy || !rem?.can_restore_legacy"
                        @click="restoreLegacy">
                  <span v-if="remedyBusy === 'restore'"
                        class="spinner-border spinner-border-sm me-1"
                        role="status" aria-label="Restaurando..."></span>
                  <i v-else class="bi bi-arrow-counterclockwise me-1"></i>
                  Restaurar AES legados
                </button>
                <div class="form-text" v-if="rem && !rem.can_restore_legacy">
                  Disponível quando todos os sites estiverem descriptografados.
                </div>
              </div>

              <button class="btn btn-outline-secondary w-100"
                      :disabled="!!remedyBusy" @click="loadStatus()">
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

              <!-- Passo: senhas atuais (provas reais das duas — D-a/D-b) -->
              <template v-if="currentPhase === 'senhas'">
                <p class="text-secondary small">
                  Este gerenciador tem <strong>duas senhas</strong>: a de
                  administrador (login) e a mestra (cofre). Elas são provadas
                  de verdade para decidir o caminho da troca.
                </p>

                <div class="mb-2">
                  <label class="form-label">Senha mestra (atual)</label>
                  <input type="password" class="form-control" v-model="curMaster"
                         autocomplete="off" :disabled="verifying || masterOk" required>
                </div>
                <button class="btn btn-primary w-100 mb-2" :disabled="!curMaster || verifying || masterOk"
                        @click="verifyMaster">
                  {{ verifying ? 'Verificando…' : (masterOk ? 'Senha mestra verificada' : 'Verificar senha mestra') }}
                </button>

                <!-- D-b: mesmo string provou as duas = senha única -->
                <div v-if="replicated" class="alert alert-success py-2 small mb-2">
                  Senha única detectada — a troca mudará
                  <strong>AS DUAS</strong> senhas (mestra e administrador)
                  com uma senha nova só.
                </div>

                <!-- Sem hash admin: só a mestra existe nesta instalação -->
                <div v-else-if="noAdmin" class="alert alert-light border py-2 small mb-2">
                  Não há senha de administrador configurada — a troca mudará
                  apenas a senha mestra.
                </div>

                <div v-else-if="masterOk">
                  <!-- Divergente: pede a senha de admin separada -->
                  <div v-if="!adminOk" class="mb-2">
                    <div class="alert alert-warning py-2 small">
                      Senha mestra correta — a senha de administrador é
                      <strong>DIFERENTE</strong>. Informe-a.
                    </div>
                    <label class="form-label">Senha de administrador (atual)</label>
                    <input type="password" class="form-control" v-model="curAdmin"
                           autocomplete="off" :disabled="verifying" required>
                    <button class="btn btn-primary w-100 mt-2" :disabled="!curAdmin || verifying"
                            @click="verifyAdmin">
                      {{ verifying ? 'Verificando…' : 'Verificar senha de administrador' }}
                    </button>
                  </div>
                  <!-- Decisão (dono): mestra / admin / ambas -->
                  <div v-else>
                    <div class="alert alert-info py-2 small mb-2">
                      As duas senhas são diferentes. Escolha o que trocar:
                    </div>
                    <div class="form-check">
                      <input class="form-check-input" type="radio" id="dec-master"
                             value="master" v-model="decision">
                      <label class="form-check-label small" for="dec-master">
                        Só a senha mestra (com o saga de backup)
                      </label>
                    </div>
                    <div class="form-check">
                      <input class="form-check-input" type="radio" id="dec-admin"
                             value="admin" v-model="decision">
                      <label class="form-check-label small" for="dec-admin">
                        Só a senha de administrador (instantâneo, sem saga)
                      </label>
                    </div>
                    <div class="form-check">
                      <input class="form-check-input" type="radio" id="dec-both"
                             value="both" v-model="decision">
                      <label class="form-check-label small" for="dec-both">
                        As duas (com senhas novas distintas)
                      </label>
                    </div>
                    <button class="btn btn-primary w-100 mt-2" @click="chooseScope">
                      Continuar
                    </button>
                  </div>
                </div>
              </template>

              <!-- Passo: backup forçado de personas+scripts -->
              <template v-else-if="currentPhase === 'backup'">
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

              <!-- Passo: verificação do backup -->
              <template v-else-if="currentPhase === 'verificar'">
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

              <!-- Passo: nova(s) senha(s) -->
              <template v-else-if="currentPhase === 'nova'">
                <p class="text-secondary small" v-if="replicated">
                  Uma senha nova só, para a <strong>mestra E a
                  administradora</strong> (estão replicadas hoje). A chave é
                  derivada <em>neste navegador</em>; a senha
                  <strong>não pode ser recuperada</strong>.
                </p>
                <p class="text-secondary small" v-else-if="resumeMode">
                  A troca já passou do re-key — informe a senha
                  <strong>ATUAL (a nova, já aplicada)</strong> para concluir.
                </p>
                <p class="text-secondary small" v-else>
                  A chave nova é derivada <em>neste navegador</em> e troca o
                  banco (SQLCipher) e a sentinela. Os perfis <strong>não são
                  re-cifrados</strong> — seguem desbloqueados (ciclo
                  pós-first-run). A senha <strong>não pode ser recuperada</strong>.
                </p>

                <!-- Fases ao vivo (eventos SSE "stage"): troca nunca muda na UI -->
                <div v-if="busy" class="alert alert-primary py-2">
                  <span class="spinner-border spinner-border-sm me-2"></span>
                  <strong>Trocando</strong>
                  — {{ phase || 'preparando…' }}
                </div>

                <form @submit.prevent="startConfirm">
                  <!-- Retomada: a ATUAL prova a sessão (sem medidor/confirm) -->
                  <div class="mb-2" v-if="resumeMode">
                    <label class="form-label">Senha atual (a nova, já aplicada)</label>
                    <input type="password" class="form-control" v-model="curMaster"
                           autocomplete="off" :disabled="busy" required>
                  </div>

                  <!-- Mestra (ou a comum da replicada) -->
                  <template v-if="masterIncluded && !resumeMode">
                    <div class="mb-2">
                      <label class="form-label">
                        {{ replicated ? 'Nova senha (mestra e administrador)' : 'Nova senha mestra' }}
                      </label>
                      <input type="password" class="form-control" v-model="newM"
                             autocomplete="new-password" :disabled="busy" required>
                      <div class="progress mt-1" style="height:6px;">
                        <div class="progress-bar" :class="{
                            'bg-danger': meterM.score <= 1,
                            'bg-warning': meterM.score === 2 || (!meterM.ok && meterM.score > 2),
                            'bg-success': meterM.ok && meterM.score >= 3}"
                          :style="{ width: meterM.percent + '%' }"></div>
                      </div>
                    </div>
                    <div class="mb-3">
                      <label class="form-label">Confirmar nova senha</label>
                      <input type="password" class="form-control" v-model="newM2"
                             autocomplete="new-password" :disabled="busy" required>
                    </div>
                    <PasswordRequirements :items="reqMaster" class="d-block mb-2" />
                  </template>

                  <!-- Admin (só-admin ou ambas divergentes) -->
                  <template v-if="adminIncluded && !replicated">
                    <div class="mb-2">
                      <label class="form-label">Nova senha de administrador</label>
                      <input type="password" class="form-control" v-model="newA"
                             autocomplete="new-password" :disabled="busy" required>
                      <div class="progress mt-1" style="height:6px;">
                        <div class="progress-bar" :class="{
                            'bg-danger': meterA.score <= 1,
                            'bg-warning': meterA.score === 2 || (!meterA.ok && meterA.score > 2),
                            'bg-success': meterA.ok && meterA.score >= 3}"
                          :style="{ width: meterA.percent + '%' }"></div>
                      </div>
                    </div>
                    <div class="mb-3">
                      <label class="form-label">Confirmar senha de administrador</label>
                      <input type="password" class="form-control" v-model="newA2"
                             autocomplete="new-password" :disabled="busy" required>
                    </div>
                    <PasswordRequirements :items="reqAdmin" class="d-block mb-2" />
                  </template>

                  <!-- Confirmação explícita (D-d): nada roda sem este passo -->
                  <div class="alert alert-warning py-2 small" v-if="confirmed && !busy">
                    Confirmar agora?
                    <span v-if="masterIncluded"> Os arquivos protegidos serão
                      re-chaveados com esta senha; a sessão atual será
                      encerrada.</span>
                    <span v-else> Só o hash da senha de administrador será
                      regravado (0600).</span>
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
