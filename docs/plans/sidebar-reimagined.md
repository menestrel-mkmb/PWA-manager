# Sidebar reimaginada — navegação por seção

> **Status: EXECUTADO (2026-10-08)** — gates verdes (`ruff`, `pytest`
> completo, `node --check` na UI). Plano original abaixo; deltas aplicados
> nos docs `uxui-enhance-loading-state.md`, `addon-tab.md` e
> `scripts-tab-enhanced-v2.md`.
> **Objetivo:** a barra de abas deixa de viver dentro do contêiner principal e
> passa a englobar menu lateral + contêiner; o menu lateral fica "inteligente",
> mudando de lista conforme a seção ativa (Personas | Scripts | Add-ons).

## 1 · Contexto (estado atual)

- `ui/components/Dashboard.js` orquestra: navbar → banners → `.body`
  (**sidebar fixa = personas**) → `.main-area` (**abas dentro do
  `content-card`** + switch de views).
- Abas: `Personas | Estado Atual | Scripts | Add-ons` (`store.mainTab`,
  default `"resultante"`). Sem router — tudo é estado Pinia
  (`ui/app.js:1`, roteamento por estado).
- Sidebar: apenas `PersonaSidebar` (lista `store.sortedPersonas`, inclui o
  balde `all`), montada em `Dashboard.js:121-123`.
- Toggles `InstallModeToggle` / `LockOnLogoutToggle` moram na navbar
  (`Dashboard.js:86-87`).
- Add-on tem `<select>` secundário no detalhe (`AddonsView.js:275-281`),
  pinado pelo teste `tests/test_ui_static.py:491`.

### Dor

- Com Scripts/Add-ons ativos, o menu lateral continua listando personas —
  contexto errado.
- "Estado Atual" é aba irmã de "Personas", mas na prática é a página inicial
  da seção Personas.
- Toggles de estado (Normal/Instalação, cifra ao sair) são escopo de personas
  mas ficam no header global.

## 2 · Decisões (combinadas)

| # | Decisão |
|---|---|
| D1 | Barra de acima do `.body`: **engloba sidebar + contêiner**. |
| D2 | Abas: só **Personas \| Scripts \| Add-ons**. "Estado Atual" **deixa de existir como aba** e vira página dentro de Personas (entrada fixa no menu lateral). |
| D3 | Clicar numa aba **restaura a última página** da seção (refs de seleção sobrevivem na store). Página inicial vale como estado inicial: Personas → Estado Atual; Scripts/Add-ons → grade de cards. |
| D4 | Toggles `Normal/Instalação` e `Sem cifra ao sair` migram da navbar para uma **toolbar da seção Personas** dentro do `content-card`, visível em todas as páginas de Personas (Estado Atual, All, persona). |
| D5 | Sidebar de Scripts/Add-ons tem **entrada fixa "Catálogo"** (volta à grade, limpa a seleção) além da lista — espelha a entrada "Estado atual" das Personas. Botões Novo/Importar/Exportar de Scripts **continuam no header da grade**. |
| D6 | Dropdown secundário do detalhe de add-on é **removido** (função absorvida pelo menu lateral inteligente). |
| D7 | **Docs afetados** são atualizados em delta (só o que passa a estar errado). |

## 3 · Modelo de estado (`ui/stores/dashboard.js`)

| Ref | Antes | Depois |
|---|---|---|
| `mainTab` (`:73`) | `"resultante" \| "personas" \| "scripts" \| "addons"` | **seção**: `"personas" \| "scripts" \| "addons"` (default `"personas"`) |
| `personaPage` | — | **NOVO**: `"estado" \| "lista"` (default `"estado"` = página inicial de Personas) |
| `selectedScriptId` (`:507`) | já existe | inalterado — restaura o script aberto ao voltar na aba |
| `selectedAddonId` (`:714`) | já existe | inalterado — idem |

Ações novas/alteradas:

- `selectEstadoAtual()` → `personaPage = "estado"`.
- `selectPersona(id)` (`:353`) → além de `activePersonaId`, `personaPage = "lista"`.
- `enterEditMode` (`:289`) → força `mainTab = "personas"` e `personaPage = "lista"`.
- `selectScript(id)` → `selectedScriptId = id` + `loadScriptStatus(id)`
  (hoje duplicado em `ScriptsView.select`, `ScriptsView.js:72-75`).
- `selectAddon(id)` → `selectedAddonId = id`
  (hoje em `AddonsView.selectAddon`, `AddonsView.js:73-75`).
- Expor os novos símbolos no `return` (`dashboard.js:865-881`).

`selectTab(name)` no Dashboard só troca de seção + lazy load:

