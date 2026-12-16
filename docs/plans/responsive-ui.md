# Responsive UI — shell compacto, ações, detalhes, editor de scripts e log

> **Status: IMPLEMENTADO (2026-12-16)** — branch `refactor/responsive-ui`
> (commits locais por objetivo; D12/follow-ups mantidos fora de escopo).
> Base visual validada nas prévias inline `tmp/preview-v4-*.png` (artefatos
> locais não versionados; não commitar `tmp/`) e nas revisões dos bots
> Designer - UX e Designer - UI. Execução pelo bot **Code Implementer**.
> Commits locais por objetivo; **não fazer push**.

## 1 · Contexto e objetivo

A UI do PWA Manager é desktop-only na prática: header com ações + abas +
sidebar + log fixo de 180px não cabem em 320/390px, o header cobre as abas,
a sidebar estrangula o conteúdo e o log consome altura em landscape/zoom. A
prévia v4 validou uma melhoria substancial com shell compacto, ações em bottom
sheet, editor de script em sheet e log dentro de Segurança.

**Objetivo:** tornar a UI funcional e acessível em 320–1440px (incluindo
landscape curto e zoom 200%) sem alterar o comportamento de negócio, os
contratos da API nem os fluxos de auth/unlock/recovery/setup. O desktop
(≥1024px) preserva a estrutura atual; o compacto (<1024px) usa padrões mobile
(taskbar/rail + action sheet + app bar contextual).

**Artefatos de referência (não versionados):** `tmp/preview-v4-*.png` e
`tmp/preview-v4-metrics.json`. A prévia é estática (DOM/CSS inline); este
plano descreve a implementação real em Vue/JS/CSS e o que não foi validado
nela.

## 2 · Decisões validadas (combinadas)

