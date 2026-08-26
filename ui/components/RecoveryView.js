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
    pending_decrypt: "⏳ Ciclo interrompido (dir + .aes)",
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

        // Ações contextuais por tipo — tudo explícito, nada automático.
        // pending_decrypt/complete usa a CHAVE DA SESSÃO no servidor
        // (usuário já está desbloqueado): nenhuma senha é pedida aqui.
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
                        { action: "relink", label: "🔗 Relinkar pasta", cls: "" },
                        { action: "restore_archive", label: "♻️ Restaurar .aes do backup", cls: "secondary" },
                        { action: "forget", label: "🗑️ Esquecer persona", cls: "secondary" },
                    ];
                case "config_drift":
                    return [
                        { action: "regenerate", label: "♻️ Regenerar do DB", cls: "" },
                        { action: "restore_snapshot", label: "↩️ Restaurar snapshot", cls: "secondary" },
                    ];
                case "pending_decrypt":
                    return [
                        { action: "complete", label: "✅ Concluir ciclo", cls: "" },
                        { action: "discard", label: "🗑️ Descartar pasta parcial", cls: "secondary" },
                    ];
                default:
                    return []; // external_install: resolução chega na Fase 6+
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
            await postResolve({
                type: anomaly.type,
                entity_id: anomaly.entity_id,
                action,
                target,
            });
        }

        async function globalRestoreSnapshot() {
            busyId.value = "__global__";
            try {
                await Api.post("/recovery/resolve", {
                    type: "config_drift",
                    entity_id: "__global_reset__",
                    action: "restore_snapshot",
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
            dashboard.load(); // pré-carrega dados p/ dashboard
            auth.state = "dashboard";
        }

        return {
            auth, manifest, resolvedIds, busyId, loadError,
            hasUnresolved, actionsFor, resolve, finishRecovery,
            globalRestoreSnapshot,
            typeLabel: type => TYPE_LABELS[type] || type,
        };
    },
    template: `
      <div class="flow-container">
        <h2>⚠️ Recuperação necessária</h2>
        <p>Inconsistências detectadas entre DB, config e filesystem.
           Tudo é explícito: escolha a resolução de cada item.</p>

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

        <!-- Escape global: sempre disponível, independe de drift detectado -->
        <article style="margin-top: 1.5rem;">
          <h4>Estado global</h4>
          <p><small>Restaura o config vivo para o último snapshot gerado
             (config.complete.json), sem tocar em personas.</small></p>
          <button class="outline" :disabled="busyId === '__global__'"
                  @click="globalRestoreSnapshot">
            ↩️ Restaurar config.complete.json para o vivo
          </button>
        </article>

        <button @click="finishRecovery" :disabled="hasUnresolved" class="primary"
                style="margin-top: 1rem;">
          ✅ Concluir recuperação
        </button>
      </div>
    `,
};
