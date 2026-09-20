// Estado do dashboard: personas, sites, install-mode, edit-mode e log
import { defineStore } from "pinia";
import { computed, ref } from "vue";
import { Api, onLog } from "../lib/api.js";

export const useDashboardStore = defineStore("dashboard", () => {
    const personas = ref([]);
    const sites = ref([]);
    const activePersonaId = ref(null);
    const installMode = ref(false);
    const loaded = ref(false);
    const error = ref("");
    const pending = ref([]);

    // 3-mode state machine: runtime | edit | install
    const currentMode = ref("runtime");
    const editingPersonaId = ref(null);

    // Log
    const log = ref([]);
    onLog(entry => {
        log.value.unshift(entry);
        if (log.value.length > 50) log.value.pop();
    });
    function addLog(message) {
        log.value.unshift({
            time: new Date().toLocaleTimeString(),
            method: "SYS",
            path: "",
            status: "",
            ok: true,
            message,
        });
        if (log.value.length > 50) log.value.pop();
    }

    // Resumo legível do relatório de apply_state (Fase 8/F8-D3)
    function reportSummary(report, prefix) {
        const bits = [];
        if (report.locked?.length) bits.push(`${report.locked.length} criptografado(s)`);
        if (report.unlocked?.length) bits.push(`${report.unlocked.length} restaurado(s)`);
        if (report.hidden?.length) bits.push(`${report.hidden.length} oculto(s) do menu`);
        if (report.shown?.length) bits.push(`${report.shown.length} exibido(s)`);
        if (report.pending?.length) {
            const nomes = report.pending.map(p => p.label || p.id).join(", ");
            bits.push(`${report.pending.length} pendente(s) — feche: ${nomes}`);
        }
        if (report.failed?.length) bits.push(`${report.failed.length} falha(s)`);
        const tail = bits.length ? " [" + bits.join("; ") + "]" : " [nada a fazer]";
        return prefix + tail;
    }

    // Computed
    const sortedPersonas = computed(() =>
        [...personas.value].sort((a, b) => a.name.localeCompare(b.name))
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

    const sortedSitesForEdit = computed(() => {
        if (!editingPersona.value) return [];
        const assigned = new Set(editingPersona.value.site_ids || []);
        const selected = sites.value
            .filter(s => assigned.has(s.app_id))
            .sort((a, b) => (a.name || "").localeCompare(b.name || ""));
        const unselected = sites.value
            .filter(s => !assigned.has(s.app_id))
            .sort((a, b) => (a.name || "").localeCompare(b.name || ""));
        return [...selected, ...unselected];
    });

    // Actions
    async function load() {
        error.value = "";
        try {
            const [p, s, im, pend] = await Promise.all([
                Api.get("/personas"),
                Api.get("/sites"),
                Api.get("/settings/install-mode"),
                Api.get("/actions/pending").catch(() => ({ items: [] })),
            ]);
            personas.value = p;
            sites.value = s;
            installMode.value = im.enabled;
            pending.value = pend.items || [];
            if (im.enabled) {
                currentMode.value = "install";
            } else if (currentMode.value === "install") {
                currentMode.value = "runtime";
            }

            if (!p.some(x => x.id === activePersonaId.value)) {
                activePersonaId.value = p.length ? p[0].id : null;
            }
            loaded.value = true;
            addLog("Dados carregados com sucesso.");
        } catch (e) {
            error.value = e.message;
        }
    }

    async function togglePersona(personaId) {
        if (currentMode.value !== "runtime") {
            addLog("Saia do modo de edição antes de alternar personas.");
            return;
        }
        const p = personas.value.find(x => x.id === personaId);
        if (!p) return;
        const prev = p.enabled;
        try {
            const resp = await Api.post(`/personas/${personaId}/toggle`);
            p.enabled = !prev;
            pending.value = resp.pending || [];
            addLog(reportSummary(resp, `Persona '${p.name}' ${p.enabled ? "ATIVADA" : "DESATIVADA"}.`));
        } catch (e) {
            p.enabled = prev;
            addLog(`Falha ao alternar persona: ${e.message}`);
        }
    }

    async function createPersona(name) {
        if (!name?.trim()) return;
        try {
            const newP = await Api.post("/personas", { name: name.trim() });
            personas.value.push(newP);
            activePersonaId.value = newP.id;
            addLog(`Persona '${name.trim()}' criada.`);
        } catch (e) {
            addLog(`Falha ao criar persona: ${e.message}`);
        }
    }

    async function renamePersona(id, newName) {
        if (!newName?.trim()) return;
        if (id === 'all') { addLog("A persona 'All' não pode ser renomeada."); return; }
        try {
            await Api.post(`/personas/${id}/rename`, { name: newName.trim() });
            const p = personas.value.find(x => x.id === id);
            if (p) {
                p.name = newName.trim();
                addLog(`Persona renomeada para '${newName.trim()}'.`);
            }
        } catch (e) {
            addLog(`Falha ao renomear: ${e.message}`);
        }
    }

    async function deletePersona(id) {
        const p = personas.value.find(x => x.id === id);
        if (!p) return;
        if (id === 'all') { addLog("A persona 'All' não pode ser excluída."); return; }
        if (!confirm(`Excluir persona '${p.name}'? Esta ação não pode ser desfeita.`)) return;
        try {
            await Api.post(`/personas/${id}/delete`);
            personas.value = personas.value.filter(x => x.id !== id);
            if (activePersonaId.value === id) activePersonaId.value = personas.value[0]?.id || null;
            if (editingPersonaId.value === id) exitEditMode();
            addLog(`Persona '${p.name}' excluída.`);
        } catch (e) {
            addLog(`Falha ao excluir: ${e.message}`);
        }
    }

    function enterEditMode(personaId) {
        const p = personas.value.find(x => x.id === personaId);
        if (!p) return;
        if (personaId === 'all') { addLog("A persona 'All' não pode ser editada."); return; }
        if (p.enabled) {
            addLog(`Desative a persona '${p.name}' antes de editar.`);
            return;
        }
        currentMode.value = "edit";
        editingPersonaId.value = personaId;
        activePersonaId.value = personaId;
        addLog(`Editando persona '${p.name}'...`);
    }

    async function exitEditMode() {
        currentMode.value = "runtime";
        editingPersonaId.value = null;
        addLog("Modo de edição encerrado.");
        await load();
    }

    async function savePersonaSites(personaId, siteIds) {
        try {
            const resp = await Api.post(`/personas/${personaId}/sites`, { site_ids: siteIds });
            const p = personas.value.find(x => x.id === personaId);
            if (p) p.site_ids = siteIds;
            pending.value = resp.pending || [];
            addLog(reportSummary(resp, `${siteIds.length} sites salvos na persona.`));
            await exitEditMode();
        } catch (e) {
            addLog(`Falha ao salvar sites: ${e.message}`);
        }
    }

    async function setInstallMode(enabled) {
        if (currentMode.value === "edit") {
            addLog("Saia do modo de edição antes de entrar no modo instalação.");
            return;
        }
        const resp = await Api.post("/settings/install-mode", { enabled });
        installMode.value = resp.enabled;
        currentMode.value = resp.enabled ? "install" : "runtime";
        addLog(resp.enabled
            ? "Modo instalação ATIVADO. Todas as personas habilitadas temporariamente."
            : "Modo instalação DESATIVADO. Estado anterior restaurado.");
        await load();
    }

    function selectPersona(id) {
        activePersonaId.value = id;
    }

    async function retryPending() {
        try {
            const r = await Api.post("/actions/retry");
            const n = (r.locked?.length || 0) + (r.hidden?.length || 0);
            addLog(n
                ? `Retry: ${n} ação(ões) aplicada(s).`
                : "Retry: nada a fazer (ainda em uso?).");
            await load();
        } catch (e) {
            addLog(`Falha no retry: ${e.message}`);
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
            const estado = r.closed ? "encerrado" : "ainda aberto";
            addLog(
                `${force ? "Forçar fechar" : "Fechar"} '${nome}': ${estado}` +
                (n ? `, ${n} ação(ões) aplicada(s).` : ".")
            );
            pending.value = r.pending || [];
            return r;
        } catch (e) {
            addLog(`Falha ao fechar '${nome}': ${e.message}`);
            return null;
        }
    }

    return {
        personas, sites, activePersonaId, installMode, loaded, error, log, pending,
        currentMode, editingPersonaId,
        sortedPersonas, activePersona, editingPersona, sitesForActivePersona, sortedSitesForEdit,
        load, addLog, togglePersona, createPersona, renamePersona, deletePersona,
        enterEditMode, exitEditMode, savePersonaSites,
        setInstallMode, selectPersona, retryPending, closePending,
    };
});