- `scripts → loadScripts()`
- `addons → loadAddons()`
- `personas → loadResultante()` **se** `personaPage === "estado"`

Refs de seleção **não** são limpas ⇒ D3 (restaurar última página).

Observação: `ResultanteView.onMounted` (`ResultanteView.js:65-70`) já chama
`loadResultante()` — como a view desmonta ao sair da página "estado", o refresh
acontece no retorno; `selectEstadoAtual()` só seta a ref (sem fetch duplo).

## 4 · Layout (`ui/components/Dashboard.js`)

```
navbar (mantém: toggle sidebar, brand, badges, Cancelar Edição, Sync, SecureLockBtn)
banners (firefoxpwa, PendingPanel, reconcile)
<ul class="nav nav-tabs">            ← MOVIDO para cá (engloba sidebar+container)
  Personas | Scripts | Add-ons       ← v-if="store.currentMode !== 'edit'"
                                       (aba "Estado Atual" REMOVIDA)
div.body
  ├ div.sidebar → PersonaSidebar | ScriptsSidebar | AddonsSidebar  (por store.mainTab)
  └ div.main-area
      ├ div.content-card
      │   ├ toolbar Personas (NOVO): InstallModeToggle + LockOnLogoutToggle
      │   │   v-if="mainTab === 'personas'"  (também em edição —
      │   │   docs/refactor-async-life-cycles.md §2.2)
      │   └ switch:
      │        AppChecklist   se edit || (personas && personaPage === 'lista')
      │        ResultanteView se personas && personaPage === 'estado'
      │        ScriptsView    se scripts
      │        AddonsView     se addons      (sem v-else solto)
      └ div.log-panel → ActionLog
```

- `watch(currentMode)` (`Dashboard.js:40-42`): ao entrar em edit →
  `mainTab = "personas"; personaPage = "estado"` (preserva a intenção
  documentada "ao sair, volta para o Estado Atual").
- Troca de sidebar no template:

```html
<div class="sidebar" :class="{ collapsed: !sidebarOpen }">
  <PersonaSidebar v-if="store.mainTab === 'personas'" />
  <ScriptsSidebar v-else-if="store.mainTab === 'scripts'" />
  <AddonsSidebar v-else />
</div>
```

- Badge de pendências (hoje na aba Estado Atual, `Dashboard.js:141-144`)
  move-se para a entrada "Estado atual" do `PersonaSidebar`.

## 5 · Sidebars

### 5.1 `PersonaSidebar.js` (existente)

1. Entrada fixa **"Estado atual"** no topo (abaixo do heading/create), ícone
   `bi-speedometer2` (ou similar) + badge de pendências
   (`resultante.summary.pending_encrypt + pending_decrypt`), ativa quando
   `personaPage === "estado"`, clique → `selectEstadoAtual()`.
2. Itens da lista ganham `active` só quando
   `personaPage === "lista" && activePersonaId === p.id`.
3. Balde `all` continua na lista normal (já aparece via `sortedPersonas`);
   demais comportamentos (criar, renomear, toggle, editar, excluir)
   inalterados.
4. `ActivityIndicator` mantido no pé.

### 5.2 `ScriptsSidebar.js` (novo)

- Heading "Scripts" (`bi-code-square`) + contagem.
- Entrada fixa **"Catálogo"** (`bi-grid`) → `store.closeScriptDetail()`
  (deseleciona ⇒ container volta à grade).
- `v-for s in store.scripts`: título truncado + badge `s.prefs.length`;
  `active` quando `selectedScriptId === s.id`; clique →
  `store.selectScript(s.id)`.
- Estado vazio ("Nenhum script…").
- `ActivityIndicator` no pé.

### 5.3 `AddonsSidebar.js` (novo)

- Heading "Add-ons" (`bi-puzzle`) + contagem.
- Entrada fixa **"Catálogo"** → `store.closeAddonDetail()`.
- `v-for a in store.addonsList`: `addon_name` + badge `profiles.length`;
  `active` quando `selectedAddonId === a.addon_id`; clique →
  `store.selectAddon(a.addon_id)`.
- Estado vazio; `ActivityIndicator` no pé.

Estilo: reusar as classes `.persona-item` / `.persona-name`
(`index.html:43-54` — já genéricas: flex, hover, active) ⇒ **zero churn de
CSS**. Registrar os dois novos componentes em `Dashboard.components` e como
`<script type="module">` em `ui/index.html`.

## 6 · Resquícios (componentes existentes)

- **`AddonsView.js`**: remover o `<select>` do detalhe (`:274-284`), ficando
  sempre o `<span>` com ícone + nome; `selectAddon` delega para
  `store.selectAddon()`; comentário de topo (`:4-5`) atualizado.
