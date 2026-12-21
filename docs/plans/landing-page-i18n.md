# Landing page — versão em inglês (en-US) e seletor de idioma

> **Status: IMPLEMENTADO (2026-12-21)** — branch `feat/landing-i18n`;
> commits locais por objetivo, sem push.
> **Origem:** pedido do usuário para ter a landing em inglês, com o inglês
> na raiz, pt-BR em `/pt-br/` e um switch de idioma no header
> (`Sistema`, `en-US` e `pt-BR` com bandeiras).
> **Escopo:** `landing/`, `tests/test_landing*` e docs. Nenhuma alteração no
> app, `ui/`, `pwm/`, `adapter/` ou instalador.

## 1 · Decisões fechadas

| # | Decisão |
|---|---|
| D1 | **Inglês na raiz, pt-BR em `/pt-br/`**: `https://menestrel-mkmb.github.io/PWA-manager/` passa a ser en-US e `.../pt-br/` recebe a página pt-BR movida. |
| D2 | **`x-default` aponta para a raiz em inglês**; cada página declara `hreflang` `en-US`, `pt-BR` e `x-default` absolutos, e `og:locale` + `og:locale:alternate`. |
| D3 | **Seletor no header com três estados** (`Sistema`, `en-US`, `pt-BR`), no mesmo padrão visual do seletor de tema: `Sistema` usa ícone de globo wireframe; `en-US` e `pt-BR` usam bandeiras inline (EUA e Brasil, mesmas do `LocaleSwitch` do app), sem emoji nem asset remoto. |
| D4 | **Preferência em `localStorage["pwm.locale"]`** (`system`, `en-US`, `pt-BR`), padrão `system`; `system` resolve por `navigator.languages`/`navigator.language` (`pt*` → `pt-BR`, `en*` → `en-US`, fallback `en-US`). |
| D5 | **Redirect de pré-pintura**: script inline no `<head>`, antes dos CSS, resolve a preferência e redireciona com `location.replace()` (preservando `location.hash`) quando o idioma resolvido difere da URL da página. Escolha manual vence; URL é a fonte para crawlers e sem JS. Com `localStorage` bloqueado, o redirect é ignorado e a URL manda, para os links de bandeira continuarem funcionando. |
| D6 | **Sem JS**: a opção `Sistema` nasce `hidden`; `en-US`/`pt-BR` continuam como `<a>` reais com `hreflang`/`lang`, marcando o idioma atual. A página nunca fica presa em um idioma por falta do botão. |
| D7 | **Sem cookies, rede ou analytics**: só storage funcional (`pwm.theme` e `pwm.locale`), sem novas requisições. |
| D8 | **Conteúdo traduzido por inteiro**, incluindo textos ilustrativos dos palcos, legendas, `aria-label`, `title`, skip link, prompt de IA e feedback do copiar. Termos canônicos do `GLOSSARY.md`; termos técnicos inalterados. |
| D9 | **Âncoras internas traduzidas na página en-US** (`#content`, `#acts`, `#how-it-works`, `#limits`, `#install`, `#act-1-title`…); a página pt-BR mantém `#conteudo`, `#atos`, etc. `top`, `copy-status`, `install-commands` e `ai-install-prompt` continuam iguais. |
| D10 | **Links de guia/README por idioma**: en-US aponta para `README.md` (incluindo o prompt de IA); pt-BR continua em `README.pt-BR.md`. |
| D11 | **Strings do copiar fora do `app.js`**: rótulo copiado, sucesso e falha vêm de `data-copied-label`, `data-copy-ok` e `data-copy-fail` em cada botão. |
| D12 | **OG próprio por idioma**: novo `assets/og-en.png` 1200×630 em inglês; `assets/og.png` continua em pt-BR. Metadados `og:image`/Twitter apontam para o asset do idioma. |
| D13 | **Sem build/i18n em runtime**: dois HTMLs estáticos, CSS e JS compartilhados; duplicação estrutural coberta por testes de paridade. |

## 2 · Fora de escopo / não fazer

- Alterar `ui/`, `pwm/`, `adapter/`, `scripts/`, workflow do Pages ou READMEs da raiz.
- Auto-detecção sem escolha do usuário fora do estado `Sistema`, cookies, analytics, fontes/ícones remotos ou framework/build step.
- Novo curso, CTA, seção, ato, limite ou qualquer promessa além das da v1.
- Mudar o visual dos temas/tokens Nord, exceto o necessário para acomodar o seletor de idioma no header.
- Commitar template de geração do OG, artefatos ignorados ou `tmp/`. Não fazer push.

## 3 · Arquitetura

