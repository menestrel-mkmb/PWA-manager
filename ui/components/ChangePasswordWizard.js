// ChangePasswordWizard — aba "Segurança": troca de senhas mestra/admin
// (ciclo v3, plano change-master-password-cycle-v3 §4). O wizard pede as
// senhas ATUAIS com provas reais (mestra via sentinel, admin via bcrypt —
// zero-knowledge impede o servidor comparar): 1 senha no estado replicado,
// 2 no divergente. O formulário novo é o MESMO do setup (1 ou 2 pares,
// checkbox "mesma senha"); a única diferença é a prova das atuais. "Só
// admin" continua como atalho separado (D-c: toca só o hash) e, no estado
// divergente, também exige as duas atuais. Saga da mestra: 1) backup
// forçado (backup_id obrigatório e re-verificado server-side) → 2)
// verificação (sha256) → 3) troca em SSE (decrypt → rekey SQLCipher →
// reconfirm) → re-login (reauth_required). A senha mestra ANTIGA é provada
// no POST (old_aes_key_b64, §3.4 do plano v3). Trim de \r\n nos campos de
// senha (F2): ui/lib/crypto.js::trimPasswordEdges.
// Remediação do guard (§11): no bloqueio `encrypted_profiles` o painel
// mostra os 2 botões — "Descriptografar tudo" (enable-all + apply) e
// "Restaurar AES legados" (`/actions/restore {all:true}`) — habilitados
// pelo bloco `remediation` do status; sem CLI, sem console.
import { computed, onMounted, onUnmounted, ref } from "vue";
import { useAuthStore } from "../stores/auth.js";
import { useDashboardStore } from "../stores/dashboard.js";
import { useDialogStore } from "../stores/dialog.js";
import { Api } from "../lib/api.js";
import { CryptoUtil, trimPasswordEdges } from "../lib/crypto.js";
import { passwordRequirements, scorePassword } from "../lib/strength.js";
import PasswordPairFields from "./PasswordPairFields.js";

// Fases ao vivo (eventos SSE `stage`) — o dono acompanha o que o backend
// está fazendo SEM recorrer ao journalctl (feedback 2026-10-18).
const STAGE_LABELS = {
    decrypt: "Abrindo artefatos protegidos…",
    rekey: "Criando o novo banco cifrado (SQLCipher)…",
    reconfirm: "Gravando a sentinela da chave nova…",
};

