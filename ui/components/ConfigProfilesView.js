// Configuração → Perfis: perfis reais do runtime firefoxpwa, extração de um
// PWA para um perfil dedicado (sem cópia de dados; mesmo app_id) e histórico
// recente de adições/remoções detectadas no runtime (dispensar/reinstalar).
import { computed, onMounted, ref } from "vue";
import { useDashboardStore } from "../stores/dashboard.js";
import { useDialogStore } from "../stores/dialog.js";
import { t } from "../lib/i18n.js";

export default {
    name: "ConfigProfilesView",
    setup() {
        const store = useDashboardStore();
        const dialog = useDialogStore();
        const busy = ref(false);
        const profiles = computed(() => store.runtimeProfiles || []);
        const events = computed(() => store.syncEvents || []);

        function canExtract(profile) {
            return !!profile && (profile.is_default || profile.shared);
        }

        async function extractSite(profile, site) {
            if (busy.value) return;
            const name = await dialog.prompt(
                t("profiles.namePrompt", { site: site.name }),
                {
                    title: t("profiles.extractTitle"),
                    value: site.name || "",
                    placeholder: t("profiles.namePlaceholder"),
                },
            );
            if (name === null || !String(name).trim()) return;
            const message = profile.shared
                ? t("profiles.confirmShared", {
                    site: site.name, profile: profile.name,
                    count: profile.site_count,
                })
                : t("profiles.confirmDedicated", { site: site.name });
            const ok = await dialog.confirm(message, {
                label: t("profiles.extractConfirm"),
            });
            if (!ok) return;
            busy.value = true;
            try {
                await store.extractRuntimeProfile(
                    site.app_id, String(name).trim(),
                );
            } finally {
                busy.value = false;
            }
        }

        async function dismissEvent(ev) {
            await store.dismissSyncEvent(ev.id);
        }

        async function reinstallEvent(ev) {
            const ok = await dialog.confirm(
                t("profiles.reinstallConfirm", {
                    name: ev.name || ev.app_id,
                    profile: ev.profile_id || "",
                }),
                { label: t("profiles.reinstallLabel") },
            );
            if (!ok) return;
            await store.reinstallSyncEvent(ev.id);
        }

        function eventLabel(ev) {
            return ev.kind === "removed"
                ? t("profiles.eventRemoved")
                : t("profiles.eventAdded");
        }

        function eventBadgeClass(ev) {
            return ev.kind === "removed" ? "bg-danger" : "bg-success";
        }

        onMounted(() => store.loadRuntimeProfiles());

        return {
            store, busy, profiles, events, canExtract,
            extractSite, dismissEvent, reinstallEvent,
            eventLabel, eventBadgeClass, t,
        };
    },
    template: `
      <div class="p-3 overflow-auto" style="height:100%;">
        <div class="mx-auto" style="max-width:900px;">
          <h5 class="mb-1"><i class="bi bi-person-badge me-2"></i>{{ t("profiles.title") }}</h5>
          <p class="small text-secondary">{{ t("profiles.description") }}</p>

          <div v-if="store.runtimeProfilesLoading" class="text-secondary py-4 text-center">
            {{ t("profiles.loading") }}
          </div>

          <template v-else>
            <p v-if="!profiles.length" class="text-secondary py-3">
              {{ t("profiles.empty") }}
            </p>

            <div v-for="p in profiles" :key="p.profile_id"
                 class="card shadow-sm mb-3">
              <div class="card-header d-flex align-items-center gap-2 flex-wrap">
                <i class="bi bi-person-badge"></i>
                <h6 class="mb-0">{{ p.name }}</h6>
                <span v-if="p.is_default" class="badge bg-primary">
                  {{ t("profiles.defaultBadge") }}
                </span>
                <span v-if="p.shared" class="badge bg-warning text-dark">
                  {{ t("profiles.sharedBadge", { count: p.site_count }) }}
                </span>
                <span v-else class="badge bg-secondary">
                  {{ t("profiles.siteCount", { count: p.site_count }) }}
                </span>
                <code class="small text-secondary ms-auto">{{ p.profile_id }}</code>
              </div>
              <div class="card-body p-2">
                <p v-if="!p.sites.length"
                   class="small text-secondary mb-0 px-2 py-1">
                  {{ t("profiles.emptyProfile") }}
                </p>
                <div v-for="s in p.sites" :key="s.app_id" class="app-row"
                     :title="s.url">
                  <span class="app-name">{{ s.name }}</span>
                  <code class="small text-secondary">{{ s.app_id }}</code>
                  <button v-if="canExtract(p)" type="button"
                          class="btn btn-sm btn-outline-primary ms-auto"
                          :disabled="busy"
                          @click="extractSite(p, s)">
                    <i class="bi bi-box-arrow-up-right me-1"></i>
                    {{ t("profiles.extract") }}
                  </button>
                </div>
              </div>
            </div>

            <h6 class="small text-uppercase text-secondary mt-4">
              <i class="bi bi-clock-history me-1"></i>{{ t("profiles.historyTitle") }}
            </h6>
            <p v-if="!events.length" class="small text-secondary">
              {{ t("profiles.historyEmpty") }}
            </p>
            <div v-if="events.length" class="card shadow-sm">
              <div v-for="ev in events" :key="ev.id" class="app-row">
                <span class="badge" :class="eventBadgeClass(ev)">
                  {{ eventLabel(ev) }}
                </span>
                <span class="app-name">{{ ev.name || ev.app_id }}</span>
                <span v-if="ev.resolved" class="badge bg-info text-dark">
                  {{ t("profiles.eventReinstalled") }}
                </span>
                <span class="small text-secondary ms-auto">{{ ev.ts }}</span>
                <button type="button" class="btn btn-sm btn-outline-secondary"
                        @click="dismissEvent(ev)">
                  {{ t("profiles.dismiss") }}
                </button>
                <button v-if="ev.kind === 'removed' && !ev.resolved"
                        type="button" class="btn btn-sm btn-outline-primary"
                        @click="reinstallEvent(ev)">
                  <i class="bi bi-arrow-clockwise me-1"></i>
                  {{ t("profiles.reinstall") }}
                </button>
              </div>
            </div>
          </template>
        </div>
      </div>
    `,
};
