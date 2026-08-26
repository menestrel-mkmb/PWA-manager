// Sites no contexto da persona ativa (ou todos)
import { useDashboardStore } from "../stores/dashboard.js";

export default {
    name: "SiteList",
    setup() {
        const store = useDashboardStore();
        return { store };
    },
    template: `
      <table role="grid" v-if="store.sitesForActivePersona.length">
        <thead><tr><th>Site</th><th>Origem</th></tr></thead>
        <tbody>
          <tr v-for="s in store.sitesForActivePersona" :key="s.app_id">
            <td>{{ s.icon_url ? '' : '🌐' }} {{ s.name }}
              <br /><small>{{ s.url }}</small></td>
            <td><small>{{ s.source }}</small></td>
          </tr>
        </tbody>
      </table>
      <article v-else>
        <p>{{ store.activePersonaId
          ? 'Nenhum site nesta persona.'
          : 'Selecione uma persona para ver seus sites.' }}</p>
      </article>
    `,
};
