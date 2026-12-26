// Estado do dashboard: personas, sites, edit-mode e log
import { defineStore } from "pinia";
import { computed, ref } from "vue";
import { Api, onLog } from "../lib/api.js";
import { t } from "../lib/i18n.js";
import { useDialogStore } from "./dialog.js";

// Visões derivadas (não são personas reais): `all` = todos os sites
// detectados; `unassigned` = sites pendentes/sem persona (sempre ativos).
export const VIRTUAL_PERSONA_IDS = Object.freeze(["all", "unassigned"]);
export function isVirtualPersona(id) {
    return VIRTUAL_PERSONA_IDS.includes(id);
}

export const useDashboardStore = defineStore("dashboard", () => {
    const personas = ref([]);
    const sites = ref([]);
    const activePersonaId = ref(null);
    // Fase 11 (F11-E1): cifrar todos os perfis ao encerrar sessão (default sim)
    const lockOnLogout = ref(true);
    const loaded = ref(false);
    const error = ref("");
    const pending = ref([]);

    // Fase 10: atividade (lock/apply) + toasts + reconciliação pendente
    const activity = ref({ running: false, phase: "", current: 0, total: 0, message: "" });
    const toasts = ref([]);
    const reconcilePending = ref(false);
    // Runtime do Firefox PWA ausente -> banner (docs/firefoxpwa-guard-and-fresh-start.md)
    const firefoxpwaOk = ref(true);
    let lastProgressAt = 0;

    // Aba "Resultante" (docs/uxui-enhance-loading-state.md §3.1): cache do
    // GET /effective/state, atualizado a cada progresso SSE/complete.
    const resultante = ref(null);
    let pollTimer = null; // polling de /status p/ apply externo (F5/restart)

    function setActivity(patch) {
        activity.value = { ...activity.value, ...patch };
    }

    function pushToast(message, type = "info", ttl = 6000) {
        const id = `${Date.now()}-${Math.random()}`;
        toasts.value.push({ id, message, type });
        setTimeout(() => {
            toasts.value = toasts.value.filter(t => t.id !== id);
        }, ttl);
    }

    // F10-D7: progresso no indicador (sidebar/toaster) e no log (throttled)
    function handleProgress(data) {
        setActivity({ current: data.current, total: data.total, message: data.message });
        const now = Date.now();
        if (now - lastProgressAt > 1000) {
            lastProgressAt = now;
            const n = data.total ? Math.min(data.current + 1, data.total) : "";
            addLog(`${data.message}${n ? ` (${n}/${data.total})` : ""}`);
        }
    }

    function applySummary(data, prefix) {
        const bits = [];
        const enc = data.encrypted || data.locked;
        if (enc?.length) bits.push(t("dashboard.summary.encrypted", { count: enc.length }));
        if (data.unlocked?.length) {
            bits.push(t("dashboard.summary.restored", { count: data.unlocked.length }));
        }
        if (data.hidden?.length) {
            bits.push(t("dashboard.summary.hidden", { count: data.hidden.length }));
        }
        if (data.shown?.length) {
            bits.push(t("dashboard.summary.shown", { count: data.shown.length }));
        }
        const pend = data.pending || data.skipped;
        if (pend?.length) {
            bits.push(t("dashboard.summary.pending", { count: pend.length }));
        }
        if (data.failed?.length) {
            bits.push(t("dashboard.summary.failed", { count: data.failed.length }));
        }
        return t("dashboard.summary.result", {
            prefix,
            summary: bits.length ? bits.join("; ") : t("dashboard.summary.nothing"),
        });
    }

    // 2-mode state machine: runtime | edit
    const currentMode = ref("runtime");
    const editingPersonaId = ref(null);
    // Seção ativa (docs/sidebar-reimagined.md, D1-D3): o menu lateral e o
    // contêiner mudam juntos por seção. A página DENTRO da seção Personas
    // mora em personaPage — 'estado' é a página inicial (pendências/estado).
    const mainTab = ref("personas");
    // normalize-ui (D9): 'catalogo' é a home nova da seção (catálogo de
    // personas com Novo + toggles); 'estado' = Resultante; 'lista' = página
    // interna da persona (instalados / modo edição).
    const personaPage = ref("catalogo"); // "catalogo" | "estado" | "lista"
    // Página dentro da seção Configuração (Geral · Perfis · Trocar senhas).
    const configPage = ref("geral"); // "geral" | "perfis" | "senhas"
    // Perfis reais do runtime + histórico recente de mudanças (sync).
    const runtimeProfiles = ref([]);
    const syncEvents = ref([]);
    const runtimeProfilesLoading = ref(false);
    const backups = ref({ items: [], total_bytes: 0, legacy: [], legacy_total_bytes: 0 });
    const backupsLoading = ref(false);

    // Log
    const log = ref([]);
    onLog(entry => {
        log.value.unshift(entry);
        if (log.value.length > 50) log.value.pop();
    });
    function addLog(message, ok = true) {
        log.value.unshift({
            time: new Date().toLocaleTimeString(),
            method: "SYS",
            path: "",
            status: "",
            ok,
            message,
        });
        if (log.value.length > 50) log.value.pop();
    }
    function clearLog() {
        log.value = [];
    }

    // Computed
    const sortedPersonas = computed(() =>
        [...personas.value].sort((a, b) => a.name.localeCompare(b.name))
    );
    const realPersonas = computed(() =>
        sortedPersonas.value.filter(p => !isVirtualPersona(p.id))
    );
    const allPersona = computed(() =>
        personas.value.find(p => p.id === "all") || null
    );
    const unassignedPersona = computed(() =>
        personas.value.find(p => p.id === "unassigned") || null
    );

    const activePersona = computed(() =>
        personas.value.find(p => p.id === activePersonaId.value)
    );

    const editingPersona = computed(() =>
        personas.value.find(p => p.id === editingPersonaId.value)
    );

    const sitesForActivePersona = computed(() => {
        if (!activePersona.value) return sites.value;
        const assigned = new Set(activePersona.value.site_ids || []);
        return sites.value.filter(s => assigned.has(s.app_id));
    });

    // Actions
    async function load() {
        error.value = "";
        try {
            const [p, s, lol, pend, st, ais] = await Promise.all([
                Api.get("/personas"),
                Api.get("/sites"),
                Api.get("/settings/lock-on-logout").catch(() => ({ enabled: true })),
                Api.get("/actions/pending").catch(() => ({ items: [] })),
                Api.get("/status").catch(() => ({ reconcile_pending: false, firefoxpwa_ok: true })),
                Api.get("/settings/addon-install").catch(() => null),
            ]);
            personas.value = p;
            sites.value = s;
            lockOnLogout.value = lol.enabled !== false;
            if (ais) _applyAddonInstallSettings(ais);
            pending.value = pend.items || [];
            reconcilePending.value = !!st.reconcile_pending;
            firefoxpwaOk.value = st.firefoxpwa_ok !== false;
            // Decisão 2: apply em andamento (F5/restart/outro cliente) não
            // pode deixar o usuário cego -> indicador em fase "externo" +
            // polling de /status até running=false (guarda de reentrada do
            // runApply evita uma segunda aplicação enfileirada).
            if (st.apply?.running && !activity.value.running) {
                startExternalPolling(st.apply);
            } else if (!st.apply?.running && activity.value.phase === "externo") {
                stopExternalPolling();
            }

            if (!p.some(x => x.id === activePersonaId.value)) {
                activePersonaId.value = p.length ? p[0].id : null;
            }
            loaded.value = true;
            addLog(t("dashboard.log.loaded"));
        } catch (e) {
            error.value = e.message;
            // store.error nunca é renderizado — manda pro log, em vermelho
            addLog(t("dashboard.log.loadFailed", { error: e.message }), false);
        }
    }

    // Fonte única da aba "Resultante": sites + pendências + resumo + last_apply
    async function loadResultante() {
        try {
            resultante.value = await Api.get("/effective/state");
        } catch (e) {
            addLog(t("dashboard.log.resultanteFailed", { error: e.message }), false);
        }
    }

    // Decisão 2 (docs/uxui-enhance-loading-state.md §3.1): acompanha um apply
    // em andamento no backend (F5/restart/outro cliente) via /status a 2,5s.
    function startExternalPolling(initial) {
        if (pollTimer) return;
        setActivity({
            running: true, phase: "externo",
            current: initial.current || 0, total: initial.total || 0,
            message: initial.message || t("dashboard.log.externalMessage"),
        });
        addLog(t("dashboard.log.externalRunning"));
        pollTimer = setInterval(async () => {
            let st;
            try {
                st = await Api.get("/status");
            } catch {
                return; // rede caiu: mantém o polling ativo
            }
            reconcilePending.value = !!st.reconcile_pending;
            if (st.apply?.running) {
                setActivity({
                    current: st.apply.current || 0,
                    total: st.apply.total || 0,
                    message: st.apply.message || t("dashboard.log.externalState"),
                });
                return;
            }
            stopExternalPolling();
            addLog(t("dashboard.log.externalDone"));
            await load();
        }, 2500);
    }

    function stopExternalPolling() {
        if (pollTimer) {
            clearInterval(pollTimer);
            pollTimer = null;
        }
        if (activity.value.phase === "externo") {
            setActivity({ running: false, phase: "", current: 0, total: 0, message: "" });
        }
    }

    // ES-D2: expiração de sessão apaga TUDO que a aba carregou — o Dashboard
    // é desmontado em seguida, então nada resta no DOM. Preferências
    // persistidas (lockOnLogout, addons) permanecem.
    function reset() {
        stopExternalPolling();
        lastProgressAt = 0;
        personas.value = [];
        sites.value = [];
        pending.value = [];
        resultante.value = null;
        log.value = [];
        toasts.value = [];
        scripts.value = [];
        addonsList.value = [];
        addonCapture.value = null;
        addonInstallMode.value = "dialog";
        silentConsent.value = false;
        addonManagedPolicies.value = [];
        scriptStatus.value = null;
        scriptRun.value = null;
        selectedScriptId.value = null;
        selectedAddonId.value = null;
        activePersonaId.value = null;
        editingPersonaId.value = null;
        currentMode.value = "runtime";
        mainTab.value = "personas";
        personaPage.value = "catalogo";
        configPage.value = "geral";
        runtimeProfiles.value = [];
        syncEvents.value = [];
        runtimeProfilesLoading.value = false;
        backups.value = { items: [], total_bytes: 0, legacy: [], legacy_total_bytes: 0 };
        backupsLoading.value = false;
        reconcilePending.value = false;
        firefoxpwaOk.value = true;
        activity.value = { running: false, phase: "", current: 0, total: 0, message: "" };
        error.value = "";
        loaded.value = false;
    }

    async function togglePersona(personaId) {
        if (currentMode.value !== "runtime") {
            addLog(t("personas.log.editModeExit"));
            return;
        }
        if (isVirtualPersona(personaId)) return; // visão derivada sempre ativa
        const p = personas.value.find(x => x.id === personaId);
        if (!p) return;
        const prev = p.enabled;
        try {
            const resp = await Api.post(`/personas/${personaId}/toggle`);
            p.enabled = !prev;
            addLog(t(p.enabled ? "personas.log.activated" : "personas.log.deactivated",
                { name: p.name }));
            if (resp.reconcile_pending) reconcilePending.value = true;
            await runApply({ title: t("personas.log.applyTitle", { name: p.name }) });
        } catch (e) {
            p.enabled = prev;
            addLog(t("personas.log.toggleFailed", { error: e.message }), false);
        }
    }

    async function createPersona(name) {
        if (!name?.trim()) return;
        try {
            const newP = await Api.post("/personas", { name: name.trim() });
            personas.value.push(newP);
            // normalize-ui: criar no catálogo navega para a página interna
            activePersonaId.value = newP.id;
            personaPage.value = "lista";
            addLog(t("personas.log.created", { name: name.trim() }));
        } catch (e) {
            addLog(t("personas.log.createFailed", { error: e.message }), false);
        }
    }

    async function renamePersona(id, newName) {
        if (!newName?.trim()) return;
        if (isVirtualPersona(id)) { addLog(t("personas.log.allRename")); return; }
        try {
            await Api.post(`/personas/${id}/rename`, { name: newName.trim() });
            const p = personas.value.find(x => x.id === id);
            if (p) {
                p.name = newName.trim();
                addLog(t("personas.log.renamed", { name: newName.trim() }));
            }
        } catch (e) {
            addLog(t("personas.log.renameFailed", { error: e.message }), false);
        }
    }

    async function deletePersona(id) {
        const p = personas.value.find(x => x.id === id);
        if (!p) return;
        if (isVirtualPersona(id)) { addLog(t("personas.log.allDelete")); return; }
        const ok = await useDialogStore().confirm(
            t("personas.confirmDelete", { name: p.name }),
            { danger: true, label: t("personas.deleteLabel") },
        );
        if (!ok) return;
        try {
            const resp = await Api.post(`/personas/${id}/delete`);
            personas.value = personas.value.filter(x => x.id !== id);
            if (activePersonaId.value === id) activePersonaId.value = personas.value[0]?.id || null;
            if (editingPersonaId.value === id) exitEditMode();
            // normalize-ui: exclusão parte da página interna ⇒ volta ao catálogo
            personaPage.value = "catalogo";
            addLog(t("personas.log.deleted", { name: p.name }));
            if (resp.reconcile_pending) reconcilePending.value = true;
            await runApply({
                title: t("personas.log.applyTitle", { name: p.name }),
            });
        } catch (e) {
            addLog(t("personas.log.deleteFailed", { error: e.message }), false);
        }
    }

    function enterEditMode(personaId) {
        const p = personas.value.find(x => x.id === personaId);
        if (!p) return;
        if (isVirtualPersona(personaId)) { addLog(t("personas.log.allEdit")); return; }
        currentMode.value = "edit";
        editingPersonaId.value = personaId;
        activePersonaId.value = personaId;
        mainTab.value = "personas";
        personaPage.value = "lista";
        addLog(t("personas.log.editing", { name: p.name }));
    }

    async function exitEditMode() {
        currentMode.value = "runtime";
        editingPersonaId.value = null;
        addLog(t("personas.log.editExited"));
        await load();
    }

    async function savePersonaSites(personaId, siteIds) {
        try {
            const resp = await Api.post(`/personas/${personaId}/sites`, { site_ids: siteIds });
            const p = personas.value.find(x => x.id === personaId);
            if (p) p.site_ids = siteIds;
            if (resp.reconcile_pending) reconcilePending.value = true;
            addLog(t("personas.log.sitesSaved", {
                count: siteIds.length, name: p?.name || personaId,
            }));
            await exitEditMode();
            await runApply({
                title: t("personas.log.applyTitle", { name: p?.name || personaId }),
            });
        } catch (e) {
            addLog(t("personas.log.sitesSaveFailed", { error: e.message }), false);
        }
    }

    function _personasFilename(includeProfiles) {
        const d = new Date();
        const stamp = [
            d.getFullYear(),
            String(d.getMonth() + 1).padStart(2, "0"),
            String(d.getDate()).padStart(2, "0"),
        ].join("");
        return includeProfiles
            ? `pwm-personas-completo-${stamp}.json`
            : `pwm-personas-${stamp}.json`;
    }

    // Backup portátil de personas (docs/plans/personas-backup.md): baixa o
    // envelope JSON da API (manifesto de CRUD + sites; `--with-profiles`
    // traz vínculos site→perfil p/ restore recuperável).
    async function exportPersonas(includeProfiles) {
        try {
            const qs = includeProfiles ? "?profiles=true" : "";
            const r = await Api.get(`/personas/export${qs}`);
            _downloadJson(r, _personasFilename(includeProfiles));
            addLog(t("personas.log.exported", {
                file: _personasFilename(includeProfiles),
                count: r.personas?.length || 0,
            }));
        } catch (e) {
            addLog(t("personas.log.exportFailed", { error: e.message }), false);
            pushToast(t("personas.toast.exportFailed", { error: e.message }), "danger");
        }
    }

    // Importação de backup: merge por id (nunca replace via UI). Recarrega a
    // lista do servidor e aplica em seguida (a rota seta reconcile_pending).
    async function importPersonas(payload) {
        try {
            const r = await Api.post("/personas/import", payload);
            await load();
            if (r.reconcile_pending) reconcilePending.value = true;
            addLog(t("personas.log.imported", {
                created: r.created, updated: r.updated, removed: r.removed,
            }));
            await runApply({ title: t("personas.log.applyImported") });
        } catch (e) {
            addLog(t("personas.log.importFailed", { error: e.message }), false);
            pushToast(t("personas.toast.importFailed", { error: e.message }), "danger");
        }
    }

    function selectPersona(id) {
        activePersonaId.value = id;
        personaPage.value = "lista";
    }

    // Entrada fixa "Estado atual" do menu lateral (página inicial de Personas)
    function selectEstadoAtual() {
        personaPage.value = "estado";
    }

    // Entrada fixa "Catálogo" do menu lateral (normalize-ui, D9)
    function selectPersonaCatalog() {
        personaPage.value = "catalogo";
    }

    function selectConfigPage(page) {
        configPage.value = page;
    }

    // Configuração → Perfis: perfis reais do runtime + eventos recentes.
    async function loadRuntimeProfiles() {
        runtimeProfilesLoading.value = true;
        try {
            const [profilesResp, eventsResp] = await Promise.all([
                Api.get("/runtime/profiles"),
                Api.get("/sites/events").catch(() => ({ items: [] })),
            ]);
            runtimeProfiles.value = profilesResp.profiles || [];
            syncEvents.value = eventsResp.items || [];
        } catch (e) {
            addLog(t("profiles.log.loadFailed", { error: e.message }), false);
        } finally {
            runtimeProfilesLoading.value = false;
        }
    }

    async function extractRuntimeProfile(appId, name) {
        try {
            const r = await Api.post(
                `/runtime/profiles/${encodeURIComponent(appId)}/extract`,
                { name },
            );
            addLog(t("profiles.log.extracted", {
                name: r.name || appId, profile: r.profile_id,
            }));
            pushToast(t("profiles.toast.extracted", {
                name: r.name || appId,
            }), "success");
            await loadRuntimeProfiles();
            await load();
            await loadResultante();
            return r;
        } catch (e) {
            addLog(t("profiles.log.extractFailed", { error: e.message }), false);
            pushToast(t("profiles.toast.extractFailed", {
                error: e.message,
            }), "danger");
            return null;
        }
    }

    async function dismissSyncEvent(eventId) {
        try {
            await Api.post(
                `/sites/events/${encodeURIComponent(eventId)}/dismiss`,
            );
            addLog(t("profiles.log.eventDismissed"));
            await loadRuntimeProfiles();
            return true;
        } catch (e) {
            addLog(t("profiles.log.eventFailed", { error: e.message }), false);
            pushToast(t("profiles.toast.eventFailed", {
                error: e.message,
            }), "danger");
            return false;
        }
    }

    async function reinstallSyncEvent(eventId) {
        try {
            const r = await Api.post(
                `/sites/events/${encodeURIComponent(eventId)}/reinstall`,
            );
            addLog(t("profiles.log.reinstalled", {
                name: r.name || r.app_id || eventId,
            }));
            pushToast(t("profiles.toast.reinstalled", {
                name: r.name || r.app_id || eventId,
            }), "success");
            await loadRuntimeProfiles();
            await load();
            await loadResultante();
            return r;
        } catch (e) {
            addLog(t("profiles.log.reinstallFailed", { error: e.message }), false);
            pushToast(t("profiles.toast.reinstallFailed", {
                error: e.message,
            }), "danger");
            return null;
        }
    }

    async function loadBackups() {
        backupsLoading.value = true;
        try {
            backups.value = await Api.get("/backups");
        } catch (e) {
            addLog(t("backups.log.loadFailed", { error: e.message }), false);
        } finally {
            backupsLoading.value = false;
        }
    }

    async function restoreBackup(id, name) {
        try {
            const r = await Api.post(`/backups/${encodeURIComponent(id)}/restore`);
            addLog(t("backups.log.restored", { name: name || id }));
            pushToast(t("backups.toast.restored"), "success");
            await loadBackups();
            await load();
            await loadResultante();
            return r;
        } catch (e) {
            addLog(t("backups.log.restoreFailed", { error: e.message }), false);
            pushToast(t("backups.toast.restoreFailed", { error: e.message }), "danger");
            return null;
        }
    }

    async function deleteBackup(id) {
        try {
            await Api.post(`/backups/${encodeURIComponent(id)}/delete`);
            addLog(t("backups.log.deleted"));
            await loadBackups();
            return true;
        } catch (e) {
            addLog(t("backups.log.deleteFailed", { error: e.message }), false);
            pushToast(t("backups.toast.deleteFailed", { error: e.message }), "danger");
            return false;
        }
    }

    async function deleteOldBackups(dryRun) {
        try {
            const r = await Api.post("/backups/delete-old", { dry_run: dryRun });
            if (!dryRun) {
                addLog(t("backups.log.deleteOld", { count: r.count }));
                await loadBackups();
            }
            return r;
        } catch (e) {
            addLog(t("backups.log.deleteOldFailed", { error: e.message }), false);
            pushToast(t("backups.toast.deleteOldFailed", { error: e.message }), "danger");
            return null;
        }
    }

    // Fase 11 (F11-E1): opcional "criptografar tudo ao encerrar"
    async function setLockOnLogout(enabled) {
        const resp = await Api.post("/settings/lock-on-logout", { enabled });
        lockOnLogout.value = resp.enabled;
        addLog(t(resp.enabled ? "dashboard.lock.on" : "dashboard.lock.off"));
    }

    async function retryPending() {
        try {
            const r = await Api.post("/actions/retry");
            const n = (r.locked?.length || 0) + (r.hidden?.length || 0);
            addLog(n
                ? t("dashboard.retry.applied", { count: n })
                : t("dashboard.retry.nothing"));
            await load();
            await loadResultante();
        } catch (e) {
            addLog(t("dashboard.retry.failed", { error: e.message }), false);
        }
    }

    // F9-D6: encerra o PWA (SIGTERM) e reaplica o lock; `force` usa SIGKILL.
    async function closePending(item, force = false) {
        const nome = item.label || item.id;
        try {
            const r = await Api.post("/actions/close", {
                app_id: item.app_id || undefined,
                profile_id: item.profile_id || item.id,
                force,
            });
            const n = (r.locked?.length || 0) + (r.hidden?.length || 0);
            addLog(t("dashboard.pending.log", {
                action: t(force ? "dashboard.pending.forceClose" : "dashboard.pending.close"),
                name: nome,
                state: t(r.closed ? "dashboard.pending.closed" : "dashboard.pending.stillOpen"),
                suffix: n
                    ? t("dashboard.pending.suffixActions", { count: n })
                    : t("dashboard.pending.suffixNone"),
            }));
            pending.value = r.pending || [];
            loadResultante();
            return r;
        } catch (e) {
            addLog(t("dashboard.pending.closeFailed", {
                name: nome, error: e.message,
            }), false);
            return null;
        }
    }

    // F10-D2/D7: reconcilia estado (descriptografa ativos / criptografa
    // inativos). ops {title, phase} customiza o indicador (§3.1 do plano de
    // UX); guarda anti duplo-clique mantida.
    async function runApply(opts = {}) {
        if (activity.value.running) return;
        const title = opts.title || t("dashboard.apply.defaultTitle");
        setActivity({
            running: true, phase: opts.phase || "apply", current: 0, total: 0,
            message: title,
        });
        addLog(t("dashboard.apply.started"));
        let ok = true;
        try {
            await Api.streamSSE("/actions/apply", {}, {
                // extra {profile_id, action, label}: move a aba Resultante ao vivo
                progress: data => {
                    handleProgress(data);
                    if (resultante.value) loadResultante();
                },
                complete: data => {
                    (data.failed || []).forEach(f => addLog(
                        t("dashboard.apply.failedItem", {
                            item: f.label || f.id, error: f.error,
                        }), false,
                    ));
                    const msg = applySummary(data, t("dashboard.apply.summaryPrefix"));
                    addLog(msg);
                    pushToast(msg, data.failed?.length ? "warning" : "success");
                    if (data.pending) pending.value = data.pending;
                    loadResultante();
                },
                error: data => {
                    ok = false;
                    addLog(t("dashboard.apply.failed", { error: data.error }), false);
                    pushToast(t("dashboard.apply.failed", { error: data.error }), "danger");
                },
            });
        } catch (e) {
            ok = false;
            addLog(t("dashboard.apply.failed", { error: e.message }), false);
            pushToast(t("dashboard.apply.failed", { error: e.message }), "danger");
        } finally {
            setActivity({ running: false, current: 0, total: 0, message: "" });
            if (ok) reconcilePending.value = false;
            await load();
        }
    }

    // F10-D7: "Encerrar sessão" com progresso no indicador/toaster/log
    async function runLock() {
        if (activity.value.running) return null;
        const vaiCifrar = lockOnLogout.value;
        setActivity({
            running: true, phase: "lock", current: 0, total: 0,
            message: t(vaiCifrar
                ? "dashboard.lock.starting"
                : "dashboard.lock.ending"),
        });
        addLog(t(vaiCifrar
            ? "dashboard.lock.startEncrypt"
            : "dashboard.lock.startNoEncrypt"));
        let result = null;
        try {
            await Api.streamSSE("/actions/lock", {}, {
                progress: handleProgress,
                complete: data => {
                    result = data;
                    const msg = data.disabled
                        ? t("dashboard.lock.doneDisabled")
                        : applySummary(data, t("dashboard.lock.donePrefix"));
                    addLog(msg);
                    pushToast(msg, data.failed?.length ? "warning" : "success");
                },
                error: data => {
                    addLog(t("dashboard.lock.failed", { error: data.error }), false);
                    pushToast(t("dashboard.lock.failed", { error: data.error }), "danger");
                },
                wiped: () => addLog(t("dashboard.lock.wiped")),
            });
        } catch (e) {
            addLog(t("dashboard.lock.failed", { error: e.message }), false);
            pushToast(t("dashboard.lock.failed", { error: e.message }), "danger");
        } finally {
            setActivity({ running: false, current: 0, total: 0, message: "" });
        }
        return result;
    }

    // F10-D3: importa sites e reconcilia (progresso via runApply/SSE)
    async function syncSites() {
        try {
            const result = await Api.post("/sites/sync?reconcile=false");
            addLog(t("dashboard.sync.result", {
                imported: result.imported,
                updated: result.updated,
                total: result.total_in_config ?? 0,
            }));
        } catch (e) {
            addLog(t("dashboard.sync.failed", { error: e.message }), false);
            pushToast(t("dashboard.sync.failed", { error: e.message }), "danger");
            return;
        }
        await runApply();
    }

    // Aba Scripts (docs/scripts-tab.md): catálogo de prefs declarativas + status
    // lido do disco por site (fonte da verdade = user.js, decisão D4).
    const scripts = ref([]);
    const selectedScriptId = ref(null);
    const scriptStatus = ref(null); // {items:[{app_id,name,status,reason}], template}
    const scriptRun = ref(null);    // último batch {action, applied, skipped, failed}

    // normalize-ui (D5): dinâmico sempre A→z (catálogo + menu lateral)
    const sortedScripts = computed(() =>
        [...scripts.value].sort((a, b) =>
            (a.title || "").localeCompare(b.title || ""))
    );

    async function loadScripts() {
        try {
            scripts.value = await Api.get("/scripts");
            // v1.1: sem seleção = grid de cards (docs/scripts-tab-enhanced.md);
            // só garante que a seleção atual ainda exista.
            if (selectedScriptId.value &&
                !scripts.value.some(s => s.id === selectedScriptId.value)) {
                selectedScriptId.value = null;
                scriptStatus.value = null;
            }
            await loadScriptStatus(selectedScriptId.value);
        } catch (e) {
            addLog(t("scripts.log.loadFailed", { error: e.message }), false);
        }
    }

    async function loadScriptStatus(id) {
        if (!id) { scriptStatus.value = null; return; }
        try {
            scriptStatus.value = await Api.get(`/scripts/${id}/status`);
        } catch (e) {
            addLog(t("scripts.log.statusFailed", { error: e.message }), false);
        }
    }

    function closeScriptDetail() {
        selectedScriptId.value = null;
        scriptStatus.value = null;
    }

    // Seleção compartilhada: card da grade e item do menu lateral
    // (docs/sidebar-reimagined.md §5.2) mudam a MESMA ref — o contêiner
    // só reage ("mudou a ref da store, atualiza").
    function selectScript(id) {
        selectedScriptId.value = id;
        loadScriptStatus(id);
    }

    function _scriptTitle(id) {
        return scripts.value.find(s => s.id === id)?.title || id;
    }

    // Lote único (apply/remove) com guarda anti reentrada e resumo no log/toast
    async function runScriptBatch(action, targets, includeTemplate) {
        const id = selectedScriptId.value;
        if (!id || activity.value.running) return null;
        setActivity({
            running: true, phase: "scripts", current: 0, total: targets.length,
            message: t(action === "apply"
                ? "scripts.log.batchApplying"
                : "scripts.log.batchRemoving"),
        });
        try {
            const r = await Api.request(`/scripts/${id}/${action}`, {
                method: "POST",
                body: JSON.stringify({ targets, include_template: includeTemplate }),
            });
            scriptRun.value = { action, ...r };
            const bits = [t("scripts.summary.applied", { count: r.applied.length })];
            if (r.skipped.length) {
                bits.push(t("scripts.summary.skipped", { count: r.skipped.length }));
            }
            if (r.failed.length) {
                bits.push(t("scripts.summary.failed", { count: r.failed.length }));
            }
            const summary = t("scripts.log.batchResult", {
                title: _scriptTitle(id), summary: bits.join("; "),
            });
            addLog(summary);
            r.failed.forEach(f => addLog(
                t("scripts.log.batchFailedItem", { id: f.id, error: f.error }), false,
            ));
            pushToast(
                summary,
                r.failed.length ? "warning" : r.skipped.length ? "info" : "success",
            );
            await loadScriptStatus(id);
            return r;
        } catch (e) {
            addLog(t("scripts.log.batchFailed", { error: e.message }), false);
            pushToast(t("scripts.toast.batchFailed", { error: e.message }), "danger");
            return null;
        } finally {
            setActivity({ running: false, phase: "", current: 0, total: 0, message: "" });
        }
    }

    function applyScript(targets, includeTemplate = false) {
        return runScriptBatch("apply", targets, includeTemplate);
    }

    function removeScript(targets, includeTemplate = false) {
        return runScriptBatch("remove", targets, includeTemplate);
    }

    async function createScript(payload) {
        try {
            const s = await Api.post("/scripts", payload);
            scripts.value.push(s);
            selectedScriptId.value = s.id;
            await loadScriptStatus(s.id);
            addLog(t("scripts.log.created", { title: s.title }));
            return s;
        } catch (e) {
            addLog(t("scripts.log.createFailed", { error: e.message }), false);
            pushToast(t("scripts.toast.createFailed", { error: e.message }), "danger");
            return null;
        }
    }

    async function updateScript(id, payload) {
        try {
            const s = await Api.request(`/scripts/${id}`, {
                method: "PUT",
                body: JSON.stringify(payload),
            });
            const i = scripts.value.findIndex(x => x.id === id);
            if (i !== -1) scripts.value[i] = s;
            await loadScriptStatus(id);
            addLog(t("scripts.log.updated", { title: s.title }));
            return s;
        } catch (e) {
            addLog(t("scripts.log.updateFailed", { error: e.message }), false);
            pushToast(t("scripts.toast.updateFailed", { error: e.message }), "danger");
            return null;
        }
    }

    async function deleteScript(id) {
        const title = _scriptTitle(id);
        const ok = await useDialogStore().confirm(
            t("scripts.confirmDelete", { title }),
            { danger: true, label: t("common.delete") },
        );
        if (!ok) return false;
        try {
            await Api.request(`/scripts/${id}`, { method: "DELETE" });
            scripts.value = scripts.value.filter(s => s.id !== id);
            if (selectedScriptId.value === id) closeScriptDetail();
            addLog(t("scripts.log.deleted", { title }));
            return true;
        } catch (e) {
            addLog(t("scripts.log.deleteFailed", { error: e.message }), false);
            pushToast(t("scripts.toast.deleteFailed", { error: e.message }), "danger");
            return false;
        }
    }

    // v1.1: portabilidade JSON (E1–E5 de docs/scripts-tab-enhanced.md).
    // Conteúdo não sensível: export = download do payload; import = merge
    // por id no servidor (a UI nunca envia replace — destrutivo só na CLI).
    async function exportScripts() {
        try {
            const payload = await Api.get("/scripts/export");
            const blob = new Blob(
                [JSON.stringify(payload, null, 2) + "\n"],
                { type: "application/json" },
            );
            const url = URL.createObjectURL(blob);
            const d = new Date();
            const stamp = [
                d.getFullYear(),
                String(d.getMonth() + 1).padStart(2, "0"),
                String(d.getDate()).padStart(2, "0"),
            ].join("");
            const a = document.createElement("a");
            a.href = url;
            a.download = `pwm-scripts-${stamp}.json`;
            document.body.appendChild(a);
            a.click();
            a.remove();
            URL.revokeObjectURL(url);
            const n = Array.isArray(payload.scripts) ? payload.scripts.length : 0;
            addLog(t("scripts.log.exported", {
                count: n, file: `pwm-scripts-${stamp}.json`,
            }));
            pushToast(t("scripts.toast.exported", { count: n }), "success");
            return true;
        } catch (e) {
            addLog(t("scripts.log.exportFailed", { error: e.message }), false);
            pushToast(t("scripts.toast.exportFailed", { error: e.message }), "danger");
            return false;
        }
    }

    async function importScripts(payload) {
        if (activity.value.running) return null;
        setActivity({
            running: true, phase: "scripts", current: 0, total: 0,
            message: t("scripts.log.importing"),
        });
        try {
            const r = await Api.post("/scripts/import", {
                scripts: payload.scripts,
                replace: false,
            });
            const bits = [];
            if (r.created) bits.push(t("scripts.summary.created", { count: r.created }));
            if (r.updated) bits.push(t("scripts.summary.updated", { count: r.updated }));
            const summary = bits.join(", ") || t("scripts.summary.noChanges");
            addLog(t("scripts.log.imported", { summary }));
            pushToast(t("scripts.toast.imported", { summary }), "success");
            await loadScripts();
            return r;
        } catch (e) {
            addLog(t("scripts.log.importFailed", { error: e.message }), false);
            pushToast(t("scripts.toast.importFailed", { error: e.message }), "danger");
            return null;
        } finally {
            setActivity({
                running: false, phase: "", current: 0, total: 0, message: "",
            });
        }
    }

    // Aba Add-ons (docs/addon-tab.md): storage.local do add-on (uBlock).
    // Captura = envelope do perfil de referência; apply = lote com backup
    // raw automático + verify + rollback em divergência (decisões A1–A3).
    const addonsList = ref([]); // [{addon_id, addon_name, profiles:[{...}]}]

    // normalize-ui (D5): dinâmico sempre A→z (catálogo + menu lateral)
    const sortedAddons = computed(() =>
        [...addonsList.value].sort((a, b) =>
            (a.addon_name || "").localeCompare(b.addon_name || ""))
    );
    const addonCapture = ref(null); // último envelope capturado
    // Etapa 8 (docs/scripts-tab-enhanced-v2.md): sem seleção = catálogo de
    // cards; seleção na store (espelho de selectedScriptId) sobrevive à
    // troca de abas.
    const selectedAddonId = ref(null);
    // Modos de instalação (docs/addons-ui-v2.md §0/D14): padrão = diálogo
    // (autorização 1 a 1 no Gecko) × silencioso = policy (consentimento
    // explícito). Estado no backend (runtime_state), não em localStorage.
    const addonInstallMode = ref("dialog");
    const silentConsent = ref(false);
    const addonManagedPolicies = ref([]);

    function _applyAddonInstallSettings(r) {
        addonInstallMode.value = r.mode === "silent" ? "silent" : "dialog";
        silentConsent.value = !!r.consent;
        addonManagedPolicies.value = r.managed_policies || [];
    }

    async function refreshAddonInstallSettings() {
        const r = await Api.get("/settings/addon-install");
        _applyAddonInstallSettings(r);
        return r;
    }

    async function syncAddonInstallMode() {
        try {
            const r = await refreshAddonInstallSettings();
            return { mode: addonInstallMode.value, consent: silentConsent.value, corrected: false, ...r };
        } catch (e) {
            addLog(t("addons.log.loadFailed", { error: e.message }), false);
            return { mode: addonInstallMode.value, consent: silentConsent.value, corrected: false };
        }
    }

    async function setAddonInstallMode(mode) {
        const r = await Api.post("/settings/addon-install", { mode });
        _applyAddonInstallSettings(r);
        return r;
    }

    async function setSilentConsent(ok) {
        const r = await Api.post("/settings/addon-install", { consent: !!ok });
        _applyAddonInstallSettings(r);
        return r;
    }

    async function loadAddons() {
        try {
            const r = await Api.get("/addons");
            addonsList.value = r.items || [];
            // só garante que a seleção atual ainda exista (espelho de loadScripts)
            if (selectedAddonId.value &&
                !addonsList.value.some(a => a.addon_id === selectedAddonId.value)) {
                selectedAddonId.value = null;
            }
        } catch (e) {
            addLog(t("addons.log.loadFailed", { error: e.message }), false);
        }
    }

    function closeAddonDetail() {
        selectedAddonId.value = null;
    }

    // Espelho de selectScript: card e menu lateral compartilham a ref.
    // docs/addons-ui-v2.md D12/F1: o slot de config é POR add-on — trocar
    // zera a captura (sem slot, nenhum botão de injeção aparece).
    function selectAddon(id) {
        selectedAddonId.value = id;
        addonCapture.value = null;
    }

    function _addonSummary(r) {
        return t("addons.summary.capture", {
            keys: Object.keys(r.keys || {}).length
                + Object.keys(r.sync_keys || {}).length,
            skipped: (r.skipped || []).length,
        });
    }

    async function captureAddon(addonId, profileId) {
        if (activity.value.running) return null;
        setActivity({
            running: true, phase: "addons", current: 0, total: 0,
            message: t("addons.log.captureMessage"),
        });
        try {
            const r = await Api.post("/addons/capture", {
                addon_id: addonId,
                profile_id: profileId || null,
            });
            addonCapture.value = r;
            const summary = _addonSummary(r);
            addLog(t("addons.log.captured", { summary }));
            pushToast(t("addons.toast.captured", { summary }), "success");
            await loadAddons();
            return r;
        } catch (e) {
            addLog(t("addons.log.captureFailed", { error: e.message }), false);
            pushToast(t("addons.toast.captureFailed", { error: e.message }), "danger");
            return null;
        } finally {
            setActivity({ running: false, phase: "", current: 0, total: 0, message: "" });
        }
    }

    function _downloadJson(payload, filename) {
        const blob = new Blob(
            [JSON.stringify(payload, null, 2) + "\n"],
            { type: "application/json" },
        );
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(url);
    }

    // `payload` = envelope a baixar (ex.: configSource da view, que cobre
    // tanto a captura da sessão quanto o JSON carregado de arquivo);
    // sem payload, usa a última captura da sessão.
    function downloadAddonEnvelope(payload) {
        const r = payload || addonCapture.value;
        if (!r) {
            pushToast(t("addons.toast.noConfigDownload"), "warning");
            return;
        }
        const d = new Date();
        const stamp = [
            d.getFullYear(),
            String(d.getMonth() + 1).padStart(2, "0"),
            String(d.getDate()).padStart(2, "0"),
        ].join("");
        _downloadJson(r, `pwm-addon-${stamp}.json`);
        addLog(t("addons.log.envelopeDownloaded", {
            file: `pwm-addon-${stamp}.json`,
        }));
    }

    async function applyAddons(addonId, targets, { sourceProfile, envelope, install } = {}) {
        if (!targets.length || activity.value.running) return null;
        setActivity({
            running: true, phase: "addons", current: 0, total: targets.length,
            message: t(install
                ? "addons.log.injectMessage"
                : "addons.log.applyMessage"),
        });
        try {
            const r = await Api.post("/addons/apply", {
                addon_id: addonId,
                source_profile: sourceProfile || null,
                envelope: envelope || null,
                install: !!install,
                targets,
            });
            const verb = t(install ? "addons.verb.inject" : "addons.verb.import");
            const bits = [t("scripts.summary.applied", { count: r.applied.length })];
            if (r.skipped.length) {
                bits.push(t("scripts.summary.skipped", { count: r.skipped.length }));
            }
            if (r.failed.length) {
                bits.push(t("scripts.summary.failed", { count: r.failed.length }));
            }
            const summary = bits.join("; ");
            addLog(t("addons.log.applied", { verb, summary }));
            r.failed.forEach(f => addLog(
                t("addons.log.failedItem", {
                    profile: f.profile_id, error: f.error,
                }), false,
            ));
            pushToast(
                t("addons.toast.applied", { verb, summary }),
                r.failed.length ? "warning" : r.skipped.length ? "info" : "success",
            );
            await loadAddons();
            return r;
        } catch (e) {
            addLog(t("addons.log.applyFailed", { error: e.message }), false);
            pushToast(t("addons.toast.applyFailed", { error: e.message }), "danger");
            return null;
        } finally {
            setActivity({ running: false, phase: "", current: 0, total: 0, message: "" });
        }
    }

    // docs/addons-ui-v2.md D6: seed de instalação (XPI do template + pref + store)
    async function installAddons(addonId, targets) {
        if (!targets.length || activity.value.running) return null;
        setActivity({
            running: true, phase: "addons", current: 0, total: targets.length,
            message: t("addons.log.installMessage"),
        });
        try {
            const r = await Api.post("/addons/install", {
                addon_id: addonId,
                targets,
            });
            const bits = [t("addons.summary.installed", { count: r.installed.length })];
            if (r.skipped.length) {
                bits.push(t("scripts.summary.skipped", { count: r.skipped.length }));
            }
            if (r.failed.length) {
                bits.push(t("scripts.summary.failed", { count: r.failed.length }));
            }
            const summary = bits.join("; ");
            addLog(t("addons.log.installed", { summary }));
            r.failed.forEach(f => addLog(
                t("addons.log.failedItem", {
                    profile: f.profile_id, error: f.error,
                }), false,
            ));
            pushToast(
                t("addons.toast.installed", { summary }),
                r.failed.length ? "warning" : r.skipped.length ? "info" : "success",
            );
            await loadAddons();
            return r;
        } catch (e) {
            addLog(t("addons.log.installFailed", { error: e.message }), false);
            pushToast(t("addons.toast.installFailed", { error: e.message }), "danger");
            return null;
        } finally {
            setActivity({ running: false, phase: "", current: 0, total: 0, message: "" });
        }
    }

    // ------------------------------------------------------ install D14
    // docs/addons-ui-v2.md §0.4: modo padrão (diálogo 1-a-1 no Gecko, com
    // prova em disco) × silencioso (policy temporária + status/cancel).

    function _resolvedInstall(pid, r) {
        const dlg = (r.dialog || []).find(x => x.profile_id === pid);
        if (dlg && dlg.installed) return true;
        const sil = (r.silent || []).find(x => x.profile_id === pid);
        if (sil && sil.installed) return true;
        const pd = (r.pending && r.pending.dialog) || {};
        const ps = (r.pending && r.pending.silent) || [];
        return !(pid in pd) && !ps.includes(pid);
    }

    async function _postTolerant(url, body) {
        try {
            return await Api.post(url, body);
        } catch {
            return null;
        }
    }

    // Fila de detecção: pergunta o backend a cada 2 s até prova em disco
    // (uuid no prefs do perfil fechado) ou timeout. loadAddons a cada giro
    // mantém os grupos/badges ao vivo.
    async function pollInstallStatus(addonId, profileIds, timeoutMs = 300000) {
        const deadline = Date.now() + timeoutMs;
        while (Date.now() < deadline) {
            await new Promise(s => setTimeout(s, 2000));
            const r = await _postTolerant("/addons/install-status", {
                addon_id: addonId,
            });
            if (!r) {
                addLog(t("addons.log.pollFailed"), false);
                return null;
            }
            await loadAddons();
            if (profileIds.every(pid => _resolvedInstall(pid, r))) return r;
        }
        return null;
    }

    // Modo padrão — fila guiada 1-a-1 (D14/Q3): lança 1 PWA, espera a
    // detecção (confirmado ⇒ instalado; fechou sem confirmar ⇒ cancela o
    // pendente), só então abre o próximo.
    async function runDialogInstall(addonId, profileIds) {
        if (!profileIds || !profileIds.length || activity.value.running) {
            return null;
        }
        const total = profileIds.length;
        let failures = 0;
        for (let i = 0; i < total; i++) {
            const pid = profileIds[i];
            setActivity({
                running: true, phase: "addons", current: i, total,
                message: t("addons.log.queueMessage", {
                    current: i + 1, total, profile: pid,
                }),
            });
            let r;
            try {
                r = await Api.post("/addons/install", {
                    addon_id: addonId,
                    targets: [pid],
                    mode: "dialog",
                });
            } catch (e) {
                addLog(t("addons.log.openFailed", {
                    profile: pid, error: e.message,
                }), false);
                pushToast(t("addons.toast.openFailed", {
                    profile: pid, error: e.message,
                }), "danger");
                failures++;
                continue;
            }
            if ((r.via || "").includes("start-url")) {
                const manual = r.via === "start-url";
                addLog(t(manual
                    ? "addons.log.openedManual"
                    : "addons.log.openedReserve", { profile: pid }));
                pushToast(t(manual
                    ? "addons.toast.openedManual"
                    : "addons.toast.openedReserve"), manual ? "warning" : "info");
            } else {
                addLog(t("addons.log.opened", { profile: pid }));
            }
            const ok = await pollInstallStatus(addonId, [pid]);
            if (!ok) {
                await _postTolerant("/addons/install-cancel", {
                    addon_id: addonId,
                    profile_id: pid,
                });
                addLog(t("addons.log.timeout", { profile: pid }), false);
                pushToast(t("addons.toast.timeout", { profile: pid }), "warning");
                failures++;
            } else {
                // resolvido ≠ sempre sucesso: fechou sem confirmar grava
                // `cancelled` no estado (prova em disco)
                const alegado = addonsList.value
                    .find(a => a.addon_id === addonId)
                    ?.profiles?.find(p => p.profile_id === pid);
                if (alegado && alegado.state === "cancelled") {
                    addLog(t("addons.log.cancelled", { profile: pid }), false);
                    pushToast(t("addons.toast.cancelled", { profile: pid }), "warning");
                    failures++;
                }
            }
            await loadAddons();
        }
        pushToast(
            failures
                ? t("addons.toast.queueDone", { failures, total })
                : t("addons.toast.queueSuccess", { total }),
            failures ? "warning" : "success",
        );
        setActivity({
            running: false, phase: "", current: 0, total: 0, message: "",
        });
        await loadAddons();
        return failures === 0;
    }

    // Modo silencioso (D14): entrada temporária na policy; a instalação
    // acontece quando cada PWA abrir. Status resolvido por polling leve.
    async function installAddonsSilent(addonId, targets) {
        try {
            const r = await Api.post("/addons/install", {
                addon_id: addonId,
                targets,
                mode: "silent",
            });
            const wordKey = {
                added: "addons.policy.added",
                "already-foreign": "addons.policy.alreadyForeign",
                "already-managed": "addons.policy.alreadyManaged",
            }[r.policy];
            const status = wordKey ? t(wordKey) : r.policy;
            addLog(t("addons.log.policyMessage", {
                status, addon: addonId, count: r.targets.length,
            }));
            pushToast(t("addons.toast.policy", {
                status, count: r.targets.length,
            }), "success");
            await loadAddons();
            return r;
        } catch (e) {
            addLog(t("addons.log.silentFailed", { error: e.message }), false);
            pushToast(t("addons.toast.silentFailed", { error: e.message }), "danger");
            return null;
        }
    }

    // Resolva pendentes na entrada da página (sem fila): se um perfil
    // instalou entre sessões, os grupos se atualizam com a prova.
    async function refreshInstallStatus(addonId) {
        const r = await _postTolerant("/addons/install-status", {
            addon_id: addonId,
        });
        if (r) {
            await loadAddons();
            if (r.policy_removed) {
                pushToast(t("addons.toast.policyRemoved"), "success");
            }
        }
        return r;
    }

    async function cancelPendingInstall(addonId, profileId) {
        const r = await _postTolerant("/addons/install-cancel", {
            addon_id: addonId,
            profile_id: profileId || null,
        });
        if (r) {
            addLog(t("addons.log.pendingCancelled", {
                cancelled: r.cancelled.length, done: r.done.length,
            }));
            pushToast(t("addons.toast.pendingCancelled"), "warning");
            await loadAddons();
        } else {
            pushToast(t("addons.toast.cancelFailed"), "danger");
        }
        return r;
    }

    // "Remover policy AMO" (docs/addons-ui-v2.md): tira SÓ a entrada
    // gerenciada da policy — add-on já instalado permanece instalado;
    // pendentes não instalados viram cancelled.
    async function removeAddonPolicy(addonId) {
        try {
            const r = await Api.post("/addons/policy-remove", {
                addon_id: addonId,
            });
            addLog(t("addons.log.policyRemoved", {
                addon: addonId,
                entry: t(r.policy_removed
                    ? "addons.policy.entryRemoved"
                    : "addons.policy.notOurs"),
                cancelled: r.cancelled.length,
                done: r.done.length,
            }), r.policy_removed);
            pushToast(
                t(r.policy_removed
                    ? "addons.toast.policyRemovedKeep"
                    : "addons.toast.policyNotOurs"),
                r.policy_removed ? "success" : "info",
            );
            await loadAddons();
            return r;
        } catch (e) {
            addLog(t("addons.log.policyRemoveFailed", { error: e.message }), false);
            pushToast(t("addons.toast.policyRemoveFailed", { error: e.message }), "danger");
            return null;
        }
    }

    // docs/addons-ui-v2.md D8: rollback de grupo 2 = desfazer o seed
    async function uninstallAddons(addonId, targets) {
        if (!targets.length || activity.value.running) return null;
        setActivity({
            running: true, phase: "addons", current: 0, total: targets.length,
            message: t("addons.log.uninstallMessage"),
        });
        try {
            const r = await Api.post("/addons/uninstall", {
                addon_id: addonId,
                targets,
            });
            addLog(t("addons.log.uninstalled", { count: r.restored.length }));
            r.failed.forEach(f => addLog(
                t("addons.log.failedItem", {
                    profile: f.profile_id, error: f.error,
                }), false,
            ));
            pushToast(
                t("addons.toast.uninstalled", { count: r.restored.length }),
                r.failed.length ? "warning" : "success",
            );
            await loadAddons();
            return r;
        } catch (e) {
            addLog(t("addons.log.uninstallFailed", { error: e.message }), false);
            pushToast(t("addons.toast.uninstallFailed", { error: e.message }), "danger");
            return null;
        } finally {
            setActivity({ running: false, phase: "", current: 0, total: 0, message: "" });
        }
    }

    async function verifyAddon(addonId, profileId) {
        try {
            const r = await Api.post("/addons/verify", {
                addon_id: addonId,
                profile_id: profileId,
            });
            addLog(t("addons.log.verified", {
                profile: profileId, state: r.state, keys: r.keys,
            }));
            pushToast(t("addons.toast.verify", { state: r.state }), "success");
            await loadAddons();
            return r;
        } catch (e) {
            addLog(t("addons.log.verifyFailed", {
                profile: profileId, error: e.message,
            }), false);
            pushToast(t("addons.toast.verifyFailed", { error: e.message }), "danger");
            await loadAddons();
            return null;
        }
    }

    async function rollbackAddon(addonId, profileId, ts) {
        try {
            const r = await Api.post("/addons/rollback", {
                addon_id: addonId,
                profile_id: profileId,
                ts: ts || null,
            });
            addLog(t("addons.log.rollback", {
                profile: profileId, count: r.restored_files,
            }));
            pushToast(t("addons.toast.rollback", {
                count: r.restored_files,
            }), "success");
            await loadAddons();
            return r;
        } catch (e) {
            addLog(t("addons.log.rollbackFailed", {
                profile: profileId, error: e.message,
            }), false);
            pushToast(t("addons.toast.rollbackFailed", { error: e.message }), "danger");
            await loadAddons();
            return null;
        }
    }

    return {
        personas, sites, activePersonaId, lockOnLogout,
        loaded, error, log, pending, resultante, mainTab, personaPage,
        configPage, runtimeProfiles, syncEvents, runtimeProfilesLoading,
        backups, backupsLoading,
        currentMode, editingPersonaId,
        activity, toasts, reconcilePending, firefoxpwaOk,
        sortedPersonas, realPersonas, allPersona, unassignedPersona,
        activePersona, editingPersona, sitesForActivePersona,
        scripts, sortedScripts, selectedScriptId, scriptStatus, scriptRun,
        addonsList, sortedAddons, addonCapture, selectedAddonId,
        addonInstallMode, silentConsent, addonManagedPolicies,
        syncAddonInstallMode, refreshAddonInstallSettings,
        setAddonInstallMode, setSilentConsent,
        load, addLog, clearLog, togglePersona, createPersona, renamePersona, deletePersona,
        reset,
        exportPersonas, importPersonas,
        enterEditMode, exitEditMode, savePersonaSites,
        setLockOnLogout, selectPersona, selectEstadoAtual,
        selectPersonaCatalog, selectConfigPage,
        loadRuntimeProfiles, extractRuntimeProfile,
        dismissSyncEvent, reinstallSyncEvent,
        loadBackups, restoreBackup, deleteBackup, deleteOldBackups,
        retryPending, closePending,
        runApply, runLock, syncSites, pushToast, loadResultante,
        loadScripts, loadScriptStatus, selectScript, closeScriptDetail,
        applyScript, removeScript,
        createScript, updateScript, deleteScript, exportScripts, importScripts,
        loadAddons, selectAddon, closeAddonDetail, captureAddon, applyAddons,
        installAddons, uninstallAddons,
        runDialogInstall, installAddonsSilent, refreshInstallStatus,
        removeAddonPolicy,
        cancelPendingInstall, pollInstallStatus,
        verifyAddon,
        rollbackAddon, downloadAddonEnvelope,
    };
});
