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

const STATUS_LABEL = {
    never: "sem ciclo",
    installed: "instalado",
    awaiting: "aguardando",
    cancelled: "cancelado",
    exported: "exportado",
    "exported (partial)": "exportado (parcial)",
    verified: "verificado",
    failed: "falha",
    "rolled-back": "restaurado",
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
                p => !p.in_use && !p.archived && p.state !== "awaiting",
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
        const configSummary = computed(() =>
            configSource.value
                ? `${Object.keys(configSource.value.keys || {}).length} chave(s)`
                : null
        );
        const configIsPartial = computed(
            () => (configSource.value?.skipped || []).length > 0
        );
        const sourceLabel = computed(() => {
            const src = configSource.value;
            if (!src) return "";
            const row = rows.value.find(p => p.profile_id === src.source_profile);
            return row?.site_name || src.source_profile || "desconhecido";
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
                `Injetar a config capturada em '${profileLabel(p)}'? ` +
                "Sobrescreve a config atual (com backup automático do store;" +
                " divergência na re-leitura ⇒ rollback).",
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
        const SILENT_WARNING =
            "A instalação silenciosa configura o policy AMO e instala a extensão" +
            " para TODOS os PWAs que você abrir enquanto ela estiver ativa, por" +
            " isso, é recomendado usar o modo padrão. Se está ciente disso e quer" +
            " continuar, saiba que a extensão com política ativa não pode ser" +
            " removida. Esse é um comportamento enterprise, que pode ser confundido" +
            " com o comportamento de bloatware, se estiver de acordo, continue.";

        async function consentSilent() {
            // Fonte da verdade é o disco (limpeza de localStorage no meio da
            // sessão não pode silenciar este modal) — se ficou silenciosa
            // sem consentimento, o sync rebaixa e o guard abaixo falha.
            store.syncAddonInstallMode();
            if (store.silentConsent) return true;
            const ok = await dialog.confirm(SILENT_WARNING, {
                danger: true,
                label: "Eu entendo e quero continuar",
                cancelLabel: "Cancelar, voltar a autorização individual",
            });
            if (!ok) return false;
            store.setSilentConsent(true);
            return true;
        }

        function toggleMode(mode) {
            // Sincroniza ANTES do early-return: com o modo "silent" velho em
            // memória (localStorage limpo sem reload), o clique em "Silenciosa"
            // viraria no-op e nunca chegaria aqui (ciclo do consentimento).
            store.syncAddonInstallMode();
            if (mode === store.addonInstallMode) return;
            if (mode === "dialog") {
                store.setAddonInstallMode("dialog");
                return;
            }
            consentSilent().then(ok => {
                if (ok) store.setAddonInstallMode("silent");
            });
        }

        function syncRows() {
            // recarrega as rows do overview (prova em disco já validada);
            // síncrono com item.value — chamado após ações concluídas
            rows.value = item.value ?
                item.value.profiles.map(p => ({ ...p })) : [];
        }

        async function installDialogRow(p) {
            const ok = await dialog.confirm(
                `Abrir o PWA '${profileLabel(p)}' para confirmar a instalação` +
                " do add-on? O Firefox mostra o diálogo \u201CAdicionar X?\u201D —" +
                " a instalação fica real (escrita pela própria Gecko).",
                { label: "Abrir PWA e confirmar" },
            );
            if (!ok) return;
            await store.runDialogInstall(item.value.addon_id, [p.profile_id]);
            syncRows();
        }

        async function installDialogSelected() {
            if (!selNew.value.length) return;
            const ok = await dialog.confirm(
                `Abertura guiada de ${selNew.value.length} perfil(is): abre 1` +
                " PWA por vez; confirme o diálogo \u201CAdicionar X?\u201D em cada" +
                " janela antes da próxima (fila 1-a-1).",
                { label: "Iniciar fila" },
            );
            if (!ok) return;
            const alvo = [...selNew.value];
            await store.runDialogInstall(item.value.addon_id, alvo);
            selNew.value = [];
            syncRows();
        }

        async function cancelRowPending(p) {
            const ok = await dialog.confirm(
                `Cancelar a instalação pendente em '${profileLabel(p)}'?` +
                " Nada é instalado (policy removida do pendente; start_url" +
                " temporário restaurado quando aplicável).",
            );
            if (!ok) return;
            await store.cancelPendingInstall(item.value.addon_id, p.profile_id);
            await reopenDetailStatus(); // policy_active pode ter caído no último
        }

        async function installSilentRow(p) {
            if (!(await consentSilent())) return;
            const ok = await dialog.confirm(
                `Registrar '${item.value.addon_id}' na policy para` +
                ` '${profileLabel(p)}'? Instala silenciosamente quando esse` +
                " PWA abrir (entrada removida após a detecção).",
                { label: "Registrar na policy" },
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
                `Registrar na policy para ${selNew.value.length} perfil(is)?` +
                " Entrada TEMPORÁRIA: removida quando todos os selecionados" +
                " forem detectados — perfis abrir nesse meio-tempo também" +
                " instalam (comportamento policy-global, aviso do modo).",
                { label: "Registrar na policy" },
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
                `Remover a entrada da policy de '${item.value.addon_id}'?` +
                    " AÇÃO GLOBAL (a policy vale para TODOS os perfis do" +
                    " runtime) — add-ons já instalados permanecem;" +
                    " perfis pendentes (não instalados) são cancelados e" +
                    " poderiam instalar pelo modo diálogo.",
                { label: "Remover policy AMO", danger: true },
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
                `Injetar a config capturada em ${selInstalled.value.length} perfil(is)? ` +
                "Sobrescreve a config atual (com backup automático do store;" +
                " divergência na re-leitura ⇒ rollback).",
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
                    `Restaurar o backup de ${ts} do store do addon em` +
                    ` '${profileLabel(p)}'? Volta ao estado em que a página foi aberta.`,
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
                    `Desfazer a instalação do addon em '${profileLabel(p)}'? ` +
                    "Remove o XPI, o registro no prefs e o store criados nesta sessão.",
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
                    await dialog.alert("Arquivo JSON inválido.");
                    return;
                }
                if (!data || data.format !== "pwm-addon-storage" || !data.keys) {
                    await dialog.alert(
                        "Arquivo não parece um envelope de add-on (falta 'keys').",
                    );
                    return;
                }
                importedEnvelope.value = data;
                const n = Object.keys(data.keys || {}).length;
                store.addLog(
                    `Envelope carregado: ${n} chave(s), ${(data.skipped || []).length}` +
                    ` de cache ignorada(s) (perfil de origem: ${data.source_profile || "desconhecido"}).`,
                );
            };
            reader.onerror = () => dialog.alert("Falha ao ler o arquivo.");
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
            let s = `${installedCount(a)} de ${list.length} instalado(s)`;
            if (inUse) s += ` · ${inUse} em uso`;
            return s;
        }

        function badgeFor(p) {
            return STATUS_BADGE[p.state] || "bg-secondary";
        }

        function labelFor(p) {
            if (p.in_use) return "em uso";
            if (p.archived) return "cifrado";
            if (p.reason === "em uso" || p.reason === "criptografado") {
                return p.reason === "em uso" ? "em uso" : "cifrado";
            }
            return STATUS_LABEL[p.state] || p.state;
        }

        // Hover explica POR QUE a linha está acionável ou não (pedido do
        // usuário 2026-10-13); vazio = tooltip nativa desnecessária.
        function rowHint(p) {
            if (p.in_use) {
                return "Perfil em uso — feche o PWA do site para liberar a linha.";
            }
            if (p.archived) {
                return "Perfil criptografado — descriptografe a persona para usar este perfil.";
            }
            if (!p.has_store && p.installed) {
                return item.value?.storageless === true
                    ? "Add-on sem storage: ele não grava nada no perfil — não há config a capturar/exportar."
                    : "Store ausente — abra o PWA uma vez para o add-on gravar a config.";
            }
            return "";
        }

        // Hover do próprio botão "Capturar config" (sobrepõe o da linha ao
        // passar direto sobre o botão).
        function catchHint(p) {
            if (p.in_use) {
                return "Perfil em uso — feche o PWA do site para capturar.";
            }
            if (p.archived) {
                return "Perfil criptografado — descriptografe a persona para capturar.";
            }
            if (!p.has_store) {
                return item.value?.storageless === true
                    ? "Add-on sem storage — nada a capturar."
                    : "Store ausente — abra o PWA uma vez para o add-on gravar a config.";
            }
            return "Lê a config atual do add-on neste perfil e a deixa pronta para exportar/injetar.";
        }

        return {
            store, dialog, importInput, importedEnvelope,
            item, rows, running,
            groupInstalled, groupNew, instActionable, newActionable,
            allInstalled, allNew, selInstalled, selNew,
            configSource, hasConfig, configSummary, configIsPartial, sourceLabel,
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
            STATUS_LABEL, STATUS_BADGE,
        };
    },
    template: `
    <div class="d-flex flex-column h-100">
      <input type="file" accept=".json,application/json" ref="importInput"
             style="display:none;"
             @change="onImportFile" />

      <!-- ============================================================ Vazio -->
      <div v-if="!store.addonsList.length"
           class="text-center text-secondary py-5 m-auto">
        <i class="bi bi-puzzle display-4 d-block mb-3"></i>
        Nenhum add-on com storage encontrado nos perfis.
      </div>

      <!-- ==================================================== Grid de cards -->
      <template v-else-if="!item">
        <div class="px-3 pt-2 border-bottom flex-shrink-0">
          <div class="d-flex align-items-center justify-content-between gap-2 flex-wrap mb-2">
            <span class="small text-secondary">
              <i class="bi bi-puzzle me-1"></i>
              {{ store.addonsList.length }} add-on(s)
            </span>
          </div>
        </div>

        <div class="flex-grow-1 overflow-auto p-3" style="min-height:0;">
          <div class="row row-cols-1 row-cols-md-2 row-cols-xl-3 g-3">
            <div class="col" v-for="a in store.addonsList" :key="a.addon_id">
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
        </div>
      </template>

      <!-- ========================================================== Detalhe -->
      <template v-else>
        <div class="px-3 pt-2 border-bottom flex-shrink-0">
          <div class="d-flex align-items-center justify-content-between gap-2 flex-wrap mb-1">
            <div class="d-flex align-items-center gap-2 min-w-0">
              <button class="btn btn-sm btn-outline-secondary flex-shrink-0"
                      :disabled="running" @click="closeDetail">
                <i class="bi bi-arrow-left me-1"></i>Voltar
              </button>
              <span class="small fw-semibold text-truncate">
                <i class="bi bi-puzzle me-1"></i>{{ item.addon_name }}
              </span>
            </div>
            <div class="d-flex gap-2 flex-wrap align-items-center">
              <!-- Instalação: modo padrão (diálogo 1-a-1) × silencioso (policy) -->
              <div class="btn-group btn-group-sm" role="group"
                   aria-label="Modo de instalação">
                <button type="button"
                        class="btn"
                        :class="store.addonInstallMode === 'dialog'
                            ? 'btn-success' : 'btn-outline-success'"
                        title="Instalação com autorização 1 a 1 no navegador"
                        @click="toggleMode('dialog')">
                  <i class="bi bi-window-dock me-1"></i>Diálogo
                </button>
                <button type="button"
                        class="btn"
                        :class="store.addonInstallMode === 'silent'
                            ? 'btn-warning' : 'btn-outline-warning'"
                        title="Enterprise/bloatware: policy instala na abertura"
                        @click="toggleMode('silent')">
                  <i class="bi bi-shield-lock me-1"></i>Silenciosa
                </button>
              </div>
              <button v-if="!isStorageless" class="btn btn-sm btn-outline-success"
                      :disabled="running || !configSource"
                      :title="configSource
                          ? 'Baixa o envelope da config atual como JSON'
                          : 'Capture a configuração de um site para exportá-la'"
                      @click="store.downloadAddonEnvelope(configSource)">
                <i class="bi bi-download me-1"></i>Baixar JSON
              </button>
              <button v-if="!isStorageless" class="btn btn-sm btn-outline-secondary"
                      :disabled="running" @click="pickImport">
                <i class="bi bi-upload me-1"></i>Carregar JSON
              </button>
            </div>
          </div>
          <div v-if="configSource" class="small text-secondary mb-2">
            <span v-if="importedEnvelope">
              <i class="bi bi-file-earmark-check me-1"></i>
              envelope carregado de arquivo (perfil de origem:
              {{ sourceLabel }})
            </span>
            <span v-else>
              <i class="bi bi-camera-fill me-1"></i>
              Config capturada de: {{ sourceLabel }} · {{ configSummary }}
              <span v-if="configIsPartial" class="text-warning">
                (cache ignorada — o addon recompila)
              </span>
            </span>
          </div>
        </div>

        <div class="flex-grow-1 overflow-auto p-3" style="min-height:0;">
          <div v-if="rows.filter(p => p.in_use).length"
               class="alert alert-warning py-2 small mb-2">
            <i class="bi bi-exclamation-triangle-fill me-1"></i>
            {{ rows.filter(p => p.in_use).length }} perfil(ns) estão em uso e serão pulados.
            Feche o PWA e tente novamente.
          </div>

          <!-- ============================================ Grupo 1: instalado -->
          <div v-if="groupInstalled.length" class="mb-4">
            <div class="d-flex align-items-center justify-content-between gap-2 flex-wrap mb-2">
              <h6 class="mb-0 small text-secondary text-uppercase">
                <i class="bi bi-check2-square me-1"></i>
                Instalado ({{ groupInstalled.length }})
              </h6>
              <div class="d-flex gap-2 align-items-center flex-wrap">
                <label v-if="!isStorageless" class="small mb-0 text-secondary">
                  <input type="checkbox" v-model="allInstalled"
                         :disabled="running || !instActionable.length" />
                  Selecionar todos ({{ instActionable.length }})
                </label>
                <button v-if="hasConfig" class="btn btn-sm btn-primary"
                        :disabled="running || !selInstalled.length"
                        @click="injectSelectedInstalled">
                  Injetar config nos selecionados ({{ selInstalled.length }})
                </button>
                <!-- Remoção da entrada (D14): ação global — visível também
                     no grupo instalado (pedido do usuário 2026-10-09). -->
                <button v-if="policyActive"
                        class="btn btn-sm btn-outline-danger"
                        :disabled="running"
                        title="Remove só a entrada da policy — o add-on instalado permanece"
                        @click="removePolicyEntry">
                  <i class="bi bi-shield-x me-1"></i>Remover policy AMO
                </button>
              </div>
            </div>

            <div v-for="p in groupInstalled" :key="p.profile_id" class="app-row"
                 :title="rowHint(p)">
              <input v-if="!isStorageless" type="checkbox" :value="p.profile_id"
                     v-model="selInstalled"
                     :disabled="running || p.in_use || p.archived || !p.has_store" />
              <span class="app-name" :title="p.profile_id">{{ profileLabel(p) }}</span>
              <span class="badge" :class="badgeFor(p)"
                    style="font-size:0.65rem;">{{ labelFor(p) }}</span>
              <span class="ms-auto d-flex gap-2">
                <button v-if="!isStorageless" class="btn btn-sm btn-outline-primary"
                        :disabled="running || p.in_use || p.archived || !p.has_store"
                        :title="catchHint(p)"
                        @click="captureRow(p)">
                  <i class="bi bi-camera me-1"></i>Capturar config
                </button>
                <button v-if="hasConfig" class="btn btn-sm btn-primary"
                        :disabled="running || p.in_use || p.archived || !p.has_store"
                        @click="injectRow(p)">
                  <i class="bi bi-box-arrow-in-down me-1"></i>Injetar config
                </button>
                <button v-if="stage0Backup[p.profile_id]"
                        class="btn btn-sm btn-outline-warning"
                        :disabled="running || p.archived" @click="rollbackRow(p)">
                  <i class="bi bi-arrow-counterclockwise me-1"></i>Rollback
                </button>
                <button v-if="policyActive"
                        class="btn btn-sm btn-outline-danger"
                        :disabled="running"
                        title="Remove só a entrada da policy — o add-on instalado permanece"
                        @click="removePolicyEntry">
                  <i class="bi bi-shield-x me-1"></i>Remover policy AMO
                </button>
              </span>
              <details v-if="p.reason || (p.backups && p.backups.length) || !p.has_store"
                       class="small text-secondary w-100">
                <summary>detalhes</summary>
                <div v-if="!p.has_store" class="text-warning">
                  {{ item && item.storageless
                      ? "add-on sem storage — ele não grava nada no perfil"
                      : "store ausente — abra o PWA uma vez" }}
                </div>
                <div v-if="p.reason">motivo: {{ p.reason }}</div>
                <div>backups: {{ (p.backups || []).join(", ") || "nenhum" }}</div>
                <div v-if="p.updated_at">atualizado em {{ p.updated_at }}</div>
              </details>
            </div>
          </div>

          <!-- ======================================== Grupo 2: não instalado -->
          <div v-if="groupNew.length" class="mb-4">
            <div class="d-flex align-items-center justify-content-between gap-2 flex-wrap mb-2">
              <h6 class="mb-0 small text-secondary text-uppercase">
                <i class="bi bi-square me-1"></i>
                Não instalado ({{ groupNew.length }})
              </h6>
              <div class="d-flex gap-2 align-items-center flex-wrap">
                <label class="small mb-0 text-secondary">
                  <input type="checkbox" v-model="allNew"
                         :disabled="running || !newActionable.length" />
                  Selecionar todos ({{ newActionable.length }})
                </label>
                <!-- D14/Q3: lote por modo (fila 1-a-1 no diálogo; policy no
                     silencioso). "Injetar add-on com config" sai até a fase
                     de config do novo fluxo (decisão do usuário). -->
                <button v-if="store.addonInstallMode === 'dialog'"
                        class="btn btn-sm btn-primary"
                        :disabled="running || !selNew.length"
                        @click="installDialogSelected">
                  <i class="bi bi-window-dock me-1"></i>
                  Instalar nos selecionados (fila 1-a-1: {{ selNew.length }})
                </button>
                <button v-else class="btn btn-sm btn-warning"
                        :disabled="running || !selNew.length"
                        @click="installSilentSelected">
                  <i class="bi bi-shield-lock me-1"></i>
                  Registrar na policy ({{ selNew.length }})
                </button>
                <!-- Remoção explícita da entrada (D14): some sozinha quando
                     100% instalado; aqui o usuário derruba à mão. -->
                <button v-if="policyActive"
                        class="btn btn-sm btn-outline-danger"
                        :disabled="running"
                        title="Remove só a entrada da policy — o add-on instalado permanece"
                        @click="removePolicyEntry">
                  <i class="bi bi-shield-x me-1"></i>Remover policy AMO
                </button>
              </div>
            </div>

            <div v-for="p in groupNew" :key="p.profile_id" class="app-row"
                 :title="rowHint(p)">
              <input type="checkbox" :value="p.profile_id" v-model="selNew"
                     :disabled="running || p.in_use || p.archived
                         || p.state === 'awaiting'" />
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
                    Instalar (abre PWA p/ confirmar)
                  </button>
                  <button v-else
                          class="btn btn-sm btn-outline-warning"
                          :disabled="running || p.in_use || p.archived"
                          @click="installSilentRow(p)">
                    <i class="bi bi-shield-lock me-1"></i>Registrar na policy
                  </button>
                </template>
                <button v-else class="btn btn-sm btn-outline-secondary"
                        :disabled="running" @click="cancelRowPending(p)">
                  <i class="bi bi-x-circle me-1"></i>Cancelar pendente
                </button>
                <button v-if="seededInSession[p.profile_id]"
                        class="btn btn-sm btn-outline-warning"
                        :disabled="running || p.archived" @click="rollbackRow(p)">
                  <i class="bi bi-arrow-counterclockwise me-1"></i>Rollback
                </button>
                <button v-if="policyActive"
                        class="btn btn-sm btn-outline-danger"
                        :disabled="running"
                        title="Remove a entrada da policy (global) — este perfil não é desinstalado"
                        @click="removePolicyEntry">
                  <i class="bi bi-shield-x me-1"></i>Remover policy AMO
                </button>
              </span>
              <details v-if="p.reason || (p.backups && p.backups.length)"
                       class="small text-secondary w-100">
                <summary>detalhes</summary>
                <div v-if="p.reason">motivo: {{ p.reason }}</div>
                <div>backups: {{ (p.backups || []).join(", ") || "nenhum" }}</div>
                <div v-if="p.updated_at">atualizado em {{ p.updated_at }}</div>
              </details>
            </div>
          </div>

          <div v-if="!rows.length" class="text-center text-secondary py-5">
            Nenhum perfil vinculado a este add-on.
          </div>
        </div>
      </template>
    </div>
  `,
};
