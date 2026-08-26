// Lista de personas com toggle inline; clique seleciona o contexto
import { useDashboardStore } from "../stores/dashboard.js";

export default {
    name: "PersonaList",
    setup() {
        const store = useDashboardStore();

        async function toggle(id) {
            try {
                await store.togglePersona(id);
            } catch (e) {
                alert(`Falha no toggle: ${e.message}`);
            }
        }

        return { store, toggle };
    },
    template: `
      <table role="grid" v-if="store.personas.length">
        <thead><tr><th>Nome</th><th>Status</th><th></th></tr></thead>
        <tbody>
          <tr v-for="p in store.personas" :key="p.id"
              :class="{ selected: store.activePersonaId === p.id }"
              style="cursor: pointer;"
              @click="store.selectPersona(p.id)">
            <td>{{ p.name }}</td>
            <td><span :class="p.enabled ? 'success' : ''">
              {{ p.enabled ? '🟢 ativa' : '⚪ inativa' }}</span></td>
            <td><button class="outline small" @click.stop="toggle(p.id)">
              {{ p.enabled ? 'Desativar' : 'Ativar' }}</button></td>
          </tr>
        </tbody>
      </table>
      <article v-else><p>Nenhuma persona. Importe perfis via Recovery.</p></article>
    `,
};
