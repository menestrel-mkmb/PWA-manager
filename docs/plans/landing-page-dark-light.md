# Landing page — temas claro e escuro (Sistema / Escuro / Claro)

> **Status: IMPLEMENTADO (2026-12-19)** — branch
> `style/landing-page-dark-light`; commits locais por objetivo, sem push.
> **Origem:** o app passou a ter tema claro e escuro baseados na Nord; a
> landing deve aplicar o mesmo comportamento e a mesma paleta.
> **Escopo:** `landing/`, `tests/test_landing*` e docs. Sem mudanças no app,
> backend, API, CLI ou banco.

## 1 · Decisões fechadas

| # | Decisão |
|---|---|
| D1 | **Mesmo comportamento do app**: `Sistema`, `Escuro` e `Claro`, padrão `Sistema`, persistido em `localStorage["pwm.theme"]`; `Sistema` acompanha `prefers-color-scheme` em tempo real; escolha manual ignora o SO. |
| D2 | **Sem cookies, rede ou terceiros**: apenas `localStorage` funcional para a preferência; zero requisições novas. |
| D3 | **Tokens espelhados + teste de paridade**: blocos semânticos escuro/claro iguais aos de `ui/theme.css`; teste estático compara os tokens compartilhados. Tokens de layout da landing continuam locais. |
| D4 | **Sem Bootstrap na landing**: atributo próprio `data-theme="dark|light"` no `<html>`; continua estática, sem build, CSS/JS puros. |
| D5 | **Header em duas linhas no mobile estreito**: os três botões de tema ficam sempre visíveis; quando não cabem na primeira linha, o header quebra e o seletor vai para a segunda linha, alinhado à direita. |
| D6 | **Sem JS**: tema escuro (fallback v1) e seletor oculto (nada de botão morto). Com JS, script de pré-pintura resolve o tema antes dos CSS e `app.js` ativa o seletor. |
| D7 | **Docs e testes atualizados**; OG image continua a peça escura de marca. |

## 2 · Tokens e CSS (`landing/styles.css`)

- Substituir o `:root` escuro atual por `:root, [data-theme="dark"] { ... }`
  e `[data-theme="light"] { ... }`, espelhando `ui/theme.css`.
- **Tokens compartilhados (paridade testada):** `--bg`, `--surface`,
  `--surface-2`, `--border`, `--border-soft`, `--border-control`, `--text`,
  `--text-2`, `--text-muted`, `--accent`, `--accent-2`, `--accent-deep`,
  `--accent-wash`, `--accent-wash-strong`, `--limit`, `--limit-text`,
  `--limit-hover`, `--limit-wash`, `--ok`, `--ok-text`, `--ok-hover`,
  `--ok-wash`, `--danger`, `--danger-text`, `--danger-fill`,
  `--danger-fill-hover`, `--danger-wash`, `--on-accent`, `--on-ok`,
  `--on-limit`, `--on-danger`, `--focus-ring`, `--focus-ring-wash`,
  `--backdrop`, `--shadow-sm`, `--shadow-md`, `--shadow-lg`, `--font-sans`,
  `--font-mono`.
- **Tokens locais da landing** (bloco compartilhado fora da paridade):
  `--container`, `--gutter`, `--header-h`, `--radius`, `--radius-lg`,
  `--shadow: var(--shadow-lg)` e os tokens de palco abaixo.

| Token local | Escuro (mantém o visual) | Claro |
|---|---|---|
| `--surface-muted` | `rgba(46, 52, 64, 0.62)` | `#d8dee9` (`nord4`) |
| `--surface-inset` | `rgba(46, 52, 64, 0.45)` | `rgba(76, 86, 106, 0.08)` |
| `--window-bar-bg` | `rgba(94, 129, 172, 0.18)` | `rgba(75, 98, 129, 0.12)` |
| `--accent-border` | `rgba(136, 192, 208, 0.34)` | `rgba(75, 98, 129, 0.34)` |
| `--ok-border` | `rgba(163, 190, 140, 0.42)` | `rgba(87, 100, 91, 0.45)` |
| `--limit-border` | `rgba(235, 203, 139, 0.42)` | `rgba(103, 97, 86, 0.45)` |

