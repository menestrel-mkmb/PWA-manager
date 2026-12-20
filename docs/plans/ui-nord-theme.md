# Repaginação Nord da UI — tokens, temas claro/escuro, marca e screenshots

> **Status: IMPLEMENTADO (2026-12-19)** — branch `feat/ui-nord-theme`
> (empilhada em `feat/landing-page`), commits locais por objetivo, sem push.
> **Origem:** o dono pediu para alinhar a UI do app à landing page, criando
> tokens e usando-os em toda a aplicação.
> **Escopo:** `ui/`, `tests/`, `docs/` e `README*.md`. Sem mudanças em backend,
> API, CLI, banco ou fluxos.

## 1 · Decisões fechadas

| # | Decisão |
|---|---|
| D1 | **App inteiro + marca**: auth, shell desktop/compacto, catálogos, detalhes, modais, sheets, toasts e log; mark/favicon novos. Sem mudar fluxos, layout ou textos existentes. |
| D2 | **Manter Bootstrap 5.3.3** e sobrescrever com `ui/theme.css` carregado depois do vendor; CSS de layout continua em `ui/index.html`, migrado para tokens. |
| D3 | **Nord + derivados AA**: hex oficiais para base, texto, ação e estados; derivados documentados só onde o oficial falha em AA/1.4.11. |
| D4 | **Temas escuro e claro** com seletor de 3 estados (`Sistema`, `Escuro`, `Claro`); padrão `Sistema`, persistido em `localStorage["pwm.theme"]`. |
| D5 | **Seletor visível** no header desktop, na linha de Ações do sheet compacto e no canto superior das telas de auth, junto ao `LocaleSwitch`. |
| D6 | **Docs, testes e screenshots**: `docs/reference/ui.md`, READMEs, 10 screenshots regenerados no escuro + `11-dashboard-light-pt-br.png`. |

## 2 · Fora de escopo / não fazer

- Não alterar backend, API, CLI, banco, perfis ou scripts de instalação.
- Não alterar a landing (`landing/`) nem seu tema claro (v2 da landing).
- Não remover/atualizar Bootstrap, não adicionar fontes remotas ou dependências.
- Não redesenhar fluxos, telas, textos ou navegação.
- Não usar dados reais nos screenshots; usar somente o sandbox `demo/`.
- Não commitar `tmp/`, `.demo/` ou artefatos ignorados. Não fazer push.

## 3 · Tokens (`ui/theme.css`)

Blocos `:root, [data-bs-theme="dark"]` e `[data-bs-theme="light"]`; derivados
marcados com `*` e comentário da fórmula.

| Token | Escuro | Claro | Uso |
|---|---|---|---|
| `--bg` | `#2e3440` | `#eceff4` | Fundo do app, inputs, log |
| `--surface` | `#3b4252` | `#e5e9f0` | Cards, header, modais, sheets |
| `--surface-2` | `#434c5e` | `#d8dee9` | Hover, badges neutros, pref-cards |
| `--border` | `#4c566a` | `#a3afc0`* | Bordas decorativas |
| `--border-soft` | `rgba(76,86,106,.55)` | `rgba(76,86,106,.24)` | Divisores e contornos suaves |
| `--border-control` | `#929aaa`* | `#4c566a` | Borda de campo/controle ≥3:1 |
| `--text` | `#eceff4` | `#2e3440` | Títulos, texto forte |
| `--text-2` | `#e5e9f0` | `#3b4252` | Corpo |
| `--text-muted` | `#d8dee9` | `#434c5e` | Secundário, placeholder |
| `--accent` | `#88c0d0` | `#4b6281`* | Ação, link, ativo, foco |
| `--accent-2` | `#8fbcbb` | `#465a76`* | Hover de ação preenchida |
| `--accent-deep` | `#5e81ac` | `#4b6281`* | Traço/realce |
| `--accent-wash` | `rgba(136,192,208,.12)` | `rgba(75,98,129,.12)` | Ativo, alerts info |
| `--limit` | `#ebcb8b` | `#ebcb8b` | Preenchimento de atenção |
| `--limit-text` | `#ebcb8b` | `#676156`* | Texto/ícone de atenção |
| `--ok` | `#a3be8c` | `#a3be8c` | Preenchimento de sucesso |
| `--ok-text` | `#b2c8a1`* | `#57645b`* | Texto/ícone de sucesso |
| `--danger` | `#bf616a` | `#bf616a` | Ícone/borda de perigo |
| `--danger-text` | `#dab6bd`* | `#8c515b`* | Texto de erro/perigo |
| `--danger-fill` | `#a54e58`* | `#8c515b`* | Fundo de perigo |
| `--danger-fill-hover` | `#94424b`* | `#7e4d57`* | Hover de perigo |
| `--danger-wash` | `rgba(191,97,106,.14)` | `rgba(191,97,106,.14)` | Alerts/hover de perigo |
| `--on-accent` | `#2e3440` | `#eceff4` | Texto sobre `--accent` |
| `--on-ok` | `#2e3440` | `#2e3440` | Texto sobre `--ok` |
| `--on-limit` | `#2e3440` | `#2e3440` | Texto sobre `--limit` |
| `--on-danger` | `#eceff4` | `#eceff4` | Texto sobre `--danger-fill` |
| `--focus-ring` | `#88c0d0` | `#4b6281` | Foco visível |
| `--backdrop` | `rgba(17,20,26,.72)` | `rgba(46,52,64,.45)` | Backdrops |

