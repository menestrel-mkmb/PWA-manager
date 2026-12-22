// Aba Add-ons (docs/addons-ui-v2.md): detalhe do add-on em DOIS GRUPOS —
// "Instalado" (captura por linha → injetar config) e "Não instalado"
// (instalação D14: modo padrão = diálogo 1-a-1 no Gecko; modo silencioso =
// policy temporária com consentimento). A linha só migra de grupo com prova
// em disco (uuid no prefs) — nunca por mutação de memória. Rollback de seed
// legado segue (uninstall); pendentes de install têm Cancelar.
// Estados: never | installed | awaiting | cancelled | exported | verified |
// failed | rolled-back. Verify saiu da UI (D9 — o import já se auto-verifica).
import { computed, onMounted, ref, watch } from "vue";
import { useDashboardStore } from "../stores/dashboard.js";
import { useDialogStore } from "../stores/dialog.js";
import { useDetailContext } from "../lib/detailContext.js";
import { t } from "../lib/i18n.js";
import CatalogView from "./CatalogView.js";

const STATUS_LABEL = {
    never: "addons.status.never",
    installed: "addons.status.installed",
    awaiting: "addons.status.awaiting",
    cancelled: "addons.status.cancelled",
    exported: "addons.status.exported",
    "exported (partial)": "addons.status.exportedPartial",
    verified: "addons.status.verified",
    failed: "addons.status.failed",
    "rolled-back": "addons.status.rolledBack",
};

const STATUS_BADGE = {
    verified: "bg-success",
    installed: "bg-primary",
    awaiting: "bg-info text-dark",
    cancelled: "bg-secondary",
    exported: "bg-info text-dark",
    "exported (partial)": "bg-info text-dark",
    failed: "bg-danger",
    "rolled-back": "bg-secondary",
    never: "bg-secondary",
};

