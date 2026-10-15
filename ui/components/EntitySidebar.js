// Sidebar genérica (docs/plans/normalize-ui.md, §3.2): header → entradas
// fixas → separador → zona dinâmica (A→Z, definida pelo wrapper) +
// ActivityIndicator. Compartilha as classes .persona-item* existentes.
import ActivityIndicator from "./ActivityIndicator.js";

export default {
    name: "EntitySidebar",
    components: { ActivityIndicator },
    template: `
      <div class="d-flex flex-column h-100">
        <div class="px-3 pt-3 pb-2">
          <slot name="header"></slot>
        </div>
        <div class="flex-grow-1 overflow-auto px-2 pb-2">
          <slot name="fixed"></slot>
          <div class="entity-separator my-2"></div>
          <slot></slot>
        </div>
        <ActivityIndicator />
      </div>
    `,
};
