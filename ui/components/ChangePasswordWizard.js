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
import { t } from "../lib/i18n.js";
import { passwordRequirements, scorePassword } from "../lib/strength.js";
import PasswordPairFields from "./PasswordPairFields.js";

// Fases ao vivo (eventos SSE `stage`) — o dono acompanha o que o backend
// está fazendo SEM recorrer ao journalctl (feedback 2026-10-18).
const STAGE_LABELS = {
    decrypt: "security.stage.decrypt",
    rekey: "security.stage.rekey",
    reconfirm: "security.stage.reconfirm",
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
        const newPage = ref("admin"); // admin | master (par independente)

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
            if (resumeMode.value) {
                return [
                    t("security.steps.backup"),
                    t("security.steps.verify"),
                    t("security.steps.done"),
                ];
            }
            return masterIncluded.value
                ? [
                    t("security.steps.currentPasswords"),
                    t("security.steps.backup"),
                    t("security.steps.verify"),
                    t("security.steps.newPassword"),
                    t("security.steps.done"),
                ]
                : [
                    t("security.steps.currentPasswords"),
                    t("security.steps.newPassword"),
                    t("security.steps.done"),
                ];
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
        const adminNewOk = computed(() =>
            meterA.value.ok && newA.value !== "" && newA.value === newA2.value);
        const masterNewOk = computed(() =>
            meterM.value.ok && newM.value !== "" && newM.value === newM2.value);
        const twoNewPages = computed(() =>
            !resumeMode.value && adminIncluded.value && masterIncluded.value);
        const onMasterNewPage = computed(() =>
            twoNewPages.value && !unify.value && newPage.value === "master");

        const formOk = computed(() => {
            if (busy.value || result.value || adminDone.value) return false;
            if (pre.value && !pre.value.ok) return false;
            if (resumeMode.value) return masterOk.value && curMaster.value !== "";
            if (currentPhase.value === "senhas") return true;
            if (currentPhase.value !== "nova") return true;
            if (twoNewPages.value) {
                if (unify.value) return masterNewOk.value && !sameAsCurrent.value;
                if (newPage.value === "admin") return adminNewOk.value;
                return masterNewOk.value && !sameAsCurrent.value;
            }
            if (adminIncluded.value && !unify.value) {
                return adminNewOk.value;
            }
            if (masterIncluded.value) {
                return masterNewOk.value && !sameAsCurrent.value;
            }
            return true;
        });

        function hintOf(e) {
            return e?.detail?.hint || e?.detail?.message || e?.message
                || t("security.error.generic");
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
                store.pushToast(t("security.remedy.decryptFailed", {
                    error: hintOf(e),
                }), "danger");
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
                    store.pushToast(t("security.remedy.restorePartial", {
                        count: n,
                        failed: r.failed.length,
                        errors: r.failed.map(f => f.error).join("; "),
                    }), "warning");
                } else {
                    store.pushToast(t("security.remedy.restored", {
                        count: n,
                    }), "success");
                }
            } catch (e) {
                store.pushToast(t("security.remedy.restoreFailed", {
                    error: hintOf(e),
                }), "danger");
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

        async function deriveCurrentKey(password) {
            const params = await Api.get("/config/crypto-params");
            phase.value = t("security.phase.derivingCurrent");
            try {
                const key = await CryptoUtil.deriveKey(
                    password, params.salt_b64, params.iterations,
                );
                return CryptoUtil.toBase64(key);
            } finally {
                phase.value = "";
            }
        }

        // Prova da mestra ATUAL (sentinel) — usada na retomada, no fallback
        // sem admin e no divergente depois de a admin já ter sido provada.
        async function verifyMaster() {
            if (verifying.value || masterOk.value || !curMaster.value) return;
            verifying.value = true;
            errorMsg.value = "";
            try {
                const key = await deriveCurrentKey(trimPasswordEdges(curMaster.value));
                await Api.post("/vault/password-switch/verify-master", {
                    aes_key_b64: key,
                });
                oldKeyB64 = key;
                masterOk.value = true;
                if (resumeMode.value) {
                    // Retomada: conclui a mestra; nada de admin aqui.
                    advanceAfterCurrent();
                }
            } catch (e) {
                errorMsg.value = hintOf(e);
                oldKeyB64 = "";
                phase.value = "";
            } finally {
                verifying.value = false;
            }
        }

        // Prova da admin ATUAL (bcrypt) — ordem do login: admin primeiro e,
        // em seguida, tenta a MESMA senha como mestra (auto-unlock). Passou
        // nas duas = senha única; 401 na mestra = divergente pede a mestra.
        async function verifyAdmin() {
            if (verifying.value || adminOk.value || !curAdmin.value) return;
            verifying.value = true;
            errorMsg.value = "";
            const adminPwd = trimPasswordEdges(curAdmin.value);
            try {
                try {
                    await Api.post("/vault/password-switch/verify-admin", {
                        admin_password: adminPwd,
                    });
                } catch (e) {
                    if (e.status === 409) {
                        noAdmin.value = true; // sem hash admin: só a mestra
                    } else {
                        errorMsg.value = hintOf(e);
                    }
                    return;
                }
                adminOk.value = true;
                try {
                    const key = await deriveCurrentKey(adminPwd);
                    await Api.post("/vault/password-switch/verify-master", {
                        aes_key_b64: key,
                    });
                    oldKeyB64 = key;
                    masterOk.value = true;
                    replicated.value = true;
                    divergent.value = false;
                    samePassword.value = true;
                    curMaster.value = adminPwd;
                } catch (e) {
                    oldKeyB64 = "";
                    masterOk.value = false;
                    if (e.status === 401) {
                        divergent.value = true;
                        samePassword.value = false;
                        curMaster.value = "";
                    } else {
                        errorMsg.value = hintOf(e);
                    }
                }
            } finally {
                verifying.value = false;
                phase.value = "";
            }
        }

        // Caminho principal: sempre o PAR novo (as duas atuais já provadas).
        // v4: o gate de 10 min é só atenção no início; se a sessão estiver
        // curta, o usuário renova (re-login) antes de criar o backup.
        async function continueFlow() {
            if (!(masterOk.value && (adminOk.value || noAdmin.value))) return;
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
                    throw new Error(t("security.error.invalidBackup"));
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
                errorMsg.value = t("security.error.backupMissing");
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

        function goMasterNew() {
            if (!twoNewPages.value || unify.value || !adminNewOk.value) return;
            newPage.value = "master";
        }

        function backToAdminNew() {
            newPage.value = "admin";
            confirmed.value = false;
        }

        function onNewSubmit() {
            if (twoNewPages.value && !unify.value && newPage.value === "admin") {
                goMasterNew();
                return;
            }
            startConfirm();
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
            newPage.value = "admin";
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
                    phase.value = t("security.phase.switchingAdmin");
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
                    newPage.value = "admin";
                    loadStatus();
                    return;
                }

                if (!backup.value?.backup_id) {
                    errorMsg.value = t("security.error.backupPreMissing");
                    currentPhase.value = "backup";
                    confirmed.value = false;
                    return;
                }

                busy.value = true;

                // Renovação silenciosa no POST: o gate de 10 min do
                // "Continuar" é atenção; aqui já estamos no fluxo.
                if (auth.remainingSeconds() < 600) {
                    phase.value = t("security.phase.renewing");
                    await auth.renewSession();
                }

                const params = await Api.get("/config/crypto-params");
                phase.value = t("security.phase.derivingNew");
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

                phase.value = t("security.phase.switchingMaster");
                await Api.streamSSE(
                    "/vault/password-switch",
                    body,
                    {
                        stage: (data) => {
                            liveStage.value = data.stage;
                            phase.value = STAGE_LABELS[data.stage]
                                ? t(STAGE_LABELS[data.stage])
                                : t("security.phase.switchingMasterShort");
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
                            const msg = data?.error || t("security.error.switchFailed");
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
            newPage.value = "admin";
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
                t("security.restore.backupLine", {
                    personas: b.personas || 0,
                    sites: b.sites || 0,
                    scripts: b.scripts || 0,
                }),
                t("security.restore.currentLine", {
                    personas: c.personas || 0,
                    sites: c.sites || 0,
                    scripts: c.scripts || 0,
                }),
            ];
            const changes = [];
            for (const [k, v] of Object.entries(diffs)) {
                if (Array.isArray(v) && v.length) changes.push(`${k}: ${v.join(", ")}`);
                else if (v === true) changes.push(k);
            }
            if (changes.length) {
                lines.push(t("security.restore.differences", {
                    changes: changes.join("; "),
                }));
            }
            lines.push(t("security.restore.warning"));
            return lines.join("\n");
        }

        async function restoreMaintenance() {
            if (!restorePreview.value) await previewRestore();
            if (!restorePreview.value) return;
            const typed = await dialog.prompt(
                restoreSummary() + t("security.restore.confirmPrompt"),
                {
                    title: t("security.restore.title"),
                    label: t("security.restore.label"),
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
                t(failed
                    ? "security.discard.failedPrompt"
                    : "security.discard.cancelPrompt")
                + t("security.discard.confirmPrompt"),
                {
                    title: t(failed
                        ? "security.discard.titleFailed"
                        : "security.discard.titleCancel"),
                    label: t(failed
                        ? "security.discard.labelFailed"
                        : "security.discard.labelCancel"),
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
                t("security.cancelActive.prompt"),
                {
                    title: t("security.maintenance.cancel"),
                    label: t("security.maintenance.cancel"),
                    danger: true,
                },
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
            sameAsCurrent, newM, newM2, newA, newA2, newPage, twoNewPages,
            onMasterNewPage, adminNewOk, masterNewOk, goMasterNew,
            backToAdminNew, onNewSubmit,
            badgeClass, loadStatus,
            verifyMaster, verifyAdmin, continueFlow, startAdminOnly,
            createBackup, verifyBackup, backToBackup, backup, verified,
            operationId, maintenanceState, unlinkedSites, acknowledgeUnlinked,
            renewalRequired, renewalRemainingMin, renewForMaintenance,
            cancelRenewal, recoveryBusy, restorePreview,
            previewRestore, restoreSummary, restoreMaintenance,
            discardMaintenance, resumeMaintenance, cancelActiveMaintenance,
            startConfirm, submit, backToLogin,
            rem, remedyBusy, decryptAll, restoreLegacy, t,
        };
    },
    template: `
      <div class="p-3 overflow-auto" style="height:100%;">
        <div class="card shadow-sm mx-auto" style="max-width:560px;">
          <div class="card-body p-4">
            <h5 class="card-title mb-2">
              <i class="bi bi-key me-2"></i>{{ t("security.title") }}
            </h5>

            <div v-if="loading" class="text-secondary">{{ t("security.loading") }}</div>

            <!-- v4: recuperação de manutenção (interrupted/failed/active) -->
            <template v-else-if="maintenanceState && ['failed', 'interrupted', 'active'].includes(maintenanceState.state)">
              <div class="alert"
                   :class="maintenanceState.state === 'failed' ? 'alert-danger' : 'alert-warning'">
                <strong v-if="maintenanceState.state === 'failed'">{{ t("security.maintenance.failed") }}</strong>
                <strong v-else-if="maintenanceState.state === 'interrupted'">{{ t("security.maintenance.interrupted") }}</strong>
                <strong v-else>{{ t("security.maintenance.active") }}</strong>
                <div class="small mt-1">{{ maintenanceState.hint || t("security.maintenance.defaultHint") }}</div>
                <div class="small mt-1" v-if="maintenanceState.operation_id">
                  {{ t("security.maintenance.operation") }} <code>{{ maintenanceState.operation_id }}</code>
                  <span v-if="maintenanceState.phase"> · {{ t("security.maintenance.phase") }} <code>{{ maintenanceState.phase }}</code></span>
                </div>
              </div>

              <template v-if="maintenanceState.state === 'failed'">
                <div v-if="restorePreview" class="alert alert-light border py-2 small">
                  <pre class="mb-0" style="white-space:pre-wrap">{{ restoreSummary() }}</pre>
                </div>
                <button class="btn btn-primary w-100 mb-2"
                        :disabled="recoveryBusy" @click="previewRestore">
                  <span v-if="recoveryBusy" class="spinner-border spinner-border-sm me-1"></span>
                  <i v-else class="bi bi-eye me-1"></i>{{ t("security.maintenance.preview") }}
                </button>
                <button class="btn btn-danger w-100 mb-2"
                        :disabled="recoveryBusy" @click="restoreMaintenance">
                  <i class="bi bi-arrow-counterclockwise me-1"></i>{{ t("security.maintenance.restore") }}
                </button>
                <button class="btn btn-outline-secondary w-100"
                        :disabled="recoveryBusy" @click="discardMaintenance">
                  {{ t("security.maintenance.discardFailed") }}
                </button>
              </template>

              <template v-else-if="maintenanceState.state === 'interrupted'">
                <button class="btn btn-primary w-100 mb-2"
                        :disabled="recoveryBusy" @click="resumeMaintenance">
                  <span v-if="recoveryBusy" class="spinner-border spinner-border-sm me-1"></span>
                  <i v-else class="bi bi-play-fill me-1"></i>{{ t("security.maintenance.resume") }}
                </button>
                <button class="btn btn-outline-secondary w-100"
                        :disabled="recoveryBusy" @click="discardMaintenance">
                  {{ t("security.maintenance.cancel") }}
                </button>
              </template>

              <template v-else>
                <button class="btn btn-outline-danger w-100"
                        :disabled="recoveryBusy" @click="cancelActiveMaintenance">
                  {{ t("security.maintenance.cancelBeforeRekey") }}
                </button>
              </template>
            </template>

            <!-- Sucesso da mestra: sessão antiga invalidada (reauth_required) -->
            <template v-else-if="result && result.reauth_required">
              <div class="alert alert-success">
                <i class="bi bi-check-circle me-1"></i>
                {{ result.message || t("security.success.masterChanged") }}
              </div>
              <p class="small text-secondary" v-if="result.rekeyed !== undefined">
                {{ t("security.success.rekeyed") }} <strong>{{ result.rekeyed ? t("security.success.rekeyedYes") : t("security.success.rekeyedNo") }}</strong>.
              </p>
              <p class="small text-secondary" v-if="adminChanged">
                {{ t("security.success.adminAlsoChanged") }}
              </p>
              <p class="small text-secondary">
                {{ t("security.success.profilesNotReencrypted") }}
              </p>
              <div class="alert alert-light border py-2 small" v-if="result.backup">
                {{ t("security.success.backup", { dir: result.backup.dir }) }}
              </div>
              <button class="btn btn-primary w-100" @click="backToLogin">
                {{ t("security.success.loginAgain") }}
              </button>
            </template>

            <!-- Sucesso admin-only: sem saga, sem re-login (D-c) -->
            <template v-else-if="adminDone">
              <div class="alert alert-success">
                <i class="bi bi-check-circle me-1"></i>
                {{ t("security.adminDone") }}
              </div>
            </template>

            <!-- Falha do run: estado depende da fase (não afirmar "senha antiga") -->
            <template v-else-if="result && !result.complete">
              <div class="alert alert-danger">
                {{ t("security.failure.notComplete", {
                    dir: result.backup?.dir || "data/backups/",
                }) }}
              </div>
              <pre class="small bg-dark text-light p-2 rounded">{{ JSON.stringify(result, null, 1) }}</pre>
              <button class="btn btn-outline-secondary w-100" @click="result = null; loadStatus()">
                {{ t("security.failure.retry") }}
              </button>
            </template>

            <!-- Pré-condição bloqueada: guia + remédios do próprio guard -->
            <template v-else-if="pre && !pre.ok">
              <div class="alert alert-warning">
                <strong>{{ t("security.blocked") }}</strong> {{ pre.hint }}
                <div class="form-text mt-1">{{ t("security.code") }} <code>{{ pre.reason }}</code></div>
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
                        role="status" :aria-label="t('security.remedy.decryptAll')"></span>
                  <i v-else class="bi bi-unlock me-1"></i>
                  {{ t("security.remedy.decryptAll") }}
                </button>
                <div class="form-text" v-if="rem && !rem.can_decrypt_all">
                  {{ t("security.remedy.noSealed") }}
                </div>
                <button class="btn btn-outline-primary"
                        :disabled="!!remedyBusy || !rem?.can_restore_legacy"
                        @click="restoreLegacy">
                  <span v-if="remedyBusy === 'restore'"
                        class="spinner-border spinner-border-sm me-1"
                        role="status" :aria-label="t('security.remedy.restoreLegacy')"></span>
                  <i v-else class="bi bi-arrow-counterclockwise me-1"></i>
                  {{ t("security.remedy.restoreLegacy") }}
                </button>
                <div class="form-text" v-if="rem && !rem.can_restore_legacy">
                  {{ t("security.remedy.restoreAvailable") }}
                </div>
              </div>

              <button class="btn btn-outline-secondary w-100"
                      :disabled="!!remedyBusy" @click="loadStatus()">
                <i class="bi bi-arrow-clockwise me-1"></i>{{ t("security.recheck") }}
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
                {{ t("security.running", {
                    stage,
                    mode: resumeMode
                        ? t("security.runningCurrent")
                        : t("security.runningNew"),
                }) }}
              </div>

              <!-- Passo: senhas atuais — admin primeiro (ordem do login) -->
              <template v-if="currentPhase === 'senhas'">
                <p class="text-secondary small">{{ t("security.intro") }}</p>

                <!-- Retomada: só a mestra/reconfirm -->
                <template v-if="resumeMode">
                  <div class="mb-2">
                    <label class="form-label">{{ t("security.currentMaster") }}</label>
                    <input type="password" class="form-control" v-model="curMaster"
                           autocomplete="off" :disabled="verifying || masterOk" required>
                  </div>
                  <button class="btn btn-primary w-100 mb-2"
                          :disabled="!curMaster || verifying || masterOk"
                          @click="verifyMaster">
                    {{ verifying
                        ? t("security.verifying")
                        : (masterOk ? t("security.masterVerified") : t("security.verifyMaster")) }}
                  </button>
                </template>

                <template v-else>
                  <!-- Administrador primeiro; depois tenta a mesma senha na mestra -->
                  <template v-if="!noAdmin">
                    <div class="mb-2">
                      <label class="form-label">{{ t("security.currentAdmin") }}</label>
                      <input type="password" class="form-control" v-model="curAdmin"
                             autocomplete="off" :disabled="verifying || adminOk" required>
                    </div>
                    <button class="btn btn-primary w-100 mb-2"
                            :disabled="!curAdmin || verifying || adminOk"
                            @click="verifyAdmin">
                      {{ verifying && !adminOk
                          ? t("security.verifying")
                          : (adminOk
                              ? t("security.adminVerified")
                              : t("security.verifyAdmin")) }}
                    </button>
                  </template>

                  <div v-if="noAdmin" class="alert alert-light border py-2 small mb-2">
                    {{ t("security.noAdmin") }}
                  </div>

                  <!-- Divergente: aviso laranja + mestra atual -->
                  <div v-if="divergent && !masterOk"
                       class="alert alert-warning py-2 small mb-2">
                    {{ t("security.divergent") }}
                  </div>

                  <div v-if="replicated && masterOk"
                       class="alert alert-success py-2 small mb-2">
                    {{ t("security.replicated") }}
                  </div>

                  <template v-if="!masterOk && (noAdmin || adminOk)">
                    <div class="mb-2">
                      <label class="form-label">{{ t("security.currentMaster") }}</label>
                      <input type="password" class="form-control" v-model="curMaster"
                             autocomplete="off" :disabled="verifying" required>
                    </div>
                    <button class="btn btn-primary w-100 mb-2"
                            :disabled="!curMaster || verifying" @click="verifyMaster">
                      {{ verifying ? t("security.verifying") : t("security.verifyMaster") }}
                    </button>
                  </template>

                  <div v-if="divergent && adminOk && masterOk"
                       class="alert alert-info py-2 small mb-2">
                    {{ t("security.bothProven") }}
                  </div>

                  <!-- Continuar/Só admin só com as duas provas completas -->
                  <template v-if="masterOk && (adminOk || noAdmin)">
                    <button class="btn btn-primary w-100 mt-2" @click="continueFlow">
                      {{ t("security.continue") }}
                    </button>
                    <button v-if="!noAdmin" class="btn btn-outline-secondary w-100 mt-2"
                            @click="startAdminOnly">
                      {{ t("security.adminOnly") }}
                    </button>
                  </template>
                </template>
              </template>

              <!-- Passo: backup forçado de personas+scripts -->
              <template v-else-if="currentPhase === 'backup'">
                <p class="text-secondary small">{{ t("security.backup.intro") }}</p>

                <div v-if="unlinkedSites.length" class="alert alert-warning py-2 small">
                  <strong>{{ t("security.backup.unlinkedTitle") }}</strong>
                  <ul class="mb-1 mt-1">
                    <li v-for="s in unlinkedSites" :key="s.app_id">
                      {{ s.name || s.app_id }} <span class="text-secondary">({{ s.url }})</span>
                    </li>
                  </ul>
                  {{ t("security.backup.unlinkedBody") }}
                  <div class="form-check mt-2">
                    <input class="form-check-input" type="checkbox" id="ack-unlinked"
                           v-model="acknowledgeUnlinked">
                    <label class="form-check-label" for="ack-unlinked">
                      {{ t("security.backup.ack") }}
                    </label>
                  </div>
                  <button class="btn btn-sm btn-outline-secondary mt-2"
                          :disabled="busy" @click="loadStatus">
                    <i class="bi bi-arrow-clockwise me-1"></i>{{ t("security.backup.refresh") }}
                  </button>
                </div>

                <button class="btn btn-primary w-100"
                        :disabled="busy || (unlinkedSites.length > 0 && !acknowledgeUnlinked)"
                        @click="createBackup">
                  <i class="bi bi-download me-1"></i>
                  {{ busy ? t("security.backup.creating") : t("security.backup.create") }}
                </button>
                <div v-if="backup" class="alert alert-light border py-2 small mt-3">
                  <code>{{ backup.dir }}</code>
                  ({{ t("security.backup.summary", {
                      personas: backup.personas,
                      sites: backup.sites,
                      profiles: backup.profiles,
                      scripts: backup.scripts,
                  }) }})
                </div>
              </template>

              <!-- Passo: verificação do backup -->
              <template v-else-if="currentPhase === 'verificar'">
                <p class="text-secondary small">
                  {{ t("security.verify.intro", { dir: backup?.dir || "—" }) }}
                </p>
                <button class="btn btn-primary w-100" :disabled="busy"
                        @click="verifyBackup">
                  <i class="bi bi-check2-square me-1"></i>
                  {{ busy ? t("security.verifying") : t("security.verify.verify") }}
                </button>
                <button v-if="errorMsg" class="btn btn-outline-secondary w-100 mt-2"
                        :disabled="busy" @click="backToBackup">
                  <i class="bi bi-arrow-left me-1"></i>{{ t("security.verify.newBackup") }}
                </button>
                <div v-if="unlinkedSites.length" class="alert alert-warning py-2 small mt-2">
                  {{ t("security.verify.stillUnlinked", {
                      sites: unlinkedSites.map(s => s.name || s.app_id).join(", "),
                  }) }}
                </div>
                <div v-if="verified" class="alert alert-success py-2 small mt-3">
                  {{ t("security.verify.ok") }}
                  <div v-if="verified.backup_counts" class="mt-1">
                    {{ t("security.verify.counts", {
                        personas: verified.backup_counts.personas,
                        sites: verified.backup_counts.sites,
                        scripts: verified.backup_counts.scripts,
                    }) }}
                  </div>
                </div>
              </template>

              <!-- Passo: nova(s) senha(s) — MESMO formulário do setup (§4.1) -->
              <template v-else-if="currentPhase === 'nova'">
                <p class="text-secondary small" v-if="resumeMode">
                  {{ t("security.new.resumeIntro") }}
                </p>
                <p class="text-secondary small" v-else>
                  {{ t("security.new.intro") }}
                </p>

                <!-- Fases ao vivo (eventos SSE "stage"): troca nunca muda na UI -->
                <div v-if="busy" class="alert alert-primary py-2">
                  <span class="spinner-border spinner-border-sm me-2"></span>
                  <strong>{{ t("security.new.switching") }}</strong>
                  — {{ phase || t("security.new.preparing") }}
                </div>

                <form @submit.prevent="onNewSubmit">
                  <!-- Retomada: a ATUAL prova a sessão (sem medidor/confirm) -->
                  <div class="mb-2" v-if="resumeMode">
                    <label class="form-label">{{ t("security.new.currentPassword") }}</label>
                    <input type="password" class="form-control" v-model="curMaster"
                           autocomplete="off" :disabled="busy" required>
                  </div>

                  <template v-else>
                    <!-- Par admin+mestra: página 1 admin → página 2 mestra -->
                    <template v-if="twoNewPages">
                      <template v-if="onMasterNewPage">
                        <PasswordPairFields v-model="newM" v-model:second="newM2"
                                            :label="t('security.new.masterPassword')"
                                            :confirm-label="t('security.new.confirmMaster')"
                                            class="mb-3" :disabled="busy" />
                        <div v-if="sameAsCurrent" class="alert alert-warning py-2 small">
                          {{ t("security.new.sameAsCurrent") }}
                        </div>
                        <button v-if="!confirmed" type="button"
                                class="btn btn-outline-secondary w-100 mb-2"
                                :disabled="busy" @click="backToAdminNew">
                          <i class="bi bi-arrow-left me-1"></i>{{ t("common.back") }}
                        </button>
                      </template>

                      <template v-else>
                        <div class="form-check mb-3">
                          <input class="form-check-input" type="checkbox"
                                 id="wiz-same-pwd" v-model="samePassword" :disabled="busy">
                          <label class="form-check-label small" for="wiz-same-pwd">
                            {{ t("security.new.samePassword") }}
                          </label>
                        </div>

                        <PasswordPairFields v-if="unify"
                                            v-model="newM" v-model:second="newM2"
                                            :label="t('security.new.singlePassword')"
                                            class="mb-3" :disabled="busy" />
                        <template v-else>
                          <PasswordPairFields v-model="newA"
                                              v-model:second="newA2"
                                              :label="t('security.new.adminPassword')"
                                              :confirm-label="t('security.new.confirmAdmin')"
                                              class="mb-2" :disabled="busy" />
                          <div class="alert alert-light border py-2 small">
                            {{ t("security.new.independentHint") }}
                          </div>
                        </template>

                        <div v-if="unify" class="alert alert-info py-2 small">
                          {{ t("security.new.unifyHint") }}
                        </div>
                        <div v-if="unify && sameAsCurrent" class="alert alert-warning py-2 small">
                          {{ t("security.new.sameAsCurrent") }}
                        </div>

                        <button v-if="!unify" type="button"
                                class="btn btn-primary w-100"
                                :disabled="!formOk || busy" @click="goMasterNew">
                          {{ t("security.continue") }}
                        </button>
                      </template>
                    </template>

                    <!-- Admin-only ou só mestra (sem página intermediária) -->
                    <template v-else>
                      <PasswordPairFields v-if="adminIncluded"
                                          v-model="newA" v-model:second="newA2"
                                          :label="t('security.new.adminPassword')"
                                          :confirm-label="t('security.new.confirmAdmin')"
                                          class="mb-2" :disabled="busy" />
                      <template v-else-if="masterIncluded">
                        <PasswordPairFields v-model="newM" v-model:second="newM2"
                                            :label="t('security.new.masterPassword')"
                                            :confirm-label="t('security.new.confirmMaster')"
                                            class="mb-3" :disabled="busy" />
                        <div v-if="sameAsCurrent" class="alert alert-warning py-2 small">
                          {{ t("security.new.sameAsCurrent") }}
                        </div>
                      </template>
                    </template>
                  </template>

                  <!-- Confirmação explícita (D-d): nada roda sem este passo -->
                  <div class="alert alert-warning py-2 small" v-if="confirmed && !busy">
                    {{ t("security.new.confirmNow") }}
                    <span v-if="masterIncluded">{{ t("security.new.confirmMasterEffect") }}</span>
                    <span v-else>{{ t("security.new.confirmAdminEffect") }}</span>
                  </div>

                  <div class="d-flex gap-2">
                    <button v-if="!confirmed
                                  && !(twoNewPages && !unify && newPage === 'admin')"
                            type="submit" class="btn btn-primary flex-fill"
                            :disabled="!formOk || busy">
                      {{ t("security.new.review") }}
                    </button>
                    <template v-if="confirmed">
                      <button type="button" class="btn btn-danger flex-fill"
                              :disabled="busy || !formOk" @click="submit">
                        {{ busy ? (phase || t("security.new.executing")) : t("security.new.confirmSwap") }}
                      </button>
                      <button type="button" class="btn btn-outline-secondary"
                              :disabled="busy" @click="confirmed = false">
                        {{ t("common.back") }}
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
                <i class="bi bi-clock-history me-2"></i>{{ t("security.renewal.title") }}
              </span>
            </div>
            <div class="pwm-modal-body" style="padding: 1.25rem 1rem">
              <p class="mb-2">{{ t("security.renewal.body") }}</p>
              <p class="mb-0 text-secondary small">
                {{ t("security.renewal.remaining", { min: renewalRemainingMin }) }}
              </p>
            </div>
            <div class="pwm-modal-footer">
              <button type="button" class="btn btn-outline-secondary"
                      @click="cancelRenewal">{{ t("common.cancel") }}</button>
              <button type="button" class="btn btn-primary" autofocus
                      @click="renewForMaintenance">{{ t("security.renewal.renew") }}</button>
            </div>
          </div>
        </div>
      </div>
    `,
};
