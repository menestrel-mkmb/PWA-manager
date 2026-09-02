// Resolução guiada de anomalias
import { computed, onMounted, ref } from "vue";
import { Api } from "../lib/api.js";
import { useAuthStore } from "../stores/auth.js";
import { useDashboardStore } from "../stores/dashboard.js";

const TYPE_LABELS = {
    unmanaged_decrypted: "Perfil descriptografado não gerenciado",
    orphan_archive: "Arquivo .aes órfão",
    external_install: "Instalação externa detectada",
    missing_profile: "Perfil faltante",
    config_drift: "Configuração dessincronizada",
    pending_decrypt: "Ciclo interrompido (dir + .aes)",
    stale_site: "Site removido do Firefox PWA",
};

export default {
    name: "RecoveryView",
    setup() {
        const auth = useAuthStore();
        const dashboard = useDashboardStore();
        const manifest = ref({ anomalies: [] });
        const resolvedIds = ref(new Set());
        const busyId = ref("");
        const loadError = ref("");

        async function loadManifest() {
            try { manifest.value = await Api.get("/recovery/manifest"); }
            catch (e) { loadError.value = e.message; }
        }

        onMounted(loadManifest);

        const hasUnresolved = computed(() =>
            manifest.value.anomalies.some(a => !resolvedIds.value.has(a.entity_id))
        );

        function actionsFor(anomaly) {
            switch (anomaly.type) {
                case "unmanaged_decrypted":
                    return [
                        { action: "import", label: "Importar como Persona", cls: "primary" },
                        { action: "archive", label: "Criptografar e arquivar", cls: "outline-secondary" },
                    ];
                case "orphan_archive":
                    return [
                        { action: "archive", label: "Mover para backups", cls: "outline-secondary" },
                    ];
                case "missing_profile":
                    return [
                        { action: "relink", label: "Relinkar pasta", cls: "primary" },
                        { action: "restore_archive", label: "Restaurar .aes do backup", cls: "outline-secondary" },
                        { action: "forget", label: "Esquecer persona", cls: "outline-danger" },
                    ];
                case "config_drift":
                    return [
                        { action: "regenerate", label: "Regenerar do DB", cls: "primary" },
                        { action: "restore_snapshot", label: "Restaurar snapshot", cls: "outline-secondary" },
                    ];
                case "pending_decrypt":
                    return [
                        { action: "complete", label: "Concluir ciclo", cls: "primary" },
                        { action: "discard", label: "Descartar pasta parcial", cls: "outline-danger" },
                    ];
                case "stale_site":
                    return [
                        { action: "forget", label: "Remover do DB", cls: "outline-danger" },
                    ];
                default:
                    return [];
            }
        }

        async function postResolve(payload) {
            busyId.value = payload.entity_id;
            try {
                await Api.post("/recovery/resolve", payload);
                resolvedIds.value.add(payload.entity_id);
                return true;
            } catch (e) {
                alert(`Falha ao resolver: ${e.message}`);
                return false;
            } finally {
                busyId.value = "";
            }
        }

        async function resolve(anomaly, action) {
            let target;
            if (anomaly.type === "missing_profile" && action === "relink") {
                target = window.prompt("Nome ATUAL da pasta dentro de profiles/:");
                if (!target) return;
            }
            await postResolve({ type: anomaly.type, entity_id: anomaly.entity_id, action, target });
        }

        async function globalRestoreSnapshot() {
            busyId.value = "__global__";
            try {
                await Api.post("/recovery/resolve", {
                    type: "config_drift", entity_id: "__global_reset__", action: "restore_snapshot",
                });
                await loadManifest();
            } catch (e) {
                alert(`Falha ao restaurar snapshot: ${e.message}`);
            }
            busyId.value = "";
        }

        async function finishRecovery() {
            const result = await Api.post("/recovery/finalize");
            if (result.requires_auth) {
                resolvedIds.value = new Set();
                await loadManifest();
                return;
            }
            dashboard.load();
            auth.state = "dashboard";
        }

        return {
            auth, manifest, resolvedIds, busyId, loadError,
            hasUnresolved, actionsFor, resolve, finishRecovery, globalRestoreSnapshot,
            typeLabel: t => TYPE_LABELS[t] || t,
        };
    },
    template: `
      <div class="d-flex align-items-center justify-content-center" style="height:100vh;">
        <div class="card shadow" style="width:100%; max-width:600px; max-height:90vh; overflow-y:auto;">
          <div class="card-body p-4">
            <h4 class="card-title mb-3">
              <i class="bi bi-exclamation-triangle text-warning me-2"></i>Recuperação necessária
            </h4>
            <p class="text-secondary small">
              Inconsistências detectadas entre DB, config e filesystem.
              Escolha a resolução de cada item.
            </p>

            <div v-if="loadError" class="alert alert-danger py-2">{{ loadError }}</div>

            <div v-for="a in manifest.anomalies" :key="a.type + a.entity_id"
                 class="card mb-3" :class="resolvedIds.has(a.entity_id) ? 'border-success' : 'border-warning'">
              <div class="card-body py-2 px-3">
                <h6 class="card-title mb-1">{{ typeLabel(a.type) }}</h6>
                <p class="mb-1"><small class="text-secondary">Entidade:</small> {{ a.entity_id }}</p>
                <pre class="small bg-dark text-light p-2 rounded mb-2"
                     style="white-space:pre-wrap; word-break:break-all; font-size:0.72rem;">{{ JSON.stringify(a.details) }}</pre>

                <div v-if="!resolvedIds.has(a.entity_id)" class="d-flex flex-wrap gap-2">
                  <button v-for="act in actionsFor(a)" :key="act.action"
                          class="btn btn-sm" :class="'btn-' + act.cls"
                          :disabled="busyId === a.entity_id"
                          @click="resolve(a, act.action)">
                    {{ act.label }}
                  </button>
                  <span v-if="!actionsFor(a).length" class="text-secondary small">Sem ação nesta fase</span>
                </div>
                <p v-else class="text-success small mb-0">Resolvido</p>
              </div>
            </div>

            <div v-if="!manifest.anomalies?.length && !loadError" class="alert alert-success">
              Nenhuma anomalia detectada.
            </div>

            <div class="card border-secondary mt-3">
              <div class="card-body py-2 px-3">
                <h6 class="mb-1">Estado global</h6>
                <p class="text-secondary small mb-2">
                  Restaura o config vivo para o último snapshot, sem tocar em personas.
                </p>
                <button class="btn btn-sm btn-outline-secondary"
                        :disabled="busyId === '__global__'" @click="globalRestoreSnapshot">
                  Restaurar config para o vivo
                </button>
              </div>
            </div>

            <button @click="finishRecovery" class="btn btn-primary w-100 mt-3"
                    :disabled="hasUnresolved">
              Concluir recuperação
            </button>
          </div>
        </div>
      </div>
    `,
};
