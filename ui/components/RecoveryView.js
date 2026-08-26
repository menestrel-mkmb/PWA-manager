// Resolução guiada de anomalias (consome /api/recovery/*)
import { computed, onMounted, ref } from "vue";
import { Api } from "../lib/api.js";
import { useAuthStore } from "../stores/auth.js";
import { useDashboardStore } from "../stores/dashboard.js";

const TYPE_LABELS = {
    unmanaged_decrypted: "📂 Perfil descriptografado não gerenciado",
    orphan_archive: "🗄️ Arquivo .aes órfão",
    external_install: "🌐 Instalação externa detectada",
    missing_profile: "❌ Perfil faltante",
    config_drift: "⚙️ Configuração dessincronizada",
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
            try {
                manifest.value = await Api.get("/recovery/manifest");
            } catch (e) {
                loadError.value = e.message;
            }
        }

        onMounted(loadManifest);

        const hasUnresolved = computed(() =>
            manifest.value.anomalies.some(a => !resolvedIds.value.has(a.entity_id))
        );

        // Ações contextuais por tipo (o que existe implementado no adapter)
        function actionsFor(anomaly) {
            switch (anomaly.type) {
                case "unmanaged_decrypted":
                    return [
                        { action: "import", label: "⬇️ Importar como Persona", cls: "" },
                        { action: "archive", label: "🔒 Criptografar e arquivar", cls: "secondary" },
                    ];
                case "orphan_archive":
                    return [
                        { action: "archive", label: "📦 Mover para backups", cls: "secondary" },
                    ];
                case "missing_profile":
                    return [
                        { action: "forget", label: "🗑️ Esquecer persona", cls: "secondary" },
                    ];
                case "config_drift":
                    return [
                        { action: "regenerate", label: "♻️ Regenerar config", cls: "secondary" },
                    ];
                default:
                    return []; // external_install: resolução chega na Fase 5
            }
        }

        async function resolve(anomaly, action) {
            busyId.value = anomaly.entity_id;
            try {
                await Api.post("/recovery/resolve", {
                    type: anomaly.type,
                    entity_id: anomaly.entity_id,
                    action,
                });
                resolvedIds.value.add(anomaly.entity_id);
            } catch (e) {
                alert(`Falha ao resolver: ${e.message}`);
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
            dashboard.load(); // pré-carrega dados p/ dashboard
            auth.state = "dashboard";
        }

        return {
            auth, manifest, resolvedIds, busyId, loadError,
            hasUnresolved, actionsFor, resolve, finishRecovery,
            typeLabel: type => TYPE_LABELS[type] || type, // exposto p/ template
        };
    },
    template: `
      <div class="flow-container">
        <h2>⚠️ Recuperação necessária</h2>
        <p>Inconsistências detectadas entre DB, config e filesystem.
           Resolva cada item para continuar.</p>

        <article v-if="loadError" style="border-color: var(--pico-danger);">
          {{ loadError }}
        </article>

        <div v-for="a in manifest.anomalies" :key="a.type + a.entity_id"
             class="anomaly-card"
             :class="{ resolved: resolvedIds.has(a.entity_id) }">
          <h4>{{ typeLabel(a.type) }}</h4>
          <p><strong>Entidade:</strong> {{ a.entity_id }}</p>
          <pre class="details">{{ JSON.stringify(a.details) }}</pre>

          <div v-if="!resolvedIds.has(a.entity_id)" class="actions">
            <button v-for="act in actionsFor(a)" :key="act.action"
                    :class="act.cls"
                    :disabled="busyId === a.entity_id"
                    @click="resolve(a, act.action)">
              {{ act.label }}
            </button>
            <span v-if="!actionsFor(a).length" class="outline">Sem ação nesta fase</span>
          </div>
          <p v-else><small>✅ Resolvido</small></p>
        </div>

        <article v-if="!manifest.anomalies?.length && !loadError">
          <p>Nenhuma anomalia. 🎉</p>
        </article>

        <button @click="finishRecovery" :disabled="hasUnresolved" class="primary">
          ✅ Concluir recuperação
        </button>
      </div>
    `,
};