```text
landing/
├── index.html          # en-US na raiz
├── pt-br/index.html    # pt-BR (página atual movida)
├── styles.css          # tokens Nord + seletor de idioma + header responsivo
├── app.js              # tema, idioma, atos e copiar (strings via data-*)
├── README.md
└── assets/
    ├── mark.svg
    ├── favicon.svg
    ├── favicon-32.png
    ├── og.png          # 1200×630, pt-BR
    └── og-en.png       # 1200×630, en-US
```

- `landing/index.html` usa caminhos `./styles.css`, `./app.js`, `./assets/…`.
- `landing/pt-br/index.html` usa `../styles.css`, `../app.js`, `../assets/…`.
- O workflow `.github/workflows/pages.yml` publica `landing/` sem alterações; `/pt-br/` é servido pelo `index.html` da pasta.

## 4 · Rotas e metadados

| Item | en-US (raiz) | pt-BR (`/pt-br/`) |
|---|---|---|
| `<html lang>` | `en-US` | `pt-BR` |
| `canonical` / `og:url` | `https://menestrel-mkmb.github.io/PWA-manager/` | `https://menestrel-mkmb.github.io/PWA-manager/pt-br/` |
| `og:locale` | `en_US` | `pt_BR` |
| `og:locale:alternate` | `pt_BR` | `en_US` |
| `og:image` | `.../assets/og-en.png` | `.../assets/og.png` |
| `data-locale` / `data-locale-alt` | `en-US` / `./pt-br/` | `pt-BR` / `../` |

- `hreflang` em ambas: `en-US` → raiz, `pt-BR` → `/pt-br/`, `x-default` → raiz.
- Títulos, descrições, `og:title`, `og:description` e Twitter em cada idioma (sem vazamento do outro idioma).
- Âncoras en-US: `#content`, `#acts`, `#how-it-works`, `#limits`, `#install`; pt-BR: `#conteudo`, `#atos`, `#como-funciona`, `#limites`, `#instalar`.

## 5 · Seletor de idioma e header

### Markup

- Envolver os dois seletores em `.site-header__controls`, na ordem idioma → tema, entre o `<nav>` e `.site-header__actions`.
- `.pwm-locale-switch` com `role="group"` e `aria-label` localizado (`Language`/`Idioma`):
  - `<button type="button" data-locale-value="system" aria-pressed="false" hidden>` com `<use href="#i-globe"/>`, `aria-label`/`title` localizados;
  - `<a data-locale-value="en-US" hreflang="en-US" lang="en-US" href="./" | "../" aria-label="English (US)">` com bandeira dos EUA inline;
  - `<a data-locale-value="pt-BR" hreflang="pt-BR" lang="pt-BR" href="./pt-br/" | "./" aria-label="Português (Brasil)">` com bandeira do Brasil inline.
- Link do idioma atual recebe `aria-current="page"` e `pwm-locale-btn--active` no HTML; o runtime redistribui o destaque conforme a preferência.
- Novo símbolo `#i-globe` no sprite (globo wireframe) e bandeiras inline `viewBox="0 0 28 20"` com as mesmas cores/paths do app.

### CSS

- `.pwm-theme-switch, .pwm-locale-switch` compartilham moldura, raio, borda e fundo; `.pwm-theme-btn, .pwm-locale-btn` compartilham alvo 44×44, hover, ativo (`--accent-wash`, borda `--accent-deep`) e foco (`--focus-ring`).
- `.pwm-flag` 20×14 com borda discreta (`--border-soft`); bandeiras coloridas nos dois temas.
- `.site-header__controls`: flex, `gap`, `flex: none`.
- Responsivo:
  - `@media (max-width: 70rem)`: nav oculta (dois seletores não cabem com a nav acima de 980px); `.site-header__controls` recebe `margin-left: auto`.
  - `@media (max-width: 48rem)`: header em duas linhas — `"brand actions"` / `"controls controls"`, com `--header-h` ajustado (medido no browser).
  - `@media (max-width: 30rem)`: compactar padding/gap dos seletores para caber 320px sem overflow, mantendo botões 44×44.

### Runtime

- **Pré-pintura (inline no `<head>`, antes dos CSS):** lê `pwm.locale`; resolve `system` pela lista de idiomas do navegador; se o idioma resolvido ≠ `data-locale`, faz `location.replace(data-locale-alt + location.hash)`. `try/catch` para storage bloqueado (sem storage, não redireciona: a URL manda); sem loop (a página de destino é a resolvida).
- **`app.js` (IIFE próprio):** lê preferência, mostra o botão `Sistema`, marca o estado ativo (`pwm-locale-btn--active`; `aria-pressed` no botão), salva a escolha em `localStorage["pwm.locale"]`; âncoras navegam nativamente (com clique modificado não salvam); `Sistema` navega para o idioma resolvido quando difere da página; `languagechange` reaplica/redireciona com `system`.
- `app.js` não contém strings de idioma: apenas chaves e seletores.

