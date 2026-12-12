// Catálogo genérico de entidades (docs/plans/normalize-ui.md, D5):
// [header: título + contador + tools + ações] → separador → zona dinâmica
// (slot default — os itens vêm do pai, sempre ordenados A→Z; controles
// futuros de busca/filtro também entram aqui, abaixo do separador).
import { t } from "../lib/i18n.js";

export default {
    name: "CatalogView",
    props: {
        title: { type: String, default: "" },
        icon: { type: String, default: "bi-grid" },
        count: { type: [Number, String], default: null },
        empty: { type: Boolean, default: false },
        emptyIcon: { type: String, default: "bi-info-circle" },
        emptyText: { type: String, default: "" },
    },
    setup() {
        return { t };
    },
    template: `
      <div class="d-flex flex-column h-100">
        <div class="catalog-header px-3 py-2 d-flex align-items-center gap-3 flex-shrink-0 flex-wrap">
          <h6 class="mb-0 text-uppercase text-secondary"
              style="font-size:0.75rem; letter-spacing:0.05em;">
            <i class="bi me-1" :class="icon"></i>{{ title }}
            <span v-if="count !== null">({{ count }})</span>
          </h6>
          <div class="catalog-tools d-flex align-items-center gap-3 ms-auto">
            <slot name="tools"></slot>
          </div>
          <div class="catalog-actions d-flex align-items-center gap-2">
            <slot name="actions"></slot>
          </div>
        </div>

        <div class="catalog-separator flex-shrink-0"></div>

        <div class="flex-grow-1 overflow-auto p-3" style="min-height:0;">
          <div v-if="empty" class="text-center text-secondary py-5">
            <i class="bi display-4 d-block mb-3" :class="emptyIcon"></i>
            <div>{{ emptyText || t("catalog.empty") }}</div>
            <div class="mt-2 d-flex gap-2 justify-content-center">
              <slot name="empty"></slot>
            </div>
          </div>
          <slot v-else></slot>
        </div>
      </div>
    `,
};