| # | Decisão |
|---|---|
| D1 | Dois modos de shell: **desktop ≥1024px** (header com ações + abas no topo + sidebar contextual; sidebar sem ações) e **compacto <1024px** (app bar + bottom taskbar + Ações em bottom sheet; sem sidebar de navegação). Não criar um terceiro modo de negócio. |
| D2 | **Variante interna do compacto para landscape curto** (`(max-height: 480px) and (orientation: landscape)`): header 48px, **rail lateral de 72px** com os 4 destinos no lugar da bottom taskbar, conteúdo full-width (em 844×390: ~748×342) e grid de 3 colunas em Personas. |
| D3 | No compacto a bottom taskbar é a **única navegação primária** (Personas, Scripts, Extensões, Segurança). O antigo sidebar deixa de ser drawer de navegação: o botão de ações abre um **bottom sheet “Ações”** com ações globais. Em larguras 600–1023px em retrato, limitar a taskbar a ~600px centrada (não esticar 4 itens por toda a largura). |
| D4 | **Ações globais:** desktop no header; compacto no bottom sheet. Hierarquia do sheet: `Sincronizar sites` primário preenchido (48px, estado ocupado/desabilitado existente); `Idioma` como linha compacta com segmentado PT/EN em azul suave; divider; `Encerrar sessão` separado, destrutivo (`#ff8a92`), com confirmação antes de executar o lock existente. No app bar compacto, atalho de sincronizar 44px + botão Ações 44px (`aria-label="Ações"`). `Cancelar Edição` aparece no sheet quando em modo edição. |
| D5 | **Navegação secundária no compacto fica inline no conteúdo:** em Personas, controle segmentado `Catálogo | Estado atual` no topo do conteúdo (Estado atual omitido em modo instalação, sem linha vazia); usa `store.personaPage`/`selectPersonaCatalog`/`selectEstadoAtual` existentes. Scripts/Extensões já têm catálogo → detalhe. Não duplicar navegação no sheet. |
| D6 | **Ações contextuais de detalhe na app bar compacta:** voltar (44px, `aria-label="Voltar"`), título truncado e menu overflow (itens 48px, divider antes de `Excluir`, ícones pencil/trash, `Editar` e `Excluir` chamando os handlers existentes). O header duplicado do detalhe é ocultado no compacto; o **título completo** aparece como H1 no corpo (até 2 linhas) com a descrição. Aplicar em detalhe de Script, detalhe de Extensão e página interna de Persona (runtime/edit); em modo edição preservar Cancelar/Salvar com os mesmos handlers. Excluir mantém confirmação (DialogModal/confirm existente). |
| D7 | **Detalhe de Script (compacto):** card de template rebaixado (borda tracejada, botões neutros curtos `Adicionar`/`Remover`); `Selecionar todos` vira barra de seleção com alvo 44px; botões de lote encurtados `Adicionar (N)`/`Remover (N)`, estado desabilitado neutro com contraste legível; padding-bottom na lista para a última linha não encostar na taskbar. Handlers e semântica de seleção em lote preservados. |
| D8 | **Modal de Script:** no compacto vira sheet full-width encostado embaixo (sem margem lateral; radius 16px só no topo; handle; `max-height: 92dvh`; header `Novo script`/`Editar script` conforme `modal.mode`; fechar 44px). Descrição vira textarea 2 linhas. Header `Preferências (about:config)` com contador; botão `+ Adicionar preferência` tonal full-width no fim da lista. Linhas viram cards com labels 12px `Chave/Tipo/Valor`, inputs/selects 44px com borda `#7c858f`, chave/valor em monospace, `inputmode="numeric"`/`autocapitalize="off"` para inteiro/chave, botão remover como **trash 44px** no canto superior direito (neutro; vermelho só hover/focus), checkbox/switch booleano com label inteira ≥44px + `Ativado/Desativado` e literal `true/false` em mono; manter `<select>` para os 3 tipos. Footer sticky 50/50 com botões 48px (`Cancelar` com contraste visível, `Salvar` primário) e safe-area. Melhorias de editor valem também no desktop quando não conflitarem com o modal centrado atual. |
| D9 | **Log:** remover o painel fixo de 180px do fluxo global (`Dashboard`); não montar log em Personas/Scripts/Extensões. Na aba **Segurança**, renderizar o log como painel flexível no rodapé do conteúdo, acima da taskbar/rail: rail colapsado de 48px (`Log de atividade (debug)`, ícone terminal, chevron `aria-expanded`/`aria-controls`), expansão `max-height: min(220px, 35dvh)` com scroll; **empurra o conteúdo** (não sobrepõe nem fica fixo sobre a taskbar); padrão recolhido. Remover o subheader interno redundante “ATIVIDADE” do `ActionLog` (via prop/embedded) e oferecer `Copiar`/`Limpar` na barra com alvos 44px; texto do log 12px, line-height 1.5, quebra de linhas longas, cores com contraste. `store.clearLog()` apenas limpa o array local (não altera API/log do backend). |
| D10 | **Contraste e alvos:** texto secundário `#adb5bd`; perigo em texto `#ff8a92`; bordas de campo `#7c858f`; botões desabilitados neutros com texto legível (#9aa4ae) sem preenchimento apagado; `btn-outline-secondary` com texto claro; tokens aplicados via CSS vars/overrides Bootstrap. Alvos ≥44px (48px em itens de menu, footer, inputs/selects, ações do sheet, botões de app bar, remove/trash, dock) e ≥24px visuais em checkboxes com hit area de 44px na linha/label. Foco visível 2px offset 2; `prefers-reduced-motion` desliga transições. |
| D11 | **Safe area e viewport:** adicionar `viewport-fit=cover` ao meta viewport em `ui/index.html` e usar `env(safe-area-inset-top/bottom/left)` nas barras/sheets/modais (padding-bottom do sheet/footer, taskbar/rail, headers). Usar `dvh` no sheet/modal quando disponível. |
| D12 | **Rotas/URLs, deep-link, mudança de Segurança→Configurações, separação de log semântico de segurança, movimentação de toggles `Cifra ao sair`/`Normal` para Segurança e deduplicação da sidebar desktop** ficam **fora de escopo** desta entrega (registrar como follow-ups). Não introduzir vue-router nem mudar contrato de API. |

## 3 · Fora de escopo / não fazer

- Não alterar `pwm/`, `adapter/` nem contratos de API; não criar endpoints.
- Não mudar o comportamento de auth/unlock/recovery/setup, lock/apply, sync,
  CRUDs, import/export, seleção de personas/scripts/addons, scripts em lote ou
  add-ons; apenas posição/apresentação dos controles e CSS/estrutura do shell.
- Não introduzir roteamento por URL/hash nem mudar `mainTab`, `personaPage`,
  `selectedScriptId`, `selectedAddonId` além do necessário para subnavegação
  inline e contexto da app bar.
- Não executar migrações, seeds, `demo/run.sh` destrutivo, nem tocar em
  dados/perfis reais. Não commitar `tmp/`, `.demo/`, secrets ou artefatos
  ignorados.
- Não desabilitar testes/linters para passar build.
- Não fazer push (commits locais apenas). Não reescrever histórico.

## 4 · Objetivos (ordem de implementação, um commit local cada)

### Objetivo 1 — Tokens de contraste, alvos de toque, safe-area e base acessível
**Arquivos:** `ui/index.html` (CSS global + meta viewport), componentes só se
necessário para labels/aria; `tests/test_ui_static.py` (atualizar asserts
quando aplicável).

- `ui/index.html`: meta viewport com `viewport-fit=cover`; definir tokens de
  contraste (texto secundário/danger/borda de campo/disabled), overrides de
  `.text-secondary`, `.btn-outline-secondary`, `.btn-outline-danger`,
  `.form-control`/`.form-select`, `.btn:disabled`; foco visível
  `:focus-visible` (outline 2px, offset 2) em controles interativos;
  `@media (prefers-reduced-motion: reduce)` desligando transições/animações;
  helpers de safe-area; alvos mínimos (44–48px) para botões/inputs/selects/
  menu/checkbox hit-area.
- Garantir que checkboxes de cards/linhas mantenham visual ~20–24px mas a
  linha/label associada tenha alvo ≥44px (sem alternar seleção durante
  scroll); labels associadas via `for`/wrapper onde houver checkbox/switch.
- Atualizar `tests/test_ui_static.py` para os novos tokens/regras.

**Critérios:** estilos existentes continuam funcionando em ≥1024 sem quebra
grosseira; contraste sério em textos secundários/perigo/disabled; nenhum
controle interativo <44px nos fluxos compactos (mínimo absoluto 24px só se
documentado e com hit area maior).

### Objetivo 2 — Shell de 2 modos, navegação compacta e Ações sheet
**Arquivos:** `ui/components/Dashboard.js`, novo
`ui/components/AppActions.js` (ou extração equivalente), `ui/index.html`,
`ui/components/PersonasView.js`/`ScriptsSidebar`/`AddonsSidebar` se
necessário para subnavegação inline; `tests/test_ui_static.py`.

- Criar componente de ações globais reutilizável com os handlers atuais
  (`syncSites`, `LocaleSwitch`, `SecureLockBtn`/lock, `Cancelar Edição` quando
  `currentMode==='edit'`); renderizar **uma vez** por breakpoint via
  `isCompact` reativo com `matchMedia('(max-width: 1023.98px)')` + listener de
  mudança e cleanup onUnmounted (evitar DOM duplicado/foco duplicado).
- Desktop ≥1024: manter header com ações, abas no topo, sidebar contextual em
  fluxo; sidebar sem seção Ações.
- Compacto <1024: app bar 56px (48px no landscape curto) com marca/título,
  botão de sincronizar 44px e botão Ações 44px (`aria-label`, `aria-expanded`,
  `aria-controls`); sem sidebar de navegação; bottom taskbar fixa com os 4
  destinos usando os mesmos `selectTab`/`mainTab`, ícones+labels, altura 56px
  + safe-area, `aria-current` no ativo; em 600–1023px retrato limitar largura
  da taskbar (~600px centrada). Em `(max-width: 1023.98px) and
  (max-height: 480px) and (orientation: landscape)`: header 48px, rail lateral
  fixo 72px com os 4 itens, conteúdo full-width, grid de Personas 3 colunas.
- **Bottom sheet Ações:** construir com `role="dialog"`, `aria-modal="true"`,
  label; scrim clicável fecha, `Escape` fecha, foco preso no sheet e devolvido
  ao gatilho; `max-height: 90dvh` com scroll; safe-area no rodapé; ordem e
  hierarquia da D4; `Encerrar sessão` pede confirmação (`useDialogStore`/
  `dialog.confirm` existente ou DialogModal) antes de chamar o fluxo de lock.
- **Subnavegação inline:** em Personas compacto, adicionar controle
  segmentado `Catálogo | Estado atual` no topo do conteúdo, ligado a
  `store.personaPage`/ações existentes; ocultar `Estado atual` em
  `store.installMode` (sem espaço vazio). Em desktop a sidebar continua como
  hoje.
- Remover/ocultar `.sidebar` em compacto sem remover os componentes da
  sidebar desktop; garantir que estado/refs (`activePersonaId`,
  `selectedScriptId`, `selectedAddonId`, `mainTab`) sobrevivem a
  resize/rotação.
- Atualizar `tests/test_ui_static.py`.

**Critérios:** 320/390 sem overflow horizontal; abas/taskbar clicáveis sem
sobreposição; ações acessíveis só no sheet compacto e só no header desktop;
sheet fecha por backdrop/Escape/foco; landscape 844×390 usa rail+3 colunas sem
laterais mortas; 1024+ preserva comportamento.

### Objetivo 3 — App bar contextual de detalhes e hierarquia de Script
**Arquivos:** `ui/components/Dashboard.js`, `ui/components/ScriptsView.js`,
`ui/components/AddonsView.js`, `ui/components/AppChecklist.js`,
`ui/index.html`; `tests/test_ui_static.py`.

- Criar mecanismo simples para as views de detalhe informarem ao `Dashboard`
  o contexto compacto (ex.: provide/inject ou evento/store UI leve): título,
  descrição, ação Voltar (fechar detalhe/voltar ao catálogo), ações
  contextuais (`Editar`, `Excluir`) e se está em detalhe.
- No compacto, para detalhe de Script, detalhe de Extensão e página interna de
  Persona: app bar mostra `← Voltar` 44px + título truncado + botão overflow
  `⋮` (44px, `aria-haspopup`, `aria-expanded`); menu com itens 48px, ícones
  pencil/trash, divider antes de `Excluir`, `role="menu"`/`menuitem` quando
  aplicável; `Editar`/`Excluir` reutilizam handlers existentes; Excluir mantém
  confirmação existente. O header duplicado dentro do conteúdo é ocultado no
  compacto; o título completo aparece no corpo como H1 (até 2 linhas) +
  descrição. Em modo edição (persona/script) preservar `Cancelar`/`Salvar` com
  os handlers existentes, sem duplicar.
- Ajustes de detalhe de Script no compacto (D7): classe/estilo de template
  rebaixado com botões curtos neutros `Adicionar`/`Remover`; barra de seleção
  `Selecionar todos` com 44px; botões de lote `Adicionar (N)`/`Remover (N)`
  (contagem reflete seleção real), desabilitado neutro legível; padding-bottom
  da lista; texto de ajuda com contraste. Desktop mantém detalhe atual (pode
  receber apenas os tokens globais).
- Garantir que a app bar contextual não interfira na app bar raiz (marca +
  Ações); ao voltar ao catálogo/estado, restaurar a app bar raiz e o foco.

**Critérios:** em 390 o detalhe de Script mostra Voltar/título/overflow sem
duplicar header; H1 completo no corpo; Editar/Excluir funcionam com
confirmação; ações em lote mantêm comportamento; teste estático atualizado.

### Objetivo 4 — Modal de Script compacto e editor de preferências
**Arquivos:** `ui/components/ScriptsView.js`, `ui/index.html`,
`tests/test_ui_static.py`.

- No compacto (<1024px) transformar `.pwm-modal-backdrop`/`.pwm-modal` do
  editor de Script em **bottom sheet full-width** (sem margens laterais;
  `border-radius: 1rem 1rem 0 0`; handle; `max-height: 92dvh`; `padding` de
  safe-area no footer; header/fechar 44px; título `Novo script` ou
  `Editar script` conforme `modal.mode`). No desktop preservar modal centrado
  (aplicando melhorias compatíveis).
- Descrição: `<textarea rows="2">` com auto-grow opcional/contador simples;
  não truncar texto.
- Header de prefs: `Preferências (about:config)` + badge com contagem real;
  botão `+ Adicionar preferência` tonal full-width ≥44px no fim da lista
  (além do addRow existente; o botão do header pode ficar compacto/ícone ou
  ser removido no compacto).
- Linhas de preferência: layout em cards com labels 12px
  `Chave`/`Tipo`/`Valor` (para cada linha), inputs/selects 44px, borda
  `#7c858f`, chave/valor em `ui-monospace` ~0.86rem; atributos
  `autocapitalize="off" autocorrect="off" spellcheck="false"` na chave;
  `inputmode="numeric"` quando tipo inteiro; botão remover vira **trash 44px**
  no canto superior direito (ímetro neutro, `aria-label="Remover
  preferência"`, vermelho só hover/focus), sem X; para boolean o valor vira
  switch com label inteira ≥44px (`role="switch"`) + texto
  `Ativado/Desativado` e literal `true/false` em mono; manter `<select>` para
  os 3 tipos; grid tipo+valor lado a lado (2 colunas em ≥360px; empilhar em
  <360 se necessário).
- Footer sticky 50/50 com botões 48px; Cancelar com contraste
  (`#dee2e6`/borda visível); Salvar primário; preservar validação existente
  (erros via dialog/form-text com contraste) e foco no primeiro campo com
  erro quando viável; `100dvh`/`dvh` e `visualViewport` fallback para o footer
  não sumir com teclado virtual.
- Atualizar `tests/test_ui_static.py` (novos labels/atributos/estrutura).

**Critérios:** screenshot/inspeção em 390 e 320 mostra os 3 tipos (string
`browser.startup.homepage=about:blank`, inteiro
`browser.cache.disk.capacity=51200`, booleano
`privacy.resistFingerprinting=true`), todos os campos com 44px, remover 44px
trash, booleano em switch, footer alcançável; desktop não quebra.

### Objetivo 5 — Log movido para Segurança (painel flexível, sem dock fixo)
**Arquivos:** `ui/components/Dashboard.js`,
`ui/components/ChangePasswordWizard.js` (ou wrapper da aba Segurança),
`ui/components/ActionLog.js`, `ui/stores/dashboard.js` (se necessário para
`clearLog`), `ui/index.html`, `tests/test_ui_static.py`.

- Remover `<div class="log-panel"><ActionLog/></div>` do layout principal do
  Dashboard; remover `--log-h`/regras fixas de `.log-panel`; `.content-card`
  ocupa toda a altura disponível.
- Na aba Segurança, montar painel de log no rodapé do conteúdo (flex column:
  scroll do wizard + painel `flex-shrink:0`), só nessa aba; padrão recolhido:
  rail 48px com ícone terminal, texto `Log de atividade (debug)`, botões
  `Copiar`/`Limpar` 44px (`aria-label`, `navigator.clipboard` com fallback
  silencioso) e chevron com `aria-expanded`/`aria-controls`; aberto:
  `max-height: min(220px, 35dvh)` com scroll interno, **empurrando o conteúdo**
  (não overlay, não fixed sobre taskbar/rail). Em landscape curto limitar a
  ~120px/30dvh.
- `ActionLog`: aceitar modo embutido (ex.: prop `embedded`/slot) para omitir o
  header interno `ATIVIDADE` redundante; fonte 12px/line-height 1.5; quebra de
  linhas longas (`overflow-wrap:anywhere`); manter entradas e cores com
  contraste adequado (sem distinguir sucesso/erro só por cor? manter prefixo
  existente; ajustar tokens).
- `dashboard.js`: ação `clearLog()` que limpa apenas `log.value` local;
  nenhum endpoint/API novo; expor no return se usado pela UI.
- Garantir que outros tabs não montem nem reservem espaço para log; ao trocar
  de aba o wizard de Segurança continua rolável e com foco/navegação.

**Critérios:** Main de Personas/Scripts/Extensões sem `.log-panel`; Segurança
mostra rail 48px recolhido e expansão que reduz o scroll do wizard sem cobrir
conteúdo; `Copiar`/`Limpar` funcionam; 320/390/844×390 sem overflow; testes
estáticos atualizados.

### Objetivo 6 — Testes finais, documentação de referência e revisão
**Arquivos:** `tests/test_ui_static.py` (e outros testes afetados),
`docs/reference/ui.md`, `docs/reference/modules/ui-dashboard.md`,
`docs/reference/modules/ui-auth.md` se citar shell, e qualquer doc que
descreva CSS/estrutura alterada; `docs/plans/responsive-ui.md` status se o
fluxo do repo pedir.

- Atualizar asserts string-based de `tests/test_ui_static.py` (~790 asserts) em
  conjunto com as mudanças; não remover cobertura, ajustar para o novo
  contrato (meta viewport-fit=cover, tokens, CSS compacto/rail, AppActions,
  sheet, taskbar, app bar contextual, modal, log em Segurança, ausência de
  `.log-panel` no main do Dashboard).
- Atualizar docs de referência para refletir shell de 2 modos, log em
  Segurança, modal de Script, novas classes/estrutura; manter conciso.
- Rodar gates: `node --check` em todos os JS alterados (ou equivalente já
  usado pelo repo), `pytest tests/test_ui_static.py`, suíte completa
  `pytest` e `ruff check`; se algum gate existente não rodar por ambiente,
  registrar comando/resultado no relatório (não mascarar).
- Revisar diff final e reportar mudanças por objetivo/commit, build/testes,
  migrações (nenhuma) e desvios do plano.

## 5 · Aceitação (matriz de verificação)

- **320×568 / 390×844:** sem overflow horizontal (`scrollWidth ==
  clientWidth`); app bar 56px sem quebrar; bottom taskbar 4 destinos clicáveis
  e ativos; botão Ações abre sheet com scrim/Escape/foco; ações globais só no
  sheet; Personas mostra `Catálogo | Estado atual` inline (Estado atual oculto
  em instalação); sem sidebar de navegação; cards/linhas empilhados; detalhe
  de Script com app bar contextual + H1 completo; modal full-width com 3
  tipos de valor, inputs 44px, remover 44px trash, switch booleano, footer
  48px; Segurança com wizard e log rail 48px empurrando conteúdo; sem log em
  outras abas.
- **844×390 (landscape curto):** header 48px + rail lateral 72px; conteúdo
  full-width; Personas com 3 colunas; sem áreas laterais mortas; log de
  Segurança limitado em altura; alvos ≥44px.
- **768×1024 / 1024×768:** 768 usa compacto (taskbar com largura máx. ~600px
  centrada); 1024 usa desktop; sem regressão de fluxo.
- **1440×900:** desktop preservado (header com ações, abas no topo, sidebar
  contextual, sem seção Ações, sem log fixo; Segurança com log colapsável);
  contraste/alvos melhorados.
- **Acessibilidade:** `aria-current`, `aria-expanded`/`aria-controls`,
  `role="dialog"`/`aria-modal`, foco preso/restaurado no sheet/menu, `Escape`
  e backdrop fecham, foco visível, `prefers-reduced-motion`; confirmação antes
  de Encerrar sessão/Excluir.
- **Comportamento preservado:** login/unlock/recovery/setup, store/API,
  toggles, sync, CRUD, import/export, scripts em lote, add-ons, lock/apply,
  modo edição e instalação; estado (`mainTab`, `personaPage`,
  `selectedScriptId`, `selectedAddonId`, seleção de personas) sobrevive a
  resize/rotação.
- **Não incluído/testável só com estático:** rota/deep-link por URL, teste em
  dispositivo real/iOS safe-area/virtual keyboard, separação semântica de log
  de segurança, remoção de toggles para Segurança e dedupe da sidebar desktop
  (follow-ups registrados).

## 6 · Arquivos provavelmente tocados

- `ui/index.html` — meta viewport, CSS global/tokens, media queries do shell,
  modal, log, safe-area, reduced-motion.
- `ui/components/Dashboard.js` — shell de 2 modos, `isCompact`, app bar,
  taskbar, sheet, subnavegação inline, remoção do log principal, contexto de
  detalhe.
- `ui/components/AppActions.js` (novo, se adotado) — ações globais
  compartilhadas header/sheet.
- `ui/components/ScriptsView.js` — detalhe compacto/app bar, template/selection
  bar/lote, modal editor e preferências.
- `ui/components/AddonsView.js`, `ui/components/AppChecklist.js` — app bar
  contextual/detalhe e ajustes de linhas/estados compactos.
- `ui/components/ChangePasswordWizard.js` / `ui/components/ActionLog.js` —
  log embutido na Segurança, rail/expansão, copiar/limpar.
- `ui/stores/dashboard.js` — somente `clearLog`/exposição necessária; nenhuma
  mudança de contrato.
- `tests/test_ui_static.py` e docs de referência citados no Objetivo 6.

## 7 · Observações para o executor

- Branch atual: `refactor/responsive-ui` (já contém o commit deste plano).
  Commits locais por objetivo; **não fazer push**; não commitar `tmp/` nem
  `.demo/`.
- Seguir convenção de commits do repositório (histórico recente:
  `docs(...)`, `feat(...)`, `fix(...)`, `refactor(...)` em inglês/imperativo,
  corpo curto quando necessário).
- Ler `ui/index.html`, `ui/components/Dashboard.js`, `ScriptsView.js`,
  `AddonsView.js`, `AppChecklist.js`, `ActionLog.js`,
  `ChangePasswordWizard.js`, `ui/stores/dashboard.js` e
  `tests/test_ui_static.py` antes de editar; respeitar o estilo existente
  (Vue Options/template string, sem build step, sem Bootstrap JS).
- A prévia v4 em `tmp/preview-v4-*.png` é referência visual local (não
  versionada); não é contrato pixel-perfect, mas cobre as decisões D1–D11.