## 6 · Copiar sem strings no JS

- Cada `.copy-button` declara `data-copied-label`, `data-copy-ok` e `data-copy-fail` no idioma da página.
- `app.js` usa esses atributos no lugar de `Copiado`, `Copiado para a área de transferência.` e `Não foi possível copiar…`.
- Testes garantem presença dos três atributos nos dois botões das duas páginas e ausência dos literais pt-BR no JS.

## 7 · Conteúdo e OG

- Traduzir hero, 4 atos (textos, limites, legendas, textos dos palcos), “Como funciona” + detalhe técnico, 8 itens de “O que não faz”, instalação, requisitos, prompt de IA, rodapé, skip link, `aria-label`s e labels de copiar.
- Manter limites e termos técnicos: AES-256-GCM, SQLCipher, PBKDF2-SHA256 (600 mil / 600,000 iterações), 32 bytes, HttpOnly, 127.0.0.1:8765, `systemd --user`, `firefoxpwa`, Linux.
- Título/OG en-US: “PWA Manager — Open work. Close the rest.”; descrição espelha a pt-BR em inglês.
- `assets/og-en.png`: 1200×630, mesmo layout/tokens Nord do `og.png`, textos em inglês (“Open work. Close the rest.”, Work/Personal, active/off, encrypted). Gerado localmente via template HTML/CSS + screenshot headless; template descartável fora do repo.

## 8 · Testes

- `tests/test_landing_static.py`: parametrizado para as duas páginas (idioma, base, README, âncoras, textos obrigatórios/proibidos); recursos resolvidos relativos ao diretório da página; `localStorage` limitado a `pwm.theme`/`pwm.locale`; links externos permitidos por página; 1 `h1`/4 atos/8 limites/2 botões de copiar ocultos com `data-*`; termos técnicos e limites em cada idioma; escopo v1 sem vazamento.
- `tests/test_landing_theme_static.py`: pré-pintura, seletor de tema e fallback sem JS nas duas páginas; CSS do header/seletor atualizado (breakpoints, áreas, alvos 44px); paridade de tokens/contraste inalterada.
- `tests/test_landing_i18n_static.py` (novo):
  - metadados por idioma (`canonical`, `og:url`, `og:locale`, `og:locale:alternate`, `og:image`), `hreflang` recíproco + `x-default` → raiz;
  - markup do seletor: 3 opções, bandeiras inline, `#i-globe`, links reais com `hreflang`/`lang`, `aria-current`, botão `Sistema` `hidden`, ordem idioma→tema;
  - script inline de idioma antes dos CSS, chaves `pwm.locale`, `data-locale`/`data-locale-alt`, redirect com hash e `catch`;
  - runtime do `app.js`: storage, `system` via `navigator.languages`, `languagechange`, `location`, classes/`aria-pressed`, sem literais pt-BR de copiar;
  - paridade estrutural entre as páginas (atos, limites, sprites, botões, seletores) e ausência de vazamento de idioma em texto/atributos traduzíveis;
  - CSS do header responsivo (breakpoints, duas linhas, compactação ≤30rem).
- Rodar `pytest tests/test_landing_static.py tests/test_landing_theme_static.py tests/test_landing_i18n_static.py` e a suíte completa; `ruff check` nos testes.

## 9 · Objetivos (um commit local cada)

1. `docs(plans): add landing i18n plan` — este documento.
2. `feat(landing): add English social preview` — `landing/assets/og-en.png`.
3. `feat(landing): serve English at root and pt-BR at /pt-br/` — move da página pt-BR, nova página en-US, URLs relativas, metadados, `hreflang`, links por idioma, âncoras e tradução.
4. `refactor(landing): move copy feedback copy into data attributes` — `data-copied-label`/`data-copy-ok`/`data-copy-fail` nas duas páginas + `app.js`.
5. `feat(landing): add system-aware locale switch with flags` — markup dos seletores, `#i-globe`, bandeiras, script inline de resolução/redirect, runtime de idioma no `app.js`, CSS do header/seletor.
6. `test(landing): guard bilingual pages, locale switch and header` — atualização dos testes estáticos/de tema + novo `test_landing_i18n_static.py`.
7. `docs(landing): document bilingual landing and close plan` — `landing/README.md`, roadmap de `docs/plans/landing-page.md`, status e resultado neste plano.

## 10 · Verificação