export default {
    name: "AddonsView",
    components: { CatalogView },
    setup() {
        const store = useDashboardStore();
        const dialog = useDialogStore();
        const importInput = ref(null);
        const importedEnvelope = ref(null); // JSON carregado por arquivo

        // Etapa 8 (docs/scripts-tab-enhanced-v2.md): seleção vive na store
        // (espelho de selectedScriptId); sem seleção ⇒ null ⇒ catálogo de cards.
        const item = computed(
            () => store.addonsList.find(a => a.addon_id === store.selectedAddonId)
                || null
        );

        // Snapshot CONGELADO dos perfis na entrada do detalhe (docs/addons-ui-v2.md
        // D1/D13): grupos nunca migram no meio da sessão — badges são
        // atualizados localmente a partir das respostas das ações.
        const rows = ref([]);
        const selInstalled = ref([]); // seleção por grupo (D7)
        const selNew = ref([]);
        const stage0Backup = ref({}); // pid → ts do backup da 1ª ação da sessão (D8)
        const seededInSession = ref({}); // pid → true quando o seed foi nesta sessão
        // Entrada GERENCIADA da policy viva (install-status → policy_active);
        // habilita o botão "Remover policy AMO".
        const policyActive = ref(false);

        const running = computed(() => store.activity.running);

        // grupos fixos por sessão
        const groupInstalled = computed(() => rows.value.filter(p => p.installed));
        const groupNew = computed(() => rows.value.filter(p => !p.installed));
        // acionáveis por grupo: fechado, no disco e (grupo 1) com store;
        // pendentes de install (awaiting) não são re-acionáveis
        const instActionable = computed(() =>
            groupInstalled.value.filter(
                p => !p.in_use && !p.archived && p.has_store !== false,
            )
        );
        const newActionable = computed(() =>
            groupNew.value.filter(
                p => !p.archived && p.state !== "awaiting",
            )
        );
        const allInstalled = computed({
            get: () =>
                instActionable.value.length > 0 &&
                instActionable.value.every(p =>
                    selInstalled.value.includes(p.profile_id)),
            set: v => {
                selInstalled.value = v
                    ? instActionable.value.map(p => p.profile_id)
                    : [];
            },
        });
        const allNew = computed({
            get: () =>
                newActionable.value.length > 0 &&
                newActionable.value.every(p => selNew.value.includes(p.profile_id)),
            set: v => {
                selNew.value = v ? newActionable.value.map(p => p.profile_id) : [];
            },
        });

        // slot de config da sessão (D3/D12): arquivo carregado > última captura;
        // a captura morre com o add-on (selectAddon zera addonCapture na store)
        const configSource = computed(() => {
            if (importedEnvelope.value) return importedEnvelope.value;
            const cap = store.addonCapture;
            if (cap && item.value && cap.addon_id === item.value.addon_id) return cap;
            return null;
        });
        const hasConfig = computed(() => !!configSource.value);

        // Add-on sem storage (XPI provado sem uso de storage): nada a
        // capturar/exportar/injetar — o detalhe vira só controlo de instalação
        // (pedido do usuário 2026-10-13).
        const isStorageless = computed(() => !!item.value?.storageless);
        function _keysCount(src) {
            if (!src) return 0;
            return Object.keys(src.keys || {}).length
                + Object.keys(src.sync_keys || {}).length;
        }
        function _formatValue(value) {
            try {
                return JSON.stringify(value, null, 2);
            } catch {
                return String(value);
            }
        }
        function _areaEntries(keys) {
            return Object.keys(keys || {}).sort().map(key => ({
                key,
                pretty: _formatValue(keys[key]),
            }));
        }
        const configSummary = computed(() =>
            configSource.value
                ? t("addons.keysCount", { count: _keysCount(configSource.value) })
                : null
        );
        const configAreas = computed(() => {
            const src = configSource.value;
            if (!src) return [];
            return [
                {
                    id: "local",
                    title: t("addons.areaLocal"),
                    entries: _areaEntries(src.keys),
                },
                {
                    id: "sync",
                    title: t("addons.areaSync"),
                    entries: _areaEntries(src.sync_keys),
                },
            ];
        });
        const configSkipped = computed(() => configSource.value?.skipped || []);
        const configIsPartial = computed(
            () => configSkipped.value.length > 0
        );
        const sourceLabel = computed(() => {
            const src = configSource.value;
            if (!src) return "";
            const row = rows.value.find(p => p.profile_id === src.source_profile);
            return row?.site_name || src.source_profile || t("addons.unknownSource");
        });

        function selectAddon(id) {
            store.selectAddon(id);
        }

        function closeDetail() {
            store.closeAddonDetail();
        }

        // entrada do detalhe = baseline fresca do disco (D13/F2): reload +
        // snapshot + resolução de pendências persisted (D14: prova em disco)
        watch(
            () => store.selectedAddonId,
            async id => {
                selInstalled.value = [];
                selNew.value = [];
                stage0Backup.value = {};
                seededInSession.value = {};
                importedEnvelope.value = null;
                rows.value = [];
                if (!id) return;
                await store.loadAddons();
                if (store.selectedAddonId !== id) return; // troca durante o fetch
                const it = store.addonsList.find(a => a.addon_id === id);
                rows.value = it ? it.profiles.map(p => ({ ...p })) : [];
                // sempre: resolve pendências na entrada E sincroniza
                // policy_active (botão "Remover policy AMO", D14)
                await reopenDetailStatus();
            },
            { immediate: true },
        );

        onMounted(() => {
            // catálogo frio (a entrada no detalhe recarrega pelo watch)
            if (!store.addonsList.length && !store.selectedAddonId) {
                store.loadAddons();
            }
        });

        // ------------------------------------------------- stage 0 (D8)

        function markStage0(pid, ts) {
            // 1ª ação da sessão = backup do estado da entrada; nunca sobrescreve
            if (ts && !stage0Backup.value[pid]) stage0Backup.value[pid] = ts;
        }

        function updateRow(pid, patch) {
            const row = rows.value.find(p => p.profile_id === pid);
            if (row) Object.assign(row, patch);
        }

        function absorbApply(r, { install = false } = {}) {
            if (!r) return;
            for (const a of r.applied || []) {
                const row = rows.value.find(p => p.profile_id === a.profile_id);
                if (install || (row && !row.installed)) {
                    // seed nesta sessão ⇒ undo = uninstall; a row NÃO migra
                    // de grupo (D1: grupos congelados) — só o badge muda
                    seededInSession.value[a.profile_id] = true;
                    updateRow(a.profile_id, { state: a.state, reason: null });
                } else {
                    markStage0(a.profile_id, a.backup_ts);
                    updateRow(a.profile_id, { state: a.state, reason: null });
                }
            }
            for (const f of r.failed || []) {
                if (f.seeded) {
                    seededInSession.value[f.profile_id] = true;
                    updateRow(f.profile_id, { state: "failed" });
                } else if (f.backup_ts) {
                    // falha com backup criado (auto-restaurado) ⇒ rollback
                    // disponível p/ limpar o badge de falha
                    markStage0(f.profile_id, f.backup_ts);
                    updateRow(f.profile_id, { state: "failed" });
                }
            }
        }

        // ------------------------------------------------------- ações
        async function captureRow(p) {
            if (isStorageless.value) return;
            const r = await store.captureAddon(item.value.addon_id, p.profile_id);
            if (r) importedEnvelope.value = null;
        }

        async function injectRow(p) {
            if (!configSource.value) return;
            const ok = await dialog.confirm(
                t("addons.confirm.injectOne", { profile: profileLabel(p) }),
            );
            if (!ok) return;
            const r = await store.applyAddons(item.value.addon_id, [p.profile_id], {
                envelope: configSource.value,
            });
            absorbApply(r);
        }

        // ---------------------------------------------- instalação (D14)
        // Modo padrão = diálogo 1-a-1 no Gecko (fila); silencioso = policy
        // temporária com consentimento explícito (texto do usuário, §0.3).
        // Migração de grupo só com prova em disco (uuid no prefs).
        const SILENT_WARNING = () => t("addons.silentWarning");

        async function consentSilent() {
            // Estado vem do backend; relê antes de decidir para não usar
            // memória velha entre abas/sessões.
            await store.syncAddonInstallMode();
            if (store.silentConsent) return true;
            const ok = await dialog.confirm(SILENT_WARNING(), {
                danger: true,
                label: t("addons.consent.understand"),
                cancelLabel: t("addons.consent.cancel"),
            });
            if (!ok) return false;
            try {
                await store.setSilentConsent(true);
            } catch (e) {
                store.pushToast(t("addons.toast.modeFailed", { error: e.message }), "danger");
                return false;
            }
            return true;
        }

        async function toggleMode(mode) {
            await store.syncAddonInstallMode();
            if (mode === store.addonInstallMode) return;
            if (mode === "dialog") {
                try {
                    await store.setAddonInstallMode("dialog");
                } catch (e) {
                    store.pushToast(t("addons.toast.modeFailed", { error: e.message }), "danger");
                }
                return;
            }
            if (await consentSilent()) {
                try {
                    await store.setAddonInstallMode("silent");
                } catch (e) {
                    store.pushToast(t("addons.toast.modeFailed", { error: e.message }), "danger");
                }
            }
        }

        function syncRows() {
            // recarrega as rows do overview (prova em disco já validada);
            // síncrono com item.value — chamado após ações concluídas
            rows.value = item.value ?
                item.value.profiles.map(p => ({ ...p })) : [];
        }

        async function installDialogRow(p) {
            const ok = await dialog.confirm(
                t("addons.confirm.installDialogOne", {
                    profile: profileLabel(p),
                }),
                { label: t("addons.dialog.openPwaConfirm") },
            );
            if (!ok) return;
            await store.runDialogInstall(item.value.addon_id, [p.profile_id]);
            syncRows();
        }

        async function installDialogSelected() {
            if (!selNew.value.length) return;
            const ok = await dialog.confirm(
                t("addons.confirm.installDialogSelected", {
                    count: selNew.value.length,
                }),
                { label: t("addons.dialog.startQueue") },
            );
            if (!ok) return;
            const alvo = [...selNew.value];
            await store.runDialogInstall(item.value.addon_id, alvo);
            selNew.value = [];
            syncRows();
        }

        async function cancelRowPending(p) {
            const ok = await dialog.confirm(
                t("addons.confirm.cancelPending", { profile: profileLabel(p) }),
            );
            if (!ok) return;
            await store.cancelPendingInstall(item.value.addon_id, p.profile_id);
            await reopenDetailStatus(); // policy_active pode ter caído no último
        }

        async function installSilentRow(p) {
            if (!(await consentSilent())) return;
            const ok = await dialog.confirm(
                t("addons.confirm.policyOne", {
                    addon: item.value.addon_id,
                    profile: profileLabel(p),
                }),
                { label: t("addons.dialog.registerPolicy") },
            );
            if (!ok) return;
            const r = await store.installAddonsSilent(
                item.value.addon_id,
                [p.profile_id],
            );
            if (r) {
                updateRow(p.profile_id, { state: "awaiting", reason: null });
                policyActive.value = true;
            }
        }

        async function installSilentSelected() {
            if (!selNew.value.length) return;
            if (!(await consentSilent())) return;
            const ok = await dialog.confirm(
                t("addons.confirm.policySelected", {
                    count: selNew.value.length,
                }),
                { label: t("addons.dialog.registerPolicy") },
            );
            if (!ok) return;
            const r = await store.installAddonsSilent(
                item.value.addon_id,
                [...selNew.value],
            );
            if (r) {
                for (const pid of r.targets) {
                    updateRow(pid, { state: "awaiting", reason: null });
                }
                selNew.value = [];
                policyActive.value = true;
            }
        }

        async function removePolicyEntry() {
            const ok = await dialog.confirm(
                t("addons.confirm.removePolicy", {
                    addon: item.value.addon_id,
                }),
                { label: t("addons.dialog.removePolicy"), danger: true },
            );
            if (!ok) return;
            const r = await store.removeAddonPolicy(item.value.addon_id);
            if (r) {
                policyActive.value = false;
                syncRows();
            }
        }

        async function reopenDetailStatus() {
            // pendências persistidas: resolve na entrada (ex.: instalou em
            // outra sessão) — prova em disco; atualiza grupos + policy_active
            const r = await store.refreshInstallStatus(item.value.addon_id);
            policyActive.value = !!(r && r.policy_active);
            syncRows();
        }

        async function injectSelectedInstalled() {
            if (!selInstalled.value.length || !configSource.value) return;
            const ok = await dialog.confirm(
                t("addons.confirm.injectSelected", {
                    count: selInstalled.value.length,
                }),
            );
            if (!ok) return;
            const r = await store.applyAddons(
                item.value.addon_id,
                [...selInstalled.value],
                { envelope: configSource.value },
            );
            absorbApply(r);
            if (r && r.applied.length) selInstalled.value = [];
        }

        async function rollbackRow(p) {
            const ts = stage0Backup.value[p.profile_id];
            if (ts) {
                const ok = await dialog.confirm(
                    t("addons.confirm.rollback", {
                        ts, profile: profileLabel(p),
                    }),
                );
                if (!ok) return;
                const r = await store.rollbackAddon(item.value.addon_id, p.profile_id, ts);
                if (r) {
                    delete stage0Backup.value[p.profile_id];
                    updateRow(p.profile_id, { state: r.state, reason: null });
                }
                return;
            }
            if (seededInSession.value[p.profile_id]) {
                const ok = await dialog.confirm(
                    t("addons.confirm.undoInstall", {
                        profile: profileLabel(p),
                    }),
                );
                if (!ok) return;
                const r = await store.uninstallAddons(item.value.addon_id, [p.profile_id]);
                if (r && r.restored.length) {
                    delete seededInSession.value[p.profile_id];
                    // row permanece no grupo de entrada (D1) — só o badge volta
                    // ao estado pré-seed (stage 0)
                    updateRow(p.profile_id, {
                        state: r.restored[0].state || "never",
                        reason: null,
                    });
                }
            }
        }

        function pickImport() {
            if (isStorageless.value) return;
            importInput.value?.click();
        }

        function onImportFile(ev) {
            const file = ev.target.files && ev.target.files[0];
            ev.target.value = "";
            if (!file) return;
            const reader = new FileReader();
            reader.onload = async () => {
                let data;
                try {
                    data = JSON.parse(String(reader.result));
                } catch {
                    await dialog.alert(t("addons.invalidJson"));
                    return;
                }
                if (!data || data.format !== "pwm-addon-storage" || !data.keys) {
                    await dialog.alert(t("addons.invalidEnvelope"));
                    return;
                }
                importedEnvelope.value = data;
                const n = _keysCount(data);
                store.addLog(t("addons.envelopeLoadedLog", {
                    keys: n,
                    skipped: (data.skipped || []).length,
                    source: data.source_profile || t("addons.unknownSource"),
                }));
            };
            reader.onerror = () => dialog.alert(t("addons.readFailed"));
            reader.readAsText(file);
        }

        function profileLabel(p) {
            return p.site_name || p.profile_id;
        }

        // linha de resumo do card no catálogo (Etapa 8); chip = instalados
        // dentre os descriptografados (feedback do usuário, 2026-10-08)
        function installedCount(a) {
            return (a.profiles || []).filter(p => p.installed).length;
        }

        function cardSummary(a) {
            const list = a.profiles || [];
            const inUse = list.filter(p => p.installed && p.in_use).length;
            let s = t("addons.cardSummary", {
                installed: installedCount(a), total: list.length,
            });
            if (inUse) s += t("addons.cardInUse", { count: inUse });
            return s;
        }

        function badgeFor(p) {
            return STATUS_BADGE[p.state] || "bg-secondary";
        }

        function labelFor(p) {
            if (p.in_use) return t("addons.inUse");
            if (p.archived) return t("addons.encrypted");
            return STATUS_LABEL[p.state] ? t(STATUS_LABEL[p.state]) : p.state;
        }

        // Hover explica POR QUE a linha está acionável ou não (pedido do
        // usuário 2026-10-13); vazio = tooltip nativa desnecessária.
        function rowHint(p) {
            if (p.in_use) {
                return p.installed
                    ? t("addons.hint.inUseRow")
                    : t("addons.hint.inUseInstall");
            }
            if (p.archived) return t("addons.hint.encryptedRow");
            if (!p.has_store && p.installed) {
                return item.value?.storageless === true
                    ? t("addons.hint.storagelessRow")
                    : t("addons.hint.storeMissingRow");
            }
            return "";
        }

        // Hover do próprio botão "Capturar config" (sobrepõe o da linha ao
        // passar direto sobre o botão).
        function catchHint(p) {
            if (p.in_use) return t("addons.hint.inUseCapture");
            if (p.archived) return t("addons.hint.encryptedCapture");
            if (!p.has_store) {
                return item.value?.storageless === true
                    ? t("addons.hint.storagelessCapture")
                    : t("addons.hint.storeMissingCapture");
            }
            return t("addons.hint.capture");
        }

        const detail = computed(() => {
            if (!item.value) return null;
            const actions = [];
            if (!isStorageless.value) {
                actions.push({
                    id: "download",
                    label: t("addons.downloadJson"),
                    icon: "bi-download",
                    disabled: running.value || !configSource.value,
                    onClick: () => store.downloadAddonEnvelope(configSource.value),
                });
                actions.push({
                    id: "load",
                    label: t("addons.loadJson"),
                    icon: "bi-upload",
                    disabled: running.value,
                    onClick: pickImport,
                });
            }
            return {
                title: item.value.addon_name,
                description: "",
                onBack: closeDetail,
                actions,
                edit: { active: false },
            };
        });
        useDetailContext(() => detail.value);

        return {
            store, dialog, importInput, importedEnvelope,
            item, rows, running,
            groupInstalled, groupNew, instActionable, newActionable,
            allInstalled, allNew, selInstalled, selNew,
            configSource, hasConfig, configSummary, configIsPartial,
            configAreas, configSkipped, sourceLabel,
            isStorageless,
            stage0Backup, seededInSession,
            selectAddon, closeDetail, cardSummary, installedCount,
            captureRow, injectRow,
            injectSelectedInstalled,
            toggleMode, reopenDetailStatus,
            installDialogRow, installDialogSelected,
            installSilentRow, installSilentSelected,
            cancelRowPending,
            policyActive, removePolicyEntry,
            rollbackRow, pickImport, onImportFile,
            profileLabel, badgeFor, labelFor, rowHint, catchHint,
            STATUS_LABEL, STATUS_BADGE, t,
        };
    },
    template: `
    <div class="d-flex flex-column h-100">
      <input type="file" accept=".json,application/json" ref="importInput"
             style="display:none;"
             @change="onImportFile" />

      <!-- ================================ Catálogo (normalize-ui, D5) -->
      <template v-if="!item">
        <CatalogView :title="t('nav.addons')" icon="bi-puzzle"
                     :count="store.addonsList.length"
                     :empty="!store.addonsList.length"
                     empty-icon="bi-puzzle"
                     :empty-text="t('addons.empty')">
          <template #tools>
            <!-- Modo global de instalação vive no catálogo, como os toggles
                 globais de Personas (evita duplicata no detalhe). -->
            <div class="btn-group btn-group-sm" role="group"
                 :aria-label="t('addons.mode.aria')">
              <button type="button"
                      class="btn"
                      :class="store.addonInstallMode === 'dialog'
                          ? 'btn-success' : 'btn-outline-success'"
                      :title="t('addons.mode.dialogTitle')"
                      @click="toggleMode('dialog')">
                <i class="bi bi-window-dock me-1"></i>{{ t("addons.mode.dialog") }}
              </button>
              <button type="button"
                      class="btn"
                      :class="store.addonInstallMode === 'silent'
                          ? 'btn-warning' : 'btn-outline-warning'"
                      :title="t('addons.mode.silentTitle')"
                      @click="toggleMode('silent')">
                <i class="bi bi-shield-lock me-1"></i>{{ t("addons.mode.silent") }}
              </button>
            </div>
          </template>
          <div class="row row-cols-1 row-cols-md-2 row-cols-xl-3 g-3">
            <div class="col" v-for="a in store.sortedAddons" :key="a.addon_id">
              <button type="button"
                      class="card addon-card h-100 text-start w-100"
                      :title="a.addon_name"
                      @click="selectAddon(a.addon_id)">
                <div class="card-body">
                  <div class="d-flex justify-content-between align-items-start gap-2">
                    <h6 class="card-title mb-1 text-truncate">{{ a.addon_name }}</h6>
                    <span class="badge bg-secondary flex-shrink-0">
                      {{ installedCount(a) }}
                    </span>
                  </div>
                  <p class="card-text small text-secondary addon-desc mb-0">
                    {{ cardSummary(a) }}
                  </p>
                </div>
              </button>
            </div>
          </div>
        </CatalogView>
      </template>

      <!-- ========================================================== Detalhe -->
      <template v-else>
        <div class="detail-header px-3 pt-2 border-bottom flex-shrink-0">
          <div class="detail-header-row mb-1">
            <div class="detail-header-left">
              <button class="btn btn-sm btn-outline-secondary flex-shrink-0"
                      :disabled="running" @click="closeDetail">
                <i class="bi bi-arrow-left me-1"></i>{{ t("common.back") }}
              </button>
              <div class="detail-header-main">
                <h6 class="detail-title">{{ item.addon_name }}</h6>
              </div>
            </div>
            <div class="detail-header-actions">
              <button v-if="!isStorageless" class="btn btn-sm btn-outline-success"
                      :disabled="running || !configSource"
                      :title="configSource
                          ? t('addons.downloadJsonTitle')
                          : t('addons.downloadJsonEmpty')"
                      @click="store.downloadAddonEnvelope(configSource)">
                <i class="bi bi-download me-1"></i>{{ t("addons.downloadJson") }}
              </button>
              <button v-if="!isStorageless" class="btn btn-sm btn-outline-secondary"
                      :disabled="running" @click="pickImport">
                <i class="bi bi-upload me-1"></i>{{ t("addons.loadJson") }}
              </button>
            </div>
          </div>
        </div>

        <div class="flex-grow-1 overflow-auto p-3" style="min-height:0;">
          <div class="detail-compact-heading">
            <h1 class="h5 mb-2">{{ item.addon_name }}</h1>
          </div>
          <div v-if="configSource" class="small text-secondary mb-2">
            <span v-if="importedEnvelope">
              <i class="bi bi-file-earmark-check me-1"></i>
              {{ t("addons.envelopeLoaded", { source: sourceLabel }) }}
            </span>
            <span v-else>
              <i class="bi bi-camera-fill me-1"></i>
              {{ t("addons.configCaptured", {
                  source: sourceLabel, summary: configSummary,
              }) }}
              <span v-if="configIsPartial" class="text-warning">
                {{ t("addons.cacheIgnored") }}
              </span>
            </span>
          </div>
          <details v-if="configSource" class="addon-config-panel small mb-3">
            <summary>
              <i class="bi bi-file-earmark-code me-1"></i>
              {{ t("addons.configContents", {
                  local: Object.keys(configSource.keys || {}).length,
                  sync: Object.keys(configSource.sync_keys || {}).length,
              }) }}
            </summary>
            <div v-for="area in configAreas" :key="area.id"
                 class="addon-config-area mt-2">
              <div class="fw-semibold small">{{ area.title }} ({{ area.entries.length }})</div>
              <div v-if="!area.entries.length" class="text-secondary">
                {{ t("addons.configEmptyArea") }}
              </div>
              <details v-for="entry in area.entries" :key="area.id + entry.key"
                       class="addon-config-key">
                <summary><code>{{ entry.key }}</code></summary>
                <pre class="addon-config-value">{{ entry.pretty }}</pre>
              </details>
            </div>
            <div v-if="configSkipped.length" class="mt-2">
              <div class="fw-semibold small">
                {{ t("addons.configSkipped", { count: configSkipped.length }) }}
              </div>
              <ul class="mb-0 ps-3">
                <li v-for="sk in configSkipped" :key="sk.key + sk.reason">
                  <code>{{ sk.key }}</code> — {{ sk.reason }}
                </li>
              </ul>
            </div>
          </details>
          <div v-if="rows.filter(p => p.in_use).length"
               class="alert alert-warning py-2 small mb-2">
            <i class="bi bi-exclamation-triangle-fill me-1"></i>
            {{ t("addons.inUseWarning", { count: rows.filter(p => p.in_use).length }) }}
          </div>

          <!-- ============================================ Grupo 1: instalado -->
          <div v-if="groupInstalled.length" class="mb-4">
            <div class="d-flex align-items-center justify-content-between gap-2 flex-wrap mb-2">
              <h6 class="mb-0 small text-secondary text-uppercase">
                <i class="bi bi-check2-square me-1"></i>
                {{ t("addons.groupInstalled", { count: groupInstalled.length }) }}
              </h6>
              <div class="d-flex gap-2 align-items-center flex-wrap">
                <label v-if="!isStorageless" class="small mb-0 text-secondary">
                  <input type="checkbox" v-model="allInstalled"
                         :disabled="running || !instActionable.length" />
                  {{ t("addons.selectAll", { count: instActionable.length }) }}
                </label>
                <button v-if="hasConfig" class="btn btn-sm btn-primary"
                        :disabled="running || !selInstalled.length"
                        @click="injectSelectedInstalled">
                  {{ t("addons.injectSelected", { count: selInstalled.length }) }}
                </button>
                <!-- Remoção da entrada (D14): ação global — visível também
                     no grupo instalado (pedido do usuário 2026-10-09). -->
                <button v-if="policyActive"
                        class="btn btn-sm btn-outline-danger"
                        :disabled="running"
                        :title="t('addons.removePolicyTitle')"
                        @click="removePolicyEntry">
                  <i class="bi bi-shield-x me-1"></i>{{ t("addons.dialog.removePolicy") }}
                </button>
              </div>
            </div>

            <div v-for="p in groupInstalled" :key="p.profile_id" class="app-row"
                 :title="rowHint(p)">
              <label v-if="!isStorageless" class="row-check-hit"
                     :aria-label="profileLabel(p)">
                <input type="checkbox" :value="p.profile_id"
                       v-model="selInstalled"
                       :aria-label="profileLabel(p)"
                       :disabled="running || p.in_use || p.archived || !p.has_store" />
              </label>
              <span class="app-name" :title="p.profile_id">{{ profileLabel(p) }}</span>
              <span class="badge" :class="badgeFor(p)"
                    style="font-size:0.65rem;">{{ labelFor(p) }}</span>
              <span class="ms-auto d-flex gap-2">
                <button v-if="!isStorageless" class="btn btn-sm btn-outline-primary"
                        :disabled="running || p.in_use || p.archived || !p.has_store"
                        :title="catchHint(p)"
                        @click="captureRow(p)">
                  <i class="bi bi-camera me-1"></i>{{ t("addons.capture") }}
                </button>
                <button v-if="hasConfig" class="btn btn-sm btn-primary"
                        :disabled="running || p.in_use || p.archived || !p.has_store"
                        @click="injectRow(p)">
                  <i class="bi bi-box-arrow-in-down me-1"></i>{{ t("addons.inject") }}
                </button>
                <button v-if="stage0Backup[p.profile_id]"
                        class="btn btn-sm btn-outline-warning"
                        :disabled="running || p.archived" @click="rollbackRow(p)">
                  <i class="bi bi-arrow-counterclockwise me-1"></i>{{ t("addons.rollback") }}
                </button>
                <button v-if="policyActive"
                        class="btn btn-sm btn-outline-danger"
                        :disabled="running"
                        :title="t('addons.removePolicyTitle')"
                        @click="removePolicyEntry">
                  <i class="bi bi-shield-x me-1"></i>{{ t("addons.dialog.removePolicy") }}
                </button>
              </span>
              <details v-if="p.reason || (p.backups && p.backups.length) || !p.has_store"
                       class="small text-secondary w-100">
                <summary>{{ t("addons.details") }}</summary>
                <div v-if="!p.has_store" class="text-warning">
                  {{ item && item.storageless
                      ? t("addons.noStorage")
                      : t("addons.storeMissing") }}
                </div>
                <div v-if="p.reason">{{ t("addons.reason", { reason: p.reason }) }}</div>
                <div>{{ t("addons.backups", {
                    list: (p.backups || []).join(", ") || t("addons.none"),
                }) }}</div>
                <div v-if="p.updated_at">{{ t("addons.updatedAt", { date: p.updated_at }) }}</div>
              </details>
            </div>
          </div>

          <!-- ======================================== Grupo 2: não instalado -->
          <div v-if="groupNew.length" class="mb-4">
            <div class="d-flex align-items-center justify-content-between gap-2 flex-wrap mb-2">
              <h6 class="mb-0 small text-secondary text-uppercase">
                <i class="bi bi-square me-1"></i>
                {{ t("addons.groupNew", { count: groupNew.length }) }}
              </h6>
              <div class="d-flex gap-2 align-items-center flex-wrap">
                <label class="small mb-0 text-secondary">
                  <input type="checkbox" v-model="allNew"
                         :disabled="running || !newActionable.length" />
                  {{ t("addons.selectAll", { count: newActionable.length }) }}
                </label>
                <!-- D14/Q3: lote por modo (fila 1-a-1 no diálogo; policy no
                     silencioso). "Injetar add-on com config" sai até a fase
                     de config do novo fluxo (decisão do usuário). -->
                <button v-if="store.addonInstallMode === 'dialog'"
                        class="btn btn-sm btn-primary"
                        :disabled="running || !selNew.length"
                        @click="installDialogSelected">
                  <i class="bi bi-window-dock me-1"></i>
                  {{ t("addons.installSelected", { count: selNew.length }) }}
                </button>
                <button v-else class="btn btn-sm btn-warning"
                        :disabled="running || !selNew.length"
                        @click="installSilentSelected">
                  <i class="bi bi-shield-lock me-1"></i>
                  {{ t("addons.registerPolicySelected", { count: selNew.length }) }}
                </button>
                <!-- Remoção explícita da entrada (D14): some sozinha quando
                     100% instalado; aqui o usuário derruba à mão. -->
                <button v-if="policyActive"
                        class="btn btn-sm btn-outline-danger"
                        :disabled="running"
                        :title="t('addons.removePolicyTitle')"
                        @click="removePolicyEntry">
                  <i class="bi bi-shield-x me-1"></i>{{ t("addons.dialog.removePolicy") }}
                </button>
              </div>
            </div>

            <div v-for="p in groupNew" :key="p.profile_id" class="app-row"
                 :title="rowHint(p)">
              <label class="row-check-hit" :aria-label="profileLabel(p)">
                <input type="checkbox" :value="p.profile_id" v-model="selNew"
                       :aria-label="profileLabel(p)"
                       :disabled="running || p.archived
                           || p.state === 'awaiting'" />
              </label>
              <span class="app-name" :title="p.profile_id">{{ profileLabel(p) }}</span>
              <span class="badge" :class="badgeFor(p)"
                    style="font-size:0.65rem;">{{ labelFor(p) }}</span>
              <span class="ms-auto d-flex gap-2">
                <!-- D14: ação por modo (pergilinha guiada / policy).
                     Pendente (awaiting): Cancelar em vez de instalar. -->
                <template v-if="p.state !== 'awaiting'">
                  <button v-if="store.addonInstallMode === 'dialog'"
                          class="btn btn-sm btn-outline-primary"
                          :disabled="running || p.in_use || p.archived"
                          @click="installDialogRow(p)">
                    <i class="bi bi-window-dock me-1"></i>
                    {{ t("addons.installOne") }}
                  </button>
                  <button v-else
                          class="btn btn-sm btn-outline-warning"
                          :disabled="running || p.archived"
                          @click="installSilentRow(p)">
                    <i class="bi bi-shield-lock me-1"></i>{{ t("addons.dialog.registerPolicy") }}
                  </button>
                </template>
                <button v-else class="btn btn-sm btn-outline-secondary"
                        :disabled="running" @click="cancelRowPending(p)">
                  <i class="bi bi-x-circle me-1"></i>{{ t("addons.cancelPending") }}
                </button>
                <button v-if="seededInSession[p.profile_id]"
                        class="btn btn-sm btn-outline-warning"
                        :disabled="running || p.archived" @click="rollbackRow(p)">
                  <i class="bi bi-arrow-counterclockwise me-1"></i>{{ t("addons.rollback") }}
                </button>
                <button v-if="policyActive"
                        class="btn btn-sm btn-outline-danger"
                        :disabled="running"
                        :title="t('addons.removePolicyGlobalTitle')"
                        @click="removePolicyEntry">
                  <i class="bi bi-shield-x me-1"></i>{{ t("addons.dialog.removePolicy") }}
                </button>
              </span>
              <details v-if="p.reason || (p.backups && p.backups.length)"
                       class="small text-secondary w-100">
                <summary>{{ t("addons.details") }}</summary>
                <div v-if="p.reason">{{ t("addons.reason", { reason: p.reason }) }}</div>
                <div>{{ t("addons.backups", {
                    list: (p.backups || []).join(", ") || t("addons.none"),
                }) }}</div>
                <div v-if="p.updated_at">{{ t("addons.updatedAt", { date: p.updated_at }) }}</div>
              </details>
            </div>
          </div>

          <div v-if="!rows.length" class="text-center text-secondary py-5">
            {{ t("addons.noneProfiles") }}
          </div>
        </div>
      </template>
    </div>
  `,
};