Derivados principais: `accent` claro = 40% `nord10`→`nord0`; `border-control`
escuro = 50% `nord3`→`nord4`; `danger-text` escuro = 60% `nord11`→`nord6` e
claro = 35% `nord11`→`nord0`; `ok-text` escuro = 20% `nord14`→`nord6` e claro
= 65% `nord14`→`nord0`; `limit-text` claro = 70% `nord13`→`nord0`; `border`
claro = `#a3afc0`.

## 4 · Bootstrap e componentes

`ui/theme.css` sobrescreve variáveis `--bs-*` (incluindo triplas RGB),
botões, formulários, badges/utilitários, alerts, cards, tabs, dropdown,
progress, spinner, toast, foco e seleção. Pontos críticos:

- Check/radio e chevron do `<select>` do Bootstrap usam SVG fixo: substituir
  por tema via `--on-accent`/`--text-muted`.
- Cada `.bg-*`/`.text-bg-*` define a cor do texto (`on-*`) com especificidade
  para vencer `.text-dark`; não confiar em `.text-dark` para info no claro.
- `.btn-success`/`.btn-warning` preenchidos no claro ganham borda
  `--border-control` (limite ≥3:1).
- Foco: `3px solid var(--focus-ring)` com offset `2px`; alvos ≥44px e
  `prefers-reduced-motion` preservados.
- Sem `!important` novo fora de utilitários que o Bootstrap já define assim.

## 5 · Runtime do tema

- `ui/lib/theme.js`: `themePreference` (`system|dark|light`), `resolvedTheme`
  (`dark|light`), `setTheme`, `initTheme`; `localStorage["pwm.theme"]` com
  `try/catch`; `system` escuta `prefers-color-scheme` em tempo real; escolha
  manual ignora o SO.
- Script inline mínimo no `<head>` de `ui/index.html`, antes dos CSS, resolve
  a preferência e grava `data-bs-theme` antes da primeira pintura.
- `ui/components/ThemeSwitch.js`: `variant="compact"` (3 botões de 44px com
  ícones `bi-display`/`bi-moon-stars`/`bi-sun`, `aria-pressed` e rótulos
  acessíveis) e `variant="row"` (segmentado com texto no sheet). Usado em
  `AppActions` (header e sheet) e no bloco `.locale-auth` de `ui/app.js`.
- i18n: `common.theme`, `theme.system`, `theme.dark`, `theme.light` nos dois
  catálogos.

## 6 · Marca e CSS customizado

- Copiar `mark.svg`, `favicon.svg` e `favicon-32.png` da landing para
  `ui/assets/`; favicons em `ui/index.html`.
- Mark no Dashboard (navbar desktop e app bar compacta) e nos títulos de
  Login/Setup/Unlock/Recovery; ícones semânticos existentes permanecem.