- **Idioma:** sem preferência → `Sistema` resolve pelo navegador e redireciona se necessário; pt-BR em navegador pt cai em `/pt-br/`; en em navegador en fica na raiz; escolha manual persiste e vence em recarga/URL do outro idioma; clique em `Sistema` volta a seguir o navegador; `languagechange` com `system` redireciona; storage bloqueado não quebra e a URL manda sem bounce; sem loop.
- **Sem JS:** `Sistema` oculto, links de bandeira navegam para `/` e `/pt-br/`, `aria-current` no idioma atual; tema escuro e seletor de tema oculto; copiar oculto; atos no estado final.
- **Visual/responsivo:** 320/360/375/390/430/480/576/640/768/769/980/1024/1280/1440px nos dois temas e dois idiomas; header sem sobreposição/overflow; alvos ≥44px; âncoras visíveis abaixo do header sticky; contraste das bandeiras/estados.
- **Rede/storage:** apenas requisições locais; nenhum cookie; storage só `pwm.theme` e `pwm.locale`.
- **Regressões:** copiar nos dois idiomas, atos/reduced motion, tema e suíte completa.

## 11 · Resultado (2026-12-21)

- **Páginas e assets:** `landing/index.html` passou a ser en-US na raiz e
  `landing/pt-br/index.html` recebeu a página pt-BR com caminhos `../`,
  `canonical`/`og:url` em `/pt-br/`, `hreflang` recíproco com `x-default` na
  raiz e metadados por idioma. Novo `landing/assets/og-en.png` (1200×630,
  mesmo layout Nord, textos em inglês); `og.png` continua pt-BR.
- **Seletor de idioma:** `Sistema` (globo wireframe `#i-globe`), `en-US`
  (bandeira dos EUA) e `pt-BR` (bandeira do Brasil) em
  `.site-header__controls`, antes do seletor de tema. Preferência em
  `localStorage["pwm.locale"]`; redirect inline de pré-pintura com
  `location.replace()` preservando hash; clique manual persiste e vence;
  `Sistema` segue o navegador e reage a `languagechange`. Sem JS, `Sistema`
  fica oculto e as bandeiras são links reais com `aria-current`; com storage
  bloqueado, o carregamento não redireciona (a URL manda) e os links
  continuam navegando.
- **Copiar:** `data-copied-label`, `data-copy-ok` e `data-copy-fail` em cada
  botão, nos dois idiomas; nenhum literal pt-BR de feedback restou no
  `app.js`.
- **Header responsivo:** nav oculta em `≤70rem`, header em duas linhas em
  `≤48rem` (`"brand actions"` / `"controls controls"`, `--header-h: 7rem`) e
  seletores compactados em `≤30rem` mantendo alvos 44×44; em 320px os dois
  seletores cabem na linha sem sobrepor.
- **Testes estáticos:** 33 testes de landing (`test_landing_static.py`: 15;
  `test_landing_theme_static.py`: 11; novo `test_landing_i18n_static.py`: 7)
  cobrindo duas páginas, metadados/hreflang, seletor com bandeiras,
  pré-pintura e runtime de idioma, paridade estrutural, vazamento de idioma,
  strings de copiar e CSS responsivo. `ruff check` limpo nos três arquivos.
- **Suíte completa:** `.venv/bin/pytest -q` → `920 passed`.
- **QA em Chromium headless (CDP):**
  - sistema pt-BR leva `/` para `/pt-br/` e sistema en-US mantém `/`,
    redirecionando `/pt-br/` para `/`;
  - preferência manual `en-US`/`pt-BR` persiste, vence a URL do outro idioma
    e o botão `Sistema` volta a seguir o navegador; `languagechange`
    redireciona com `system`; hash preservado;
  - `localStorage` bloqueado: sem redirect no carregamento e links de
    bandeira navegam normalmente; sem JS: `Sistema` oculto, links reais
    funcionam, tema escuro e copiar oculto;
  - larguras 320/360/375/390/430/480/576/640/768/769/800/980/1024/1120/1121/
    1280/1440px nas duas páginas: sem overflow horizontal, sem sobreposição
    no header, alvos ≥44px e `scroll-padding-top` acima da altura do header;
  - screenshots nos temas escuro/claro em 1440px e 320px sem falhas visuais
    nas bandeiras/estados.
- **Ajuste extra durante a revisão:** `fix(landing): remember locale on
  modified link clicks` — cliques com Ctrl/Cmd também gravam a preferência
  para a nova aba não voltar ao idioma do sistema.
- **Docs:** `landing/README.md` reescrito para a landing bilíngue e roadmap
  de `docs/plans/landing-page.md` atualizado.