- **`ScriptsView.js`**: `select()` (`:72-75`) delega para
  `store.selectScript()`. Grade mantém Exportar/Importar/Novo (D5).
  `watch(selectedScriptId)` e `closeDetail()` inalterados.
- **`PendingPanel.js:36`**: `store.mainTab = "resultante"` →
  `store.mainTab = "personas"; store.personaPage = "estado";`
  (mantém `store.loadResultante()`).

## 7 · Testes (`tests/test_ui_static.py`)

| Teste | Mudança |
|---|---|
| `test_dashboard_has_personas_resultante_tabs` (`:187`) | **Reescrever**: 3 abas; `">Estado Atual</button>"` ausente; `ResultanteView` montada; guarda `v-if="store.currentMode !== 'edit'"` preservada; entrada "Estado atual" no `PersonaSidebar`. |
| `test_pending_actions_extracted_and_shared` (`:184`) | `'store.mainTab = "resultante"'` → `'store.personaPage = "estado"'`. |
| `test_addons_cards_catalog_ui` (`:491`) | Inverter: `assert "form-select" not in view` (D6). Docstring ajustada. |
| `test_dashboard_has_scripts_tab` (`:307`) | **Sem mudança** — `">Scripts</button>"`, `selectTab('scripts')`, `store.loadScripts()` e a guarda de edição continuam presentes. |
| `test_dashboard_has_addons_tab` (`:406`) | **Sem mudança** — idem para `addons`. |
| **Novo**: sidebar inteligente | Dashboard troca o componente de sidebar por seção (`PersonaSidebar`/`ScriptsSidebar`/`AddonsSidebar` + `index.html`); entradas fixas "Estado atual" (PersonaSidebar) e "Catálogo" (Scripts/Addons); posição da `nav-tabs` antes de `<div class="body">`. |

## 8 · Docs (deltas — D7)

- `docs/uxui-enhance-loading-state.md` §3 / §3.1 (linhas 61, 226-233):
  barra de abas acima de sidebar + container; "Estado Atual" vira página de
  Personas (entrada no menu lateral com badge); toggles na toolbar da seção.
- `docs/addon-tab.md` A7 / D-4 (linhas 69, 146, 164): dropdown secundário
  deprecado pelo menu lateral inteligente; nova `AddonsSidebar`.
- `docs/scripts-tab-enhanced-v2.md` Etapa 8 (linhas 253-318): idem.
- `docs/scripts-tab.md:168`: conferir menção à 3ª aba (`selectTab('scripts')`
  segue válido; ajustar só se a redação citar a aba Estado Atual).

## 9 · Ordem de execução

1. Store (`dashboard.js`): `mainTab` como seção, `personaPage`, ações novas.
2. `Dashboard.js`: mover `nav-tabs`, remover aba Estado Atual, switch de
   sidebar, toolbar de personas, cadeia do switch, `selectTab`, watch de edit.
3. `PersonaSidebar.js`: entrada "Estado atual" + estados ativos.
4. `ScriptsSidebar.js` / `AddonsSidebar.js` + `index.html`.
5. `ScriptsView.js`, `AddonsView.js` (remoção do dropdown), `PendingPanel.js`.
6. `tests/test_ui_static.py`: 3 atualizações + 1 teste novo.
7. Docs (seção 8).

## 10 · Verificação

- `pytest tests/test_ui_static.py` e suite completa (`pytest`,
  `testpaths = tests`, `addopts = -q` em `pyproject.toml`).
- `ruff check` apenas se Python de produção for tocado (não é o caso).
- Grep de regressão: `mainTab = "resultante"`, `selectTab('resultante')`,
  `form-select` em `AddonsView.js`.
- Smoke manual (servidor local): trocar de aba e confirmar que o menu lateral
  muda de lista, que a última página é restaurada, que os toggles aparecem só
  na seção Personas e que o dropdown do add-on sumiu.

## 11 · Riscos / watch-list

- Asserts string-based no `test_ui_static.py` (mapeados na seção 7).
- Cadeia `v-if` do switch: todas as branches explícitas, **sem `v-else`
  solto** (evita render surpresa com valores novos de `mainTab`).
- `load()` (`dashboard.js:159-160`) ajusta `activePersonaId` mas não toca em
  `personaPage` — página inicial continua sendo "estado".
- Duplicação de 1 linha (`<ActivityIndicator />`) nos sidebars novos.
- Em modo edição a sidebar continua de personas (guardas de
  `currentMode` já existentes valem); a entrada "Estado atual" não troca o
  container durante edit (o `v-if` de edit tem prioridade).
