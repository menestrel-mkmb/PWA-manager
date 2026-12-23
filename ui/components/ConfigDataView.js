// Configuração → Importar/Exportar: backups portáteis de personas e scripts.
import { ref } from "vue";
import { useDashboardStore } from "../stores/dashboard.js";
import { useDialogStore } from "../stores/dialog.js";
import { t } from "../lib/i18n.js";

export default {
    name: "ConfigDataView",
    setup() {
        const store = useDashboardStore();
        const dialog = useDialogStore();
        const personasInput = ref(null);
        const scriptsInput = ref(null);

        function pickPersonas() {
            if (store.activity.running) return;
            personasInput.value?.click();
        }

        function pickScripts() {
            if (store.activity.running) return;
            scriptsInput.value?.click();
        }

        async function onPersonasFile(ev) {
            const input = ev.target;
            const file = input.files?.[0];
            if (!file) return;
            try {
                const payload = JSON.parse(await file.text());
                await store.importPersonas(payload);
            } catch (err) {
                await dialog.alert(
                    t("personas.importInvalid", { error: err.message }),
                    { title: t("personas.importDialogTitle") },
                );
            } finally {
                input.value = "";
            }
        }

        async function onScriptsFile(ev) {
            const input = ev.target;
            const file = input.files?.[0];
            input.value = "";
            if (!file) return;
            let text;
            try {
                text = await file.text();
            } catch {
                await dialog.alert(t("scripts.readFailed"));
                return;
            }
            let data;
            try {
                data = JSON.parse(text);
            } catch {
                await dialog.alert(t("scripts.invalidJson"));
                return;
            }
            if (!data || !Array.isArray(data.scripts)) {
                await dialog.alert(t("scripts.invalidExport"));
                return;
            }
            const ok = await dialog.confirm(
                t("scripts.importConfirm", { count: data.scripts.length }),
            );
            if (!ok) return;
            await store.importScripts(data);
        }

        return {
            store, personasInput, scriptsInput,
            pickPersonas, pickScripts, onPersonasFile, onScriptsFile, t,
        };
    },
    template: `
      <div class="p-3 overflow-auto" style="height:100%;">
        <div class="mx-auto" style="max-width:760px;">
          <h5 class="mb-3">
            <i class="bi bi-box-seam me-2"></i>{{ t("data.title") }}
          </h5>

          <div class="card shadow-sm mb-3">
            <div class="card-body">
              <h6 class="card-title">
                <i class="bi bi-people me-1"></i>{{ t("nav.personas") }}
              </h6>
              <p class="small text-secondary mb-2">{{ t("data.personasHelp") }}</p>
              <div class="d-flex flex-wrap gap-2">
                <button type="button" class="btn btn-sm btn-outline-success"
                        :disabled="store.activity.running"
                        @click="store.exportPersonas(false)">
                  <i class="bi bi-upload me-1"></i>{{ t("data.personasExportOnly") }}
                </button>
                <button type="button" class="btn btn-sm btn-outline-success"
                        :disabled="store.activity.running"
                        @click="store.exportPersonas(true)">
                  <i class="bi bi-upload me-1"></i>{{ t("data.personasExportFull") }}
                </button>
                <button type="button" class="btn btn-sm btn-outline-primary"
                        :disabled="store.activity.running"
                        :title="t('personas.importTitle')"
                        @click="pickPersonas">
                  <i class="bi bi-download me-1"></i>{{ t("data.personasImport") }}
                </button>
              </div>
              <input ref="personasInput" type="file"
                     accept="application/json,.json"
                     style="display: none" @change="onPersonasFile" />
            </div>
          </div>

          <div class="card shadow-sm mb-3">
            <div class="card-body">
              <h6 class="card-title">
                <i class="bi bi-code-square me-1"></i>{{ t("nav.scripts") }}
              </h6>
              <p class="small text-secondary mb-2">{{ t("data.scriptsHelp") }}</p>
              <div class="d-flex flex-wrap gap-2">
                <button type="button" class="btn btn-sm btn-outline-success"
                        :disabled="store.activity.running"
                        @click="store.exportScripts()">
                  <i class="bi bi-upload me-1"></i>{{ t("data.scriptsExport") }}
                </button>
                <button type="button" class="btn btn-sm btn-outline-primary"
                        :disabled="store.activity.running"
                        @click="pickScripts">
                  <i class="bi bi-download me-1"></i>{{ t("data.scriptsImport") }}
                </button>
              </div>
              <input ref="scriptsInput" type="file"
                     accept="application/json,.json"
                     style="display: none" @change="onScriptsFile" />
            </div>
          </div>
        </div>
      </div>
    `,
};