- Substituir todos os `rgba()`/hex fora dos blocos de token por esses tokens:
  sealed cards (`--surface-muted`), `.doc-strip`/`.prompt-box__actions`
  (`--surface-inset`), `.pwa-window__bar` (`--window-bar-bg`), bordas de
  chip/pill/doc-request/new-sender/copiado (`--accent-border`, `--ok-border`,
  `--limit-border`).
- **Papéis semânticos:**
  - texto/ícone de limite: `--limit` → `--limit-text` (`.sealed-label`,
    `.limit-note` texto/strong/ícone, `.mini-status`, `.pill--limit`,
    `.new-sender`, `.doc-request`, `.limit-item`);
  - texto/ícone de sucesso: `--ok` → `--ok-text` (`.pill--ok`,
    `.requirements .icon`);
  - texto sobre accent: `--bg` → `--on-accent` (`.button--primary`,
    `.skip-link`, `::selection`);
  - foco: `outline` usa `--focus-ring`;
  - `--shadow` vira alias de `--shadow-lg`.
- Raios e layout da landing não mudam.

## 3 · Seletor e runtime

### HTML (`landing/index.html`)

- `<html lang="pt-BR" data-theme="dark">`.
- `<meta name="color-scheme" content="dark light">` e
  `<meta name="theme-color" content="#2E3440">` (fallback).
- Script inline mínimo no `<head>`, antes dos links de CSS: lê
  `localStorage["pwm.theme"]` (`system|dark|light`), resolve `system` via
  `matchMedia("(prefers-color-scheme: dark)")`, grava
  `document.documentElement.dataset.theme` e atualiza o `theme-color`
  (`#2E3440` / `#ECEFF4`); `try/catch` para storage bloqueado.
- Novos símbolos no sprite inline (sem Bootstrap Icons): `i-theme-system`
  (monitor), `i-theme-dark` (lua), `i-theme-light` (sol).
- No `.site-header__inner`, antes de GitHub/Instalar, o grupo
  `.pwm-theme-switch` com `role="group" aria-label="Tema"` e `hidden`, com
  três botões `data-theme-value` (`system|dark|light`), `aria-pressed`,
  `aria-label`/`title` em pt-BR (`Sistema`, `Escuro`, `Claro`) e ícones SVG
  inline.

### JS (`landing/app.js`)

- IIFE sem dependências: constantes `THEME_STORAGE_KEY = "pwm.theme"` e
  `THEME_COLORS = { dark: "#2E3440", light: "#ECEFF4" }`.
- Ao iniciar: lê preferência, aplica `data-theme`, `theme-color` e
  `aria-pressed`, remove `hidden` do seletor.
- Cliques: gravam preferência, aplicam tema resolvido, atualizam
  `aria-pressed`/`theme-color` e `localStorage` (`try/catch`).
- `matchMedia(...).addEventListener("change", ...)`: com `system`, reaplica;
  com escolha manual, ignora.
- Sem cookies, `fetch` ou chamadas externas.

### CSS do seletor e header

- Mesmo visual do app: grupo `inline-flex`, padding 2px, borda
  `--border-soft`, raio `0.5rem`, fundo `--surface`; botões 44×44px; inativo
  `--text-muted`, hover `--surface-2`/`--text`; ativo `accent-wash` +
  `--text` + borda `--accent-deep` + peso 700; foco 3px com offset 2px.
- Desktop: `brand | nav | seletor | ações` na mesma linha.
- `≤ 61.25rem`: nav some; seletor + GitHub + Instalar na linha enquanto
  couberem.
- Breakpoint de header em duas linhas (em torno de `31–34rem`):
  `brand` + ações na primeira linha; seletor na segunda, alinhado à direita;
  ajustar `--header-h` para o `scroll-padding-top` das âncoras.

## 4 · Testes

- Atualizar `tests/test_landing_static.py`: permitir
  `localStorage["pwm.theme"]` no `app.js`/pré-pintura (seguir proibindo
  cookies, rede e analytics); ajustar asserts de token/foco se necessário.
- Criar `tests/test_landing_theme_static.py`:
  - blocos escuro/claro e **paridade** dos tokens compartilhados com
    `ui/theme.css`; tokens locais permitidos;
  - contraste AA nos dois temas (texto ≥4,5:1; controles/foco ≥3:1),
    incluindo compostos de wash usados em chips, pills e botão ativo;
  - nenhum hex/rgba fora dos blocos de token em `landing/styles.css`;
  - script de pré-pintura antes dos CSS, lendo `pwm.theme`, tratando os três
    estados e `theme-color`;
  - markup do seletor, labels, `aria-pressed`, grupo, ícones, `hidden`, CSS
    de 44px e header em duas linhas;
  - lógica do `app.js` (storage, `matchMedia`, `data-theme`, `theme-color`,
    sem cookie/rede);
  - fallback sem JS (tema escuro + seletor oculto).

