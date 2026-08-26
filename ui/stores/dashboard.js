// Estado do dashboard: personas, sites, install-mode e log de ações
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

    const log = ref([]);
    onLog(entry => {
        log.value.unshift(entry);
        if (log.value.length > 30) log.value.pop();
    });

    const sitesForActivePersona = computed(() => {
        if (!activePersonaId.value) return sites.value;
        return sites.value.filter(s => s.persona_id === activePersonaId.value);
    });

    async function load() {
        error.value = "";
        try {
            const [p, s, im] = await Promise.all([
                Api.get("/personas"),
                Api.get("/sites"),
                Api.get("/settings/install-mode"),
            ]);
            personas.value = p;
            sites.value = s;
            installMode.value = im.enabled;

            // persona ativa deve existir na lista recém-carregada
            if (!p.some(x => x.id === activePersonaId.value)) {
                activePersonaId.value = p.length ? p[0].id : null;
            }
            loaded.value = true;
        } catch (e) {
            error.value = e.message;
        }
    }

    async function togglePersona(personaId) {
        await Api.post(`/personas/${personaId}/toggle`);
        const p = personas.value.find(x => x.id === personaId);
        if (p) p.enabled = !p.enabled;
    }

    async function setInstallMode(enabled) {
        const resp = await Api.post("/settings/install-mode", { enabled });
        installMode.value = resp.enabled; // feedback com estado REAL do servidor
    }

    function selectPersona(id) {
        activePersonaId.value = id;
    }

    return {
        personas, sites, activePersonaId, installMode, loaded, error, log,
        sitesForActivePersona,
        load, togglePersona, setInstallMode, selectPersona,
    };
});