export default {
    name: "ChangePasswordWizard",
    components: { PasswordPairFields },
    setup() {
        const auth = useAuthStore();
        const store = useDashboardStore();
        const dialog = useDialogStore();

        const status = ref(null);
        const maintenanceState = ref(null);
        const unlinkedSites = ref([]);
        const acknowledgeUnlinked = ref(false);
        const acknowledgedUnlinkedIds = ref([]);
        const operationId = ref("");
        const renewalRequired = ref(false);
        const renewalRemainingMin = ref(0);
        const recoveryBusy = ref(false);
        const restorePreview = ref(null);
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

        // ---- escopo: par (mestra+admin) ou atalho só-admin ----
        const adminOnly = ref(false);
        const samePassword = ref(true); // par novo unificado (SetupView)

        // ---- novas senhas ----
        const newM = ref("");
        const newM2 = ref("");
        const newA = ref("");
        const newA2 = ref("");

        const pre = computed(() => status.value?.preconditions);
        const stage = computed(() => status.value?.stage);
        const resumeMode = computed(() => stage.value === "reconfirm");
        const running = computed(() => !!stage.value && !result.value);

        // Escopo efetivo: o caminho principal sempre grava o PAR (iguais ou
        // diferentes); "só admin" é atalho separado (D-c).
        const scope = computed(() => {
            if (resumeMode.value) return "master";
            if (adminOnly.value) return "admin";
            if (noAdmin.value) return "master";
            return "both";
        });
        const masterIncluded = computed(() =>
            scope.value === "master" || scope.value === "both");
        const adminIncluded = computed(() =>
            scope.value === "admin" || scope.value === "both");
        // "Mesma senha" só vale no par principal; só-admin usa o par do admin.
        const unify = computed(() =>
            adminIncluded.value && !adminOnly.value && samePassword.value);
        // Nova mestra igual à atual: o backend recusa (400) — barra antes.
        const sameAsCurrent = computed(() =>
            masterIncluded.value && !resumeMode.value && masterOk.value
            && newM.value !== ""
            && trimPasswordEdges(newM.value) === trimPasswordEdges(curMaster.value));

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
            if (sameAsCurrent.value) return false;
            // Unificada: a senha do admin É a nova da mestra (um par só).
            if (adminIncluded.value && !unify.value && !(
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
                maintenanceState.value = status.value?.maintenance || null;
                unlinkedSites.value = status.value?.unlinked_sites || [];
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
                    adminOk.value = true;
                    samePassword.value = true;
                    divergent.value = false;
                } catch (e) {
                    if (e.status === 401) {
                        divergent.value = true; // pede a senha de admin
                        samePassword.value = false;
                    } else if (e.status === 409) {
                        noAdmin.value = true;   // só a mestra existe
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

        // Caminho principal: sempre o PAR novo (as duas atuais já provadas).
        // v4: o gate de 10 min é só atenção no início; se a sessão estiver
        // curta, o usuário renova (re-login) antes de criar o backup.
        async function continueFlow() {
            if (!adminOk.value && !noAdmin.value) return;
            if (!auth.expiresAt) await auth.checkSession();
            if (auth.remainingSeconds() < 600) {
                renewalRemainingMin.value = Math.max(
                    0, Math.ceil(auth.remainingSeconds() / 60),
                );
                renewalRequired.value = true;
                return;
            }
            adminOnly.value = false;
            advanceAfterCurrent();
        }

        function renewForMaintenance() {
            auth.returnToSecurity = true;
            auth.backToLogin();
        }

        function cancelRenewal() {
            renewalRequired.value = false;
        }

        // Atalho separado: grava só o hash do admin (D-c). Em divergente as
        // duas atuais já foram provadas; em replicada uma prova vale pelas duas.
        function startAdminOnly() {
            if (!adminOk.value) return;
            adminOnly.value = true;
            advanceAfterCurrent();
        }

        // Saga step 1: backup de personas+scripts (forçado pelo backend no POST)
        const backup = ref(null);   // payload (backup_id, dir…)
        const verified = ref(null); // payload da verificação (sha256)

        async function createBackup() {
            busy.value = true;
            errorMsg.value = "";
            verified.value = null; // novo backup invalida a verificação anterior
            restorePreview.value = null;
            try {
                const ackIds = acknowledgeUnlinked.value
                    ? unlinkedSites.value.map(s => s.app_id)
                    : [];
                backup.value = await Api.post("/vault/password-switch/backup", {
                    acknowledge_unlinked: acknowledgeUnlinked.value,
                    acknowledged_unlinked_ids: ackIds,
                });
                if (!backup.value?.backup_id) {
                    throw new Error("O servidor não devolveu um backup válido.");
                }
                operationId.value = backup.value.operation_id || "";
                unlinkedSites.value = backup.value.unlinked_sites || [];
                acknowledgedUnlinkedIds.value = ackIds;
                currentPhase.value = "verificar";
            } catch (e) {
                const detail = e.detail || {};
                if (detail.unlinked_sites) {
                    unlinkedSites.value = detail.unlinked_sites;
                    acknowledgeUnlinked.value = false;
                    acknowledgedUnlinkedIds.value = [];
                }
                errorMsg.value = hintOf(e);
            }
            busy.value = false;
        }

        function backToBackup() {
            currentPhase.value = "backup";
            backup.value = null;
            verified.value = null;
            operationId.value = "";
            errorMsg.value = "";
        }

        // Saga step 2: verificação do backup (sha256 + contagens)
        async function verifyBackup() {
            if (!backup.value?.backup_id) {
                errorMsg.value = "Backup ausente — crie o backup novamente.";
                currentPhase.value = "backup";
                return;
            }
            busy.value = true;
            errorMsg.value = "";
            try {
                verified.value = await Api.post(
                    "/vault/password-switch/verify-backup",
                    { backup_id: backup.value.backup_id },
                );
                if (verified.value?.unlinked_sites) {
                    unlinkedSites.value = verified.value.unlinked_sites;
                }
                currentPhase.value = "nova";
            } catch (e) {
                const detail = e.detail || {};
                if (detail.unlinked_sites) {
                    unlinkedSites.value = detail.unlinked_sites;
                    acknowledgeUnlinked.value = false;
                    acknowledgedUnlinkedIds.value = [];
                }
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
            adminOnly.value = false;
            samePassword.value = true;
            curMaster.value = "";
            curAdmin.value = "";
            oldKeyB64 = "";
            backup.value = null;
            verified.value = null;
            currentPhase.value = "senhas";
            confirmed.value = false;
            adminChanged.value = false;
        }

        async function submit() {
            if (!confirmed.value || busy.value || !formOk.value) return;
            errorMsg.value = "";
            result.value = null;
            liveStage.value = "";
            try {
                // v4: no caminho principal, a admin e a mestra vão no MESMO
                // POST/lock. "Só admin" continua instantâneo e separado.
                if (!masterIncluded.value) {
                    busy.value = true;
                    phase.value = "Trocando a senha de administrador…";
                    await Api.post("/vault/admin-password", {
                        current_admin_password: trimPasswordEdges(
                            replicated.value ? curMaster.value : curAdmin.value,
                        ),
                        new_admin_password: trimPasswordEdges(newA.value),
                    });
                    adminDone.value = true;
                    busy.value = false;
                    confirmed.value = false;
                    newA.value = newA2.value = "";
                    loadStatus();
                    return;
                }

                if (!backup.value?.backup_id) {
                    errorMsg.value = "Backup pré-troca ausente — recomece no passo do backup.";
                    currentPhase.value = "backup";
                    confirmed.value = false;
                    return;
                }

                busy.value = true;

                // Renovação silenciosa no POST: o gate de 10 min do
                // "Continuar" é atenção; aqui já estamos no fluxo.
                if (auth.remainingSeconds() < 600) {
                    phase.value = "Renovando a sessão para a manutenção…";
                    await auth.renewSession();
                }

                const params = await Api.get("/config/crypto-params");
                phase.value = "Derivando a nova chave (neste navegador)…";
                const newKey = await CryptoUtil.deriveKey(
                    trimPasswordEdges(
                        resumeMode.value ? curMaster.value : newM.value,
                    ),
                    params.salt_b64, params.iterations,
                );

                const body = {
                    old_aes_key_b64: oldKeyB64,
                    new_aes_key_b64: CryptoUtil.toBase64(newKey),
                    backup_id: backup.value.backup_id,
                    operation_id: operationId.value || backup.value.operation_id,
                    acknowledge_unlinked: acknowledgeUnlinked.value,
                    acknowledged_unlinked_ids: acknowledgedUnlinkedIds.value,
                    include_admin: adminIncluded.value,
                    resume: resumeMode.value,
                };
                if (adminIncluded.value) {
                    body.current_admin_password = trimPasswordEdges(
                        replicated.value ? curMaster.value : curAdmin.value,
                    );
                    body.new_admin_password = trimPasswordEdges(
                        unify.value ? newM.value : newA.value,
                    );
                }

                phase.value = "Trocando senha mestra (fases ao vivo)…";
                await Api.streamSSE(
                    "/vault/password-switch",
                    body,
                    {
                        stage: (data) => {
                            liveStage.value = data.stage;
                            phase.value = STAGE_LABELS[data.stage]
                                || "Trocando senha mestra…";
                        },
                        complete: (data) => {
                            result.value = data;
                            adminChanged.value = adminIncluded.value;
                            phase.value = "";
                            liveStage.value = "";
                            if (data.reauth_required) {
                                auth.errorMessage = "";
                            }
                        },
                        error: (data) => {
                            const msg = data?.error || "Falha na troca.";
                            errorMsg.value = msg;
                            phase.value = "";
                        },
                    },
                );
            } catch (e) {
                const detail = e.detail || {};
                if (detail.unlinked_sites) {
                    unlinkedSites.value = detail.unlinked_sites;
                    acknowledgeUnlinked.value = false;
                    acknowledgedUnlinkedIds.value = [];
                }
                errorMsg.value = hintOf(e);
                phase.value = "";
            }
            busy.value = false;
            confirmed.value = false;
            newM.value = newM2.value = newA.value = newA2.value = "";
            loadStatus();
        }

        function backToLogin() {
            auth.backToLogin();
        }

        // ---------------------------------------------------- recuperação v4
        async function previewRestore() {
            recoveryBusy.value = true;
            errorMsg.value = "";
            try {
                restorePreview.value = await Api.get(
                    "/vault/password-switch/restore/preview",
                );
            } catch (e) {
                errorMsg.value = hintOf(e);
            } finally {
                recoveryBusy.value = false;
            }
        }

        function restoreSummary() {
            const p = restorePreview.value;
            if (!p) return "";
            const b = p.backup_counts || {};
            const c = p.current_counts || {};
            const diffs = p.differences || {};
            const lines = [
                `Backup: ${b.personas || 0} persona(s), ${b.sites || 0} site(s), `
                + `${b.scripts || 0} script(s).`,
                `Atual: ${c.personas || 0} persona(s), ${c.sites || 0} site(s), `
                + `${c.scripts || 0} script(s).`,
            ];
            const changes = [];
            for (const [k, v] of Object.entries(diffs)) {
                if (Array.isArray(v) && v.length) changes.push(`${k}: ${v.join(", ")}`);
                else if (v === true) changes.push(k);
            }
            if (changes.length) lines.push("Diferenças: " + changes.join("; "));
            lines.push("A admin anterior será restaurada; o banco permanece na mestra atual.");
            return lines.join("\n");
        }

        async function restoreMaintenance() {
            if (!restorePreview.value) await previewRestore();
            if (!restorePreview.value) return;
            const typed = await dialog.prompt(
                restoreSummary() + "\n\nDigite RESTAURAR para confirmar.",
                {
                    title: "Restaurar backup pré-troca",
                    label: "Restaurar",
                    danger: true,
                    placeholder: "RESTAURAR",
                },
            );
            if (typed !== "RESTAURAR") return;
            recoveryBusy.value = true;
            errorMsg.value = "";
            try {
                await Api.post("/vault/password-switch/restore", {
                    operation_id: maintenanceState.value?.operation_id,
                    backup_id: restorePreview.value.backup_id,
                    confirm: "RESTAURAR",
                });
                restorePreview.value = null;
                await loadStatus();
                await store.load();
            } catch (e) {
                errorMsg.value = hintOf(e);
            } finally {
                recoveryBusy.value = false;
            }
        }

        async function discardMaintenance() {
            const failed = maintenanceState.value?.state === "failed";
            const typed = await dialog.prompt(
                (failed
                    ? "Descartar a falha remove o vínculo guiado; o backup C e o "
                      + "env.bak permanecem no disco. Uma nova troca será liberada."
                    : "Cancelar a manutenção remove o vínculo guiado; o backup "
                      + "C e o env.bak permanecem no disco. Uma nova troca será "
                      + "liberada.")
                + "\n\nDigite DESCARTAR para confirmar.",
                {
                    title: failed ? "Descartar manutenção" : "Cancelar manutenção",
                    label: failed ? "Descartar" : "Cancelar manutenção",
                    danger: true,
                    placeholder: "DESCARTAR",
                },
            );
            if (typed !== "DESCARTAR") return;
            recoveryBusy.value = true;
            errorMsg.value = "";
            try {
                await Api.post("/vault/password-switch/discard", {
                    operation_id: maintenanceState.value?.operation_id,
                    confirm: "DESCARTAR",
                });
                await loadStatus();
            } catch (e) {
                errorMsg.value = hintOf(e);
            } finally {
                recoveryBusy.value = false;
            }
        }

        async function resumeMaintenance() {
            recoveryBusy.value = true;
            errorMsg.value = "";
            try {
                await Api.post("/vault/password-switch/resume", {
                    operation_id: maintenanceState.value?.operation_id,
                });
                await loadStatus();
            } catch (e) {
                errorMsg.value = hintOf(e);
            } finally {
                recoveryBusy.value = false;
            }
        }

        async function cancelActiveMaintenance() {
            const ok = await dialog.confirm(
                "Cancelar a manutenção antes do rekey? O DB e o sentinel "
                + "continuam consistentes; a troca não será aplicada.",
                { title: "Cancelar manutenção", label: "Cancelar manutenção", danger: true },
            );
            if (!ok) return;
            recoveryBusy.value = true;
            try {
                await Api.post("/vault/password-switch/cancel", {
                    operation_id: maintenanceState.value?.operation_id,
                });
                await loadStatus();
            } catch (e) {
                errorMsg.value = hintOf(e);
            } finally {
                recoveryBusy.value = false;
            }
        }

        return {
            auth, status, loading, busy, phase, liveStage, errorMsg, result,
            adminDone, adminChanged, confirmed, pre, stage, resumeMode, running,
            steps, currentPhase, phaseIdx, formOk, curMaster, curAdmin,
            masterOk, adminOk, replicated, divergent, noAdmin, verifying,
            adminOnly, samePassword, masterIncluded, adminIncluded, unify,
            sameAsCurrent, newM, newM2, newA, newA2, badgeClass, loadStatus,
            verifyMaster, verifyAdmin, continueFlow, startAdminOnly,
            createBackup, verifyBackup, backToBackup, backup, verified,
            operationId, maintenanceState, unlinkedSites, acknowledgeUnlinked,
            renewalRequired, renewalRemainingMin, renewForMaintenance,
            cancelRenewal, recoveryBusy, restorePreview,
            previewRestore, restoreSummary, restoreMaintenance,
            discardMaintenance, resumeMaintenance, cancelActiveMaintenance,
            startConfirm, submit, backToLogin,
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

            <!-- v4: recuperação de manutenção (interrupted/failed/active) -->
            <template v-else-if="maintenanceState && ['failed', 'interrupted', 'active'].includes(maintenanceState.state)">
              <div class="alert"
                   :class="maintenanceState.state === 'failed' ? 'alert-danger' : 'alert-warning'">
                <strong v-if="maintenanceState.state === 'failed'">Manutenção falhou.</strong>
                <strong v-else-if="maintenanceState.state === 'interrupted'">Manutenção interrompida.</strong>
                <strong v-else>Manutenção em andamento.</strong>
                <div class="small mt-1">{{ maintenanceState.hint || 'Resolva a manutenção antes de qualquer mutação.' }}</div>
                <div class="small mt-1" v-if="maintenanceState.operation_id">
                  Operação: <code>{{ maintenanceState.operation_id }}</code>
                  <span v-if="maintenanceState.phase"> · fase: <code>{{ maintenanceState.phase }}</code></span>
                </div>
              </div>

              <template v-if="maintenanceState.state === 'failed'">
                <div v-if="restorePreview" class="alert alert-light border py-2 small">
                  <pre class="mb-0" style="white-space:pre-wrap">{{ restoreSummary() }}</pre>
                </div>
                <button class="btn btn-primary w-100 mb-2"
                        :disabled="recoveryBusy" @click="previewRestore">
                  <span v-if="recoveryBusy" class="spinner-border spinner-border-sm me-1"></span>
                  <i v-else class="bi bi-eye me-1"></i>Ver prévia do restore
                </button>
                <button class="btn btn-danger w-100 mb-2"
                        :disabled="recoveryBusy" @click="restoreMaintenance">
                  <i class="bi bi-arrow-counterclockwise me-1"></i>Restaurar backup pré-troca
                </button>
                <button class="btn btn-outline-secondary w-100"
                        :disabled="recoveryBusy" @click="discardMaintenance">
                  Descartar falha e continuar
                </button>
              </template>

              <template v-else-if="maintenanceState.state === 'interrupted'">
                <button class="btn btn-primary w-100 mb-2"
                        :disabled="recoveryBusy" @click="resumeMaintenance">
                  <span v-if="recoveryBusy" class="spinner-border spinner-border-sm me-1"></span>
                  <i v-else class="bi bi-play-fill me-1"></i>Retomar manutenção
                </button>
                <button class="btn btn-outline-secondary w-100"
                        :disabled="recoveryBusy" @click="discardMaintenance">
                  Cancelar manutenção
                </button>
              </template>

              <template v-else>
                <button class="btn btn-outline-danger w-100"
                        :disabled="recoveryBusy" @click="cancelActiveMaintenance">
                  Cancelar manutenção (antes do rekey)
                </button>
              </template>
            </template>

            <!-- Sucesso da mestra: sessão antiga invalidada (reauth_required) -->
            <template v-else-if="result && result.reauth_required">
              <div class="alert alert-success">
                <i class="bi bi-check-circle me-1"></i>
                {{ result.message || 'Senha mestre alterada.' }}
              </div>
              <p class="small text-secondary" v-if="result.rekeyed !== undefined">
                Banco re-chaveado: <strong>{{ result.rekeyed ? 'sim' : 'não precisou' }}</strong>.
              </p>
              <p class="small text-secondary" v-if="adminChanged">
                A senha de administrador <strong>também foi trocada</strong> —
                use a nova no próximo login.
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

            <!-- Falha do run: estado depende da fase (não afirmar "senha antiga") -->
            <template v-else-if="result && !result.complete">
              <div class="alert alert-danger">
                A troca <strong>não concluiu</strong>. Se a falha foi antes do
                rekey, as senhas continuam as anteriores; se o rekey já
                concluiu, o banco está na <strong>nova mestra</strong> e a
                admin foi restaurada. Use a recuperação da aba Segurança;
                não apague nada. Backup pré-troca:
                <code>{{ result.backup?.dir || 'data/backups/' }}</code>.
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

              <!-- Passo: senhas atuais (1 ou 2 provas reais — D-a/D-b) -->
              <template v-if="currentPhase === 'senhas'">
                <p class="text-secondary small">
                  Este gerenciador tem <strong>duas senhas</strong>: a de
                  administrador (login) e a mestra (cofre). Confirme quantas
                  existem hoje — a troca só libera com todas provadas.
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

                <div v-if="replicated" class="alert alert-success py-2 small mb-2">
                  Senha única detectada — a mestra e a administradora são o
                  mesmo string. As duas foram provadas.
                </div>

                <div v-else-if="noAdmin" class="alert alert-light border py-2 small mb-2">
                  Não há senha de administrador configurada — só a mestra
                  existe nesta instalação.
                </div>

                <!-- Divergente: as DUAS atuais são obrigatórias (§4.2). -->
                <div v-else-if="divergent && !adminOk" class="mb-2">
                  <div class="alert alert-warning py-2 small">
                    Senha mestra correta — a senha de administrador é
                    <strong>DIFERENTE</strong>. Informe-a: as duas são
                    obrigatórias nesta troca.
                  </div>
                  <label class="form-label">Senha de administrador (atual)</label>
                  <input type="password" class="form-control" v-model="curAdmin"
                         autocomplete="off" :disabled="verifying" required>
                  <button class="btn btn-primary w-100 mt-2" :disabled="!curAdmin || verifying"
                          @click="verifyAdmin">
                    {{ verifying ? 'Verificando…' : 'Verificar senha de administrador' }}
                  </button>
                </div>

                <!-- Todas as atuais provadas: par (principal) ou só-admin -->
                <div v-if="replicated || adminOk || noAdmin">
                  <div v-if="divergent && adminOk" class="alert alert-info py-2 small mb-2">
                    As duas senhas atuais foram provadas. O caminho principal
                    troca o par; "só admin" grava apenas o hash.
                  </div>
                  <button class="btn btn-primary w-100 mt-2" @click="continueFlow">
                    Continuar
                  </button>
                  <button v-if="!noAdmin" class="btn btn-outline-secondary w-100 mt-2"
                          @click="startAdminOnly">
                    Trocar só a senha de administrador (instantâneo, sem saga)
                  </button>
                </div>
              </template>

              <!-- Passo: backup forçado de personas+scripts -->
              <template v-else-if="currentPhase === 'backup'">
                <p class="text-secondary small">
                  Antes de re-chavear, um backup de <strong>personas, sites e
                  scripts</strong> é gravado em <code>data/backups/</code>.
                  Ele é a rede de segurança: se a troca falhar no meio,
                  é dele que se restauram personas e scripts.
                </p>

                <div v-if="unlinkedSites.length" class="alert alert-warning py-2 small">
                  <strong>Sites sem persona não entram no backup.</strong>
                  <ul class="mb-1 mt-1">
                    <li v-for="s in unlinkedSites" :key="s.app_id">
                      {{ s.name || s.app_id }} <span class="text-secondary">({{ s.url }})</span>
                    </li>
                  </ul>
                  Eles não são criptografados, mas não serão restaurados a partir
                  deste backup. Vincule-os em Personas ou continue ciente.
                  <div class="form-check mt-2">
                    <input class="form-check-input" type="checkbox" id="ack-unlinked"
                           v-model="acknowledgeUnlinked">
                    <label class="form-check-label" for="ack-unlinked">
                      Continuar sem vincular esses sites
                    </label>
                  </div>
                  <button class="btn btn-sm btn-outline-secondary mt-2"
                          :disabled="busy" @click="loadStatus">
                    <i class="bi bi-arrow-clockwise me-1"></i>Atualizar lista
                  </button>
                </div>

                <button class="btn btn-primary w-100"
                        :disabled="busy || (unlinkedSites.length > 0 && !acknowledgeUnlinked)"
                        @click="createBackup">
                  <i class="bi bi-download me-1"></i>
                  {{ busy ? 'Criando backup…' : 'Criar backup de personas, sites e scripts' }}
                </button>
                <div v-if="backup" class="alert alert-light border py-2 small mt-3">
                  <code>{{ backup.dir }}</code>
                  ({{ backup.personas }} persona(s), {{ backup.sites }} site(s),
                  {{ backup.profiles }} perfil(is), {{ backup.scripts }} script(s))
                </div>
              </template>

              <!-- Passo: verificação do backup -->
              <template v-else-if="currentPhase === 'verificar'">
                <p class="text-secondary small">
                  Backup criado em <code>{{ backup?.dir || '—' }}</code>.
                  O servidor relê os arquivos (sha256), confere o
                  <strong>latest da operação</strong> e compara personas,
                  sites e scripts com o estado atual.
                </p>
                <button class="btn btn-primary w-100" :disabled="busy"
                        @click="verifyBackup">
                  <i class="bi bi-check2-square me-1"></i>
                  {{ busy ? 'Verificando…' : 'Verificar backup' }}
                </button>
                <button v-if="errorMsg" class="btn btn-outline-secondary w-100 mt-2"
                        :disabled="busy" @click="backToBackup">
                  <i class="bi bi-arrow-left me-1"></i>Criar novo backup
                </button>
                <div v-if="unlinkedSites.length" class="alert alert-warning py-2 small mt-2">
                  Ainda há sites sem persona que não entram neste backup:
                  {{ unlinkedSites.map(s => s.name || s.app_id).join(', ') }}.
                  Se a lista mudou depois do backup, crie um novo.
                </div>
                <div v-if="verified" class="alert alert-success py-2 small mt-3">
                  Backup verificado — pronto para trocar.
                  <div v-if="verified.backup_counts" class="mt-1">
                    {{ verified.backup_counts.personas }} persona(s),
                    {{ verified.backup_counts.sites }} site(s),
                    {{ verified.backup_counts.scripts }} script(s).
                  </div>
                </div>
              </template>

              <!-- Passo: nova(s) senha(s) — MESMO formulário do setup (§4.1) -->
              <template v-else-if="currentPhase === 'nova'">
                <p class="text-secondary small" v-if="resumeMode">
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

                  <template v-else>
                    <div v-if="adminIncluded && masterIncluded" class="form-check mb-3">
                      <input class="form-check-input" type="checkbox"
                             id="wiz-same-pwd" v-model="samePassword" :disabled="busy">
                      <label class="form-check-label small" for="wiz-same-pwd">
                        Usar a mesma senha para administrador e mestre
                      </label>
                    </div>

                    <PasswordPairFields v-if="unify"
                                        v-model="newM" v-model:second="newM2"
                                        label="Nova senha única (mestra e administrador)"
                                        class="mb-3" :disabled="busy" />
                    <template v-else>
                      <PasswordPairFields v-if="adminIncluded"
                                          v-model="newA" v-model:second="newA2"
                                          label="Nova senha de administrador"
                                          confirm-label="Confirmar senha de administrador"
                                          class="mb-2" :disabled="busy" />
                      <PasswordPairFields v-if="masterIncluded"
                                          v-model="newM" v-model:second="newM2"
                                          label="Nova senha mestra"
                                          confirm-label="Confirmar nova senha mestra"
                                          class="mb-3" :disabled="busy" />
                    </template>

                    <div v-if="unify" class="alert alert-info py-2 small">
                      A mesma senha nova será gravada para administrador e mestra.
                    </div>
                    <div v-else-if="adminIncluded && masterIncluded"
                         class="alert alert-light border py-2 small">
                      As duas senhas novas são independentes — podem ser
                      iguais ou diferentes.
                    </div>

                    <div v-if="sameAsCurrent" class="alert alert-warning py-2 small">
                      A nova senha mestra é igual à atual — o servidor recusa
                      a troca (a chave não mudaria). Escolha outra.
                    </div>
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

        <!-- v4: gate de atenção da sessão (10 min) -->
        <div v-if="renewalRequired" class="pwm-modal-backdrop">
          <div class="pwm-modal" style="width: min(460px, 94vw)" role="alertdialog"
               aria-modal="true" aria-labelledby="pwm-renew-title">
            <div class="pwm-modal-header">
              <span id="pwm-renew-title">
                <i class="bi bi-clock-history me-2"></i>Renove a sessão para continuar a troca
              </span>
            </div>
            <div class="pwm-modal-body" style="padding: 1.25rem 1rem">
              <p class="mb-2">
                Para garantir o ciclo de verificação e manutenção, pedimos que
                você renove a sessão do PWA Manager. Feche todos os PWAs e dê
                atenção à troca de senha para evitar perda de dados sensíveis
                ou relevantes.
              </p>
              <p class="mb-0 text-secondary small">
                A sessão atual tem {{ renewalRemainingMin }} min restantes; o
                mínimo para iniciar a manutenção é 10 min.
              </p>
            </div>
            <div class="pwm-modal-footer">
              <button type="button" class="btn btn-outline-secondary"
                      @click="cancelRenewal">Cancelar</button>
              <button type="button" class="btn btn-primary" autofocus
                      @click="renewForMaintenance">Entrar de novo e renovar</button>
            </div>
          </div>
        </div>
      </div>
    `,
};