## 5 · Objetivos (um commit local cada)

1. **`docs(landing): add dark and light theme plan`** — este documento.
2. **`feat(landing): add mirrored Nord light and dark tokens`** —
   `landing/styles.css`: blocos espelhados, tokens locais de palco, papéis
   semânticos, remoção de hex/rgba fora dos tokens.
3. **`feat(landing): add system-aware theme switcher`** —
   `landing/index.html` (metas, pré-pintura, sprite, markup),
   `landing/styles.css` (seletor + header em duas linhas + `--header-h`),
   `landing/app.js` (runtime do tema).
4. **`test(landing): guard themes, token parity and contrast`** —
   `tests/test_landing_theme_static.py` + ajustes em
   `tests/test_landing_static.py`.
5. **`docs(landing): document theme switcher and close plan`** —
   `landing/README.md`, roadmap de `docs/plans/landing-page.md`, status e
   resultados neste plano.

## 6 · Verificação

- **Tema:** sem preferência → `Sistema`; com `Sistema`, mudar
  `prefers-color-scheme` alterna landing + `theme-color`; escolha manual
  persiste e ignora o SO; sem flash; storage bloqueado não quebra.
- **Sem JS:** página escura, seletor oculto, atos no estado final, copiar
  oculto, links/conteúdo intactos.
- **Visual nos dois temas:** hero e palco, quatro atos (before/after), “Como
  funciona” + painel técnico, “O que não faz”, instalação com terminal e
  bloco de IA aberto, rodapé; conferir limit/ok/chips/selos.
- **Contraste:** auditoria automática nos dois temas sem falhas de texto;
  foco visível por teclado no seletor.
- **Responsivo:** 320/360/390/480/576/768/980/1024/1440px sem overflow;
  header em duas linhas sem sobrepor; âncoras visíveis abaixo do header
  sticky; alvos ≥44px.
- **Regressões:** atos animam uma vez, reduced motion mostra estado final,
  copiar funciona, nenhuma requisição de terceiros/cookie, testes de landing
  e suíte completa passando.

## 7 · Fora de escopo

- Alterar o app, `ui/theme.css`, Bootstrap ou a lógica de temas do app.
- Seletor de idioma ou tradução en-US da landing (continua v2).
- Novos screenshots/OG claro, fontes remotas, cookies ou analytics.
- Mudar copy, seções, atos ou layout além da quebra do header para
  acomodar o seletor.

## 8 · Resultado (2026-12-19)

- **Testes estáticos:** `tests/test_landing_theme_static.py` (11 testes) cobrindo
  blocos escuro/claro, paridade dos tokens compartilhados com `ui/theme.css`,
  contraste AA/3:1 e compostos de wash/inset, ausência de cor crua fora dos
  tokens, pré-pintura antes dos CSS, seletor acessível, CSS do header em duas
  linhas, runtime local/system-aware e fallback sem JS; `test_landing_static.py`
  ajustado para permitir apenas `localStorage["pwm.theme"]`.
- **Suíte completa:** `909 passed`; `ruff check` limpo nos testes de landing.
- **QA em Chromium headless (cache desabilitado):**
  - `Sistema` segue o SO em tempo real; escolha manual persiste após reload e
    ignora o SO; `theme-color` acompanha (`#2E3440`/`#ECEFF4`); sem flash;
  - sem overflow horizontal em 1440/1024/980/768/576/481/480/430/390/375/360/320px;
  - header em linha única até 481px e em duas linhas ≤480px, sem sobreposição;
    botões de tema 44×44; âncoras visíveis abaixo do header sticky em 1440 e 320px;
  - auditoria automática de contraste sem falhas nos dois temas com o bloco de
    IA aberto;
  - sem JS: tema escuro, seletor oculto, atos no estado final, copiar oculto e
    `theme-color` escuro; sem requisições de terceiros, cookies ou erros de console.
- **Docs:** `landing/README.md` (seção Tema + privacidade) e roadmap de
  `docs/plans/landing-page.md` atualizados.