- Migrar CSS de `ui/index.html`: remover `--pwm-text-secondary`,
  `--pwm-danger-text`, `--pwm-field-border`, `--pwm-disabled-text`,
  `--pwm-focus`; remover estilos inline com cor em `Dashboard.js` e
  `ActionLog.js`; aplicar `--bg`/`--surface`/`--surface-2` em header, app bar,
  nav compacta, sidebar, cards, modais, sheets, detail-menu, toasts e log.
- Navegação ativa (`.persona-item.active`, tabs, `.pwm-segmented`,
  `.compact-nav-item.active`): `accent-wash` + texto `--accent` + realce
  `--accent`/`--accent-deep`; preenchimento `--accent` fica para ações
  primárias e controles.
- Bandas de bandeira do `LocaleSwitch` preservam as cores próprias; só o
  contêiner usa tokens.
- Unificar famílias mono em `var(--font-mono)`.

## 7 · Objetivos (um commit local cada)

1. **`docs(ui): add Nord theme repagination plan`** — este documento.
2. **`feat(ui): add Nord tokens, light theme and theme switcher`** —
   `ui/theme.css`, link + script de pré-pintura em `ui/index.html`,
   `ui/lib/theme.js`, `ui/components/ThemeSwitch.js`, integração em
   `ui/app.js`/`AppActions`, chaves i18n, aliases temporários dos tokens
   antigos.
3. **`feat(ui): apply Nord brand and theme to app shell`** — assets de marca,
   favicons, mark no Dashboard/auth, migração de todo o CSS customizado e
   remoção de aliases/cores inline.
4. **`fix(ui): polish theme contrast and component states`** — auditoria de
   componentes nos dois temas, encaixe em 1024px/320px, atualização de
   `tests/test_ui_static.py` e novo `tests/test_ui_theme_static.py`.
5. **`docs(ui): refresh theme docs and screenshots`** — `docs/reference/ui.md`,
   READMEs, 10 screenshots no escuro + `11-dashboard-light-pt-br.png`, status
   final do plano.

## 8 · Verificação

- `pytest tests/test_ui_theme_static.py tests/test_ui_static.py -q`, suíte
  completa e `ruff check tests/test_ui_theme_static.py`.
- Tema: ausente → `Sistema`; alternância persiste; `Sistema` reage ao SO em
  tempo real; escolha manual ignora o SO; sem flash; `localStorage` bloqueado
  não quebra.
- Cobertura visual: login, setup, unlock, recovery, dashboard desktop/compacto,
  personas, scripts, extensões, segurança, modais, sheets, toasts e log nos
  dois temas.
- Responsivo: 320/375/390/768/1024/1280/1440px, zoom 200%, landscape curto.
- Contraste: texto ≥4,5:1, controles/foco ≥3:1 nos dois temas; nada só por
  cor; alvos ≥44px; reduced motion preservado.
- Screenshots somente no sandbox `demo/` (`pwa-demo-2026`), matriz atual de
  idiomas (01 e 11 em pt-BR; 02–10 em en-US).

## 9 · Resultado (2026-12-19)

- `tests/test_ui_theme_static.py`: 9 testes cobrindo tokens escuro/claro,
  contraste AA/3:1 (incluindo washes de alerta e estados ativos), remoção das
  cores legadas, overrides Bootstrap, runtime/pré-pintura, seletor nos três
  lugares, i18n, marca/favicons e ausência de estilos de cor inline.
- `tests/test_ui_static.py` atualizado para o novo contrato de tokens/foco.
- Suíte completa: **898 testes passando**; `ruff check` limpo nos testes
  novos/alterados.
- QA em Chromium headless (demo isolado, cache desabilitado):
  - tema `Sistema` segue `prefers-color-scheme` em tempo real; escolha manual
    persiste e ignora o SO; sem flash na carga;
  - sem overflow horizontal em 320/375/390/768/1024/1280/1440px (auth, shell
    desktop/compacto, sheet de Ações inclusive em 320px);
  - auditoria automática de contraste de texto sem falhas nas telas cobertas
    (dashboard, catálogos, detalhes, modal de Script, Estado atual, sheet);
  - sem erros de console inesperados (apenas 401 de bootstrap/login).
- Screenshots regenerados no sandbox `demo/`: 01 e 11 em pt-BR (escuro e
  claro), 02–10 em en-US (escuro), com aliases de nome em português/inglês
  sincronizados; READMEs e `docs/reference/ui.md` atualizados.
