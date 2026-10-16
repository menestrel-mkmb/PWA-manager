# Normalização de UI entre entidades — Personas, Scripts e Add-ons

> **Status: EXECUTADO (2026-10-15)** — gates verdes (`ruff check`, `pytest`
> completo — 324 testes, `node --check` na UI). Deltas aplicados nos docs
> `reference/ui.md`, `reference/modules/ui-dashboard.md` e
> `reference/state-machines.md`. Supera o D4 de
> `sidebar-reimagined.md` (toggles agora vivem no catálogo; a toolbar
> permanece só como exceção em modo edição).
> **Delta (2026-10-15):** o D4 ("sem Exportar/Importar") e o §7 ("fora de
> escopo — depende de endpoints novos") foram **superados** por
> `docs/plans/personas-backup.md`: o catálogo de personas ganhou dropdown
> "Exportar" (Vue puro) + "Importar" ligados a `GET /personas/export` e
> `POST /personas/import` (contratos em `reference/api.md`,
> `reference/modules/personas.md` e `reference/workflows.md`). Objetivo: transformar o catálogo e o menu lateral em
> **componentes genéricos reutilizáveis e expansíveis**, e migrar as ações de
> CRUD de personas da sidebar para a página interna da persona — deixando as
> três entidades com o mesmo fluxo de navegação: **catálogo → item → voltar**.

## 1 · Contexto (estado atual)

- **Stack**: Vue 3.4 + Pinia via importmap CDN, sem build step, Options API
  com template strings; Bootstrap 5.3 + bootstrap-icons; sem vue-router —
  roteamento por estado (`mainTab`, `personaPage`, `selectedScriptId`,
  `selectedAddonId` em `ui/stores/dashboard.js`).
- **Store monolítica**: personas (`dashboard.js:238-336`), scripts
  (`:520-728`), add-ons (`:730-1241`) numa única `useDashboardStore`.
- **Sidebars**: 3 arquivos ~95% idênticos (`PersonaSidebar.js`,
  `ScriptsSidebar.js`, `AddonsSidebar.js`) compartilhando as classes CSS
  `.persona-item` / `.persona-name` / `.persona-actions`.

### Assimetrias hoje

| | Scripts | Add-ons | Personas |
|---|---|---|---|
| Catálogo | grade com **Exportar/Importar/Novo** no header (`ScriptsView.js:300-345`) | só contador, sem botões (`AddonsView.js:569-602`) | **não existe** (home = Estado atual) |
| Criação | botão Novo no header | descoberto no disco (sem CRUD) | input no topo da **sidebar** |
| CRUD do item | Editar/Excluir no header do detalhe | sem CRUD | **ícones hover na sidebar** (renomear inline, editar apps, excluir) |
| Import/Export | catálogo inteiro (merge por id) | envelope de config **dentro do item** | nenhum |
| Ordenação da lista | `sort_order` da API | ordem do disco | A→Z (`sortedPersonas`) |

### Dor

- Persona tem ações **fora** da página (sidebar), enquanto Scripts/Add-ons
  têm as ações **dentro** da entidade — fluxo inconsistente.
- A página de catálogo de personas não existe; não há lugar canônico para o
  botão "Novo" nem para as toggles de estado.
- Os 3 sidebars duplicam markup/comportamento; qualquer normalização tem que
  ser feita 3 vezes.
- O modo edição usa checkbox + ordem ("selecionados primeiro") em vez do
  fluxo explícito **adicionar/remover**.
- `tests/test_ui_static.py` (~790 asserts string-based) trava a estrutura
  atual e precisa ser atualizado em conjunto.

## 2 · Decisões (combinadas)

| # | Decisão |
|---|---|
| D1 | Ativar/desativar persona existe nos **3 lugares**: checkbox na sidebar, **checkbox no card do catálogo**, e **switch na página interna** da persona. |
| D2 | Edição de sites mantém **buffer local + "Salvar e Sair"** (1 POST `/personas/{id}/sites` + 1 apply) — sem persistência por clique. |
| D3 | Toggles **"Cifra ao sair"** (`LockOnLogoutToggle`) e **"Instalação/Normal"** (`InstallModeToggle`) saem da toolbar da seção e passam a viver **só no header do catálogo de personas**. A toolbar permanece apenas como exceção em **modo edição**. |
| D4 | ~~Catálogo de personas **sem** Exportar/Importar~~ — **SUPERADO por `docs/plans/personas-backup.md`**: o slot `actions` recebeu o dropdown "Exportar" (Vue puro, sem `data-bs-toggle` — o bootstrap.bundle JS não está carregado, só o CSS) com "Somente personas"/"Completo (com perfis)" e o botão "Importar" com file input escondido. |
| D5 | Layout do catálogo normalizado: **[header: título + contador + tools + ações] → separador → [zona dinâmica sempre A→Z]**. O separador marca a fronteira "funções do catálogo" × "lista dinâmica". Controles futuros (busca, filtro) entram na zona dinâmica, pois só relevam para os dinâmicos. Scripts/Add-ons não têm `tools`; Personas têm (as toggles de D3). |
| D6 | Sidebar de personas: **Catálogo · Estado atual · All** (fixos) → **separador** → **personas A→Z**. Sem input "nova persona", sem rename inline, sem ícones editar/excluir — essas ações vivem na página interna (D7). |
| D7 | Página interna da persona ganha header com: **nome + badge + switch ativar/desativar** e ícones **Renomear / Editar / Excluir** (escondidos para `all` e em modo edição). |
| D8 | Modo edição da persona abandona checkboxes: seção **"Na persona"** com botão *Remover da persona* por site; seção **"Fora da persona"** com botão *Adicionar à persona*. Ambos operam no buffer local (D2), em ordem A→Z. |
| D9 | Nova home da seção Personas = **catálogo** (`personaPage` default muda de `"estado"` para `"catalogo"`). "Estado atual" continua acessível pela sidebar. |

## 3 · Arquitetura alvo — 2 componentes novos

### 3.1 `ui/components/CatalogView.js` (novo)

Componente genérico de página de catálogo, consumido por Personas, Scripts e
Add-ons:

```
┌─ header ─────────────────────────────────────────────┐
│ [título] [badge N]        [slot tools] [slot actions] │
├──────────────────────────────────────────────────────┤
│ ▔▔▔▔▔▔▔▔▔ separador (.catalog-separator) ▔▔▔▔▔▔▔▔▔▔ │
├──────────────────────────────────────────────────────┤
│ slot default — zona dinâmica (cards, sempre A→Z)     │
│ (ou slot empty — estado vazio com CTA opcional)      │
└──────────────────────────────────────────────────────┘
```

- **Props**: `title`, `count`, `emptyIcon`, `emptyText`
- **Slots**: `tools` (funções específicas — ex.: toggles de personas),
  `actions` (Novo/Exportar/Importar), `default` (itens dinâmicos),
  `empty` (estado vazio com CTA)
- A ordenação A→z é responsabilidade do pai (computed); o componente só
  garante o chrome (header, separador, empty state).
- Sem props com prefixo `_` (bug conhecido: não chegam ao template).

### 3.2 `ui/components/EntitySidebar.js` (novo)

Base comum dos 3 sidebars:

- **Slots**: `header` (título + contador), `fixed` (entradas fixas),
  `default` (itens dinâmicos); rodapé com `ActivityIndicator` embutido.
- Os 3 arquivos atuais (`PersonaSidebar`, `ScriptsSidebar`, `AddonsSidebar`)
  viram **wrappers finos** (~30 linhas) que só configuram entradas e lista —
  preserva o registro triplo existente (`index.html` + import no Dashboard +
  `components:{}`) sem churn de renomeação.

## 4 · Fases de implementação

### Fase 1 — Componentes base + CSS

1. Criar `ui/components/CatalogView.js` (§3.1).
2. Criar `ui/components/EntitySidebar.js` (§3.2).
3. `ui/index.html`:
   - registrar os 2 novos `<script type="module">` (registro triplo);
   - CSS novo mínimo: `.catalog-separator` (border-bottom sutil),
     `.persona-card` (reaproveita o visual de `.script-card`/`.addon-card`),
     `.catalog-tools` (slot tools);
   - remover o CSS morto `.create-row` (`index.html:90-91`, some com o
     input "nova persona").

### Fase 2 — Store (`ui/stores/dashboard.js`) e navegação

4. `personaPage` (`:74`): `"catalogo" | "estado" | "lista"`, **default
   `"catalogo"`** (D9).
5. Actions novas/alteradas:
   - `selectPersonaCatalog()` → `personaPage = "catalogo"`;
   - `createPersona` (`:258`): após sucesso, **navega para a página interna**
     (`activePersonaId = newP.id` + `personaPage = "lista"`);
   - `deletePersona` (`:285`): se a persona excluída era a ativa → volta ao
     catálogo (`personaPage = "catalogo"`);
   - `selectEstadoAtual`/`selectPersona`/`enterEditMode` inalterados
     (este último já força `personaPage = "lista"`);
   - expor os novos símbolos no `return` (`:1243-1269`).
6. `Dashboard.js:43-48` (`watch(currentMode)`): ao entrar em edição, **não
   forçar mais `personaPage = "estado'"`** — manter apenas
   `mainTab = "personas"` (a página interna deve permanecer aberta).

### Fase 3 — Catálogo de personas + sidebar

7. Criar `ui/components/PersonasView.js`:
   - monta `CatalogView` com:
     - `tools` = `LockOnLogoutToggle` + `InstallModeToggle` (D3);
     - `actions` = botão **Novo** → `dialog.prompt("Nome da persona")` →
       `createPersona` (D4 superado: o slot também recebe dropdown
       "Exportar" + botão "Importar" — personas-backup.md);
     - `default` = card **All** fixo/destacado primeiro (sem ações
       destrutivas; clique → página interna read-only), depois personas
       **A→Z** com: nome, badge de nº de sites, **checkbox
       ativar/desativar** (`togglePersona`, D1), clique → página interna;
     - `empty` = "Criar a primeira persona" (CTA do próprio Novo).
8. `PersonaSidebar.js` → wrapper de `EntitySidebar` (D6):
   - entradas fixas: **Catálogo** (`selectPersonaCatalog`), **Estado atual**
     (badge de pendências, `selectEstadoAtual`), **All** (clique → página
     interna do balde);
   - **separador**;
   - personas A→Z: checkbox ativar/desativar + nome (clique → página
     interna);
   - removidos: input "Nova persona", rename inline, ícones
     editar/excluir/list-check.
9. `Dashboard.js`:
   - registrar `PersonasView` (import + `components:{}`);
   - view switch (`:169-177`) ganha `personas && personaPage === "catalogo"
     → PersonasView`;
   - toolbar (`:163-167`): `v-if` passa a ser
     `store.currentMode === 'edit'` (D3).

### Fase 4 — Página interna da persona (`ui/components/AppChecklist.js`)

10. Header em runtime (D7):
    - nome + badge `INATIVA` + **switch ativar/desativar** (novo; chama
      `togglePersona`, desabilitado em modo edição);
    - ícones: **Renomear** (`dialog.prompt` com valor atual →
      `renamePersona`), **Editar** (`enterEditMode`), **Excluir**
      (`deletePersona` — store navega ao catálogo, Fase 2);
    - tudo escondido para `all` e `currentMode === 'edit'`.
11. Header em edição: mantém "EDITANDO" + **Salvar e Sair** + novo
    **Cancelar** (`exitEditMode` sem persistir).
12. Modo edição (D8) — substituir `sortedSitesForEdit` + checkboxes:
    - seção **"Na persona (N)"**: sites da persona, A→Z, cada linha
      `.app-row` com botão `Remover da persona` (remove do `localSiteIds`);
    - seção **"Fora da persona (N)"**: sites fora, A→Z, cada linha
      `.app-row` com botão `Adicionar à persona` (push no `localSiteIds`);
    - `save()` inalterado (`savePersonaSites` com o buffer).
13. Runtime inalterado: lista de instalados (`sitesForActivePersona`) + badges
    de contagem.
14. Guardas de `all` preservadas (`enterEditMode`, `renamePersona`,
    `deletePersona` já têm guards na store: `dashboard.js:272,288,308`).

### Fase 5 — Normalização de Scripts e Add-ons

15. Store: novos computeds `sortedScripts` (A→z por `title`) e
    `sortedAddons` (A→z por `addon_name`) — "dinâmico sempre A→z" (D5);
    expor no `return`.
16. `ScriptsSidebar.js` / `AddonsSidebar.js` → wrappers de `EntitySidebar`:
    entrada fixa **Catálogo** · **separador** · itens A→z
    (`sortedScripts`/`sortedAddons`).
17. `ScriptsView.js`: substituir header da grade + grid (`:300-345`) por
    `CatalogView` (`actions` = Exportar/Importar/Novo, sem `tools`,
    separador, cards A→z via `sortedScripts`). Detalhe, seleção em lote e
    modal CRUD **inalterados**.
18. `AddonsView.js`: catálogo (`:569-602`) → `CatalogView` (só chrome —
    `count`, sem `actions`, sem `tools`). Detalhe, captura de config e
    modo diálogo/silenciosa **inalterados**.

### Fase 6 — Testes e docs

19. `tests/test_ui_static.py`:
    - sidebar de personas (`:603+`): remover asserts do input novo/rename
      inline/ícones; adicionar "Catálogo", "Estado atual", separador;
    - toolbar (`:634`): toggles agora só no catálogo e em modo edição;
    - novos asserts: `CatalogView`, `PersonasView`, botões
      "Adicionar à persona"/"Remover da persona", switch da página interna,
      `personaPage` com `"catalogo"`;
    - preservar guards existentes: `replace: false` (`:398`), `pwm-modal`,
      consentimento silent/policy (`:698-762`), `form-select` ausente
      (`:445/:457/:567`), `addon-card`/`Voltar`.
20. Docs: atualizar `docs/reference/ui.md` (mapa de componentes) e
    `docs/reference/modules/ui-dashboard.md` (contract das actions) em delta.
21. Verificação manual (uvicorn + navegador):
    - personas: criar no catálogo → página interna → editar sites
      (adicionar/remover) → Salvar e Sair → renomear → excluir → voltar ao
      catálogo;
    - toggle de persona nos 3 lugares (sidebar, card, página interna);
    - toggles Cifra/Instalação só no catálogo (+ toolbar em edição);
    - scripts: Novo/Importar/Exportar no catálogo, separador, A→z;
    - add-ons: catálogo normalizado, captura de config e modo
      diálogo/silenciosa no detalhe.

## 5 · Riscos

| Risco | Mitigação |
|---|---|
| `tests/test_ui_static.py` string-based quebra com renomeações de texto visível | Atualizar asserts na mesma entrega (Fase 6); rodar `pytest tests/test_ui_static.py` a cada fase |
| Registro triplo de componentes (index.html + import do pai + `components:{}`) | Checklist de registro incluso em cada tarefa de criação de componente |
| Bug conhecido: props com prefixo `_` não chegam ao template | `CatalogView`/`EntitySidebar` usam props reais, sem underscore |
| Persona `all` (não renomeia/edita/exclui) | Guards já existentes mantidos; UI esconde ações para `all` |
| `watch(currentMode)` forçando `personaPage='estado'` ao editar | Ajuste na Fase 2, **antes** de criar a `PersonasView` |
| Nomes de classes compartilhadas entre entidades (`.persona-item` etc.) | `EntitySidebar` mantém as classes atuais — zero CSS novo na lista |

## 6 · Pontos escolhidos como default (fáceis de reverter)

- Home da seção Personas passa a ser o **catálogo** (D9).
- Após criar persona no catálogo, **navega automaticamente** para a página
  interna.
- Card **All** no catálogo e entrada fixa no sidebar (fora do separador).
- Botão **Cancelar** ao lado de "Salvar e Sair" no modo edição (melhoria
  pequena).
- Ordenação A→z aplicada também a scripts/add-ons no catálogo e sidebar
  (hoje segue `sort_order`/ordem do disco).

## 7 · Fora de escopo

- ~~Import/export de personas (D4 — depende de endpoints novos).~~ —
  **EXECUTADO em `docs/plans/personas-backup.md`** (endpoints
  `GET /personas/export` + `POST /personas/import`, CLI `pwm persona
  export|import`, store `exportPersonas`/`importPersonas` e ações no
  catálogo).
- Extração de stores por domínio (personas/scripts/add-ons separados) —
  candidata futura, não bloqueia esta normalização.
- Componentes de card/botão/empty-state genéricos além do `CatalogView`
  (só o que a normalização exige).
- Mudanças em backend/rotas — 100% UI (exceto nenhum: nenhuma rota nova).
