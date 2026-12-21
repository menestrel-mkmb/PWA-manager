# Landing page do PWA Manager

Site estático em dois idiomas: **en-US na raiz** (`/`) e **pt-BR em
`/pt-br/`**, temas escuro e claro (Sistema, Escuro ou Claro), paleta Nord,
sem build e sem dependências de runtime. O conteúdo fica em cada
`index.html`; `styles.css` e `app.js` são compartilhados.

## Preview local

```bash
python3 -m http.server 8080 --directory landing
# inglês: http://127.0.0.1:8080/
# português: http://127.0.0.1:8080/pt-br/
```

## Estrutura

```text
landing/
├── index.html          # conteúdo en-US, metadados e pré-pintura
├── pt-br/
│   └── index.html      # conteúdo pt-BR, metadados e pré-pintura
├── styles.css          # tokens Nord (espelhados do app) + layout + seletores
├── app.js              # tema, idioma, IntersectionObserver dos atos + copiar
├── README.md
└── assets/
    ├── mark.svg
    ├── favicon.svg
    ├── favicon-32.png
    ├── og.png          # 1200×630, pt-BR
    └── og-en.png       # 1200×630, en-US
```

A mesma pasta publica em GitHub Pages (workflow commitado em
`.github/workflows/pages.yml`) ou Cloudflare Workers, com caminhos relativos
(`./` na raiz, `../` em `pt-br/`).

## Idioma

- Três estados no header, no mesmo padrão do seletor de tema: `Sistema`
  (globo wireframe), `English (US)` (bandeira dos EUA) e `Português (Brasil)`
  (bandeira do Brasil). As bandeiras são SVG inline; não há emoji, imagem
  remota ou dependência.
- Preferência em `localStorage["pwm.locale"]` (`system`, `en-US` ou `pt-BR`);
  o padrão é `system`, que resolve por `navigator.languages`/
  `navigator.language` (`pt*` → `pt-BR`, `en*` → `en-US`, fallback `en-US`).
- Um script inline no `<head>`, antes dos CSS, resolve a preferência e
  redireciona com `location.replace()` (preservando `location.hash`) quando o
  idioma resolvido difere da URL. A escolha manual persiste e vence em
  qualquer URL; clicar em `Sistema` volta a seguir o navegador
  (`languagechange` também reavalia).
- Com `localStorage` bloqueado, o redirect de carregamento é ignorado e a URL
  manda — os links de bandeira continuam navegando entre `/` e `/pt-br/`.
- Sem JavaScript, `Sistema` fica oculto e as bandeiras continuam como `<a>`
  reais (`hreflang`/`lang`) com o idioma atual marcado (`aria-current`).
- Metadados por página: `canonical`, `og:url`, `og:locale` +
  `og:locale:alternate` e `og:image`/Twitter do idioma; `hreflang` `en-US`,
  `pt-BR` e `x-default` (raiz em inglês). O título, a descrição e o OG são
  traduzidos; a página en-US aponta para `README.md` e a pt-BR para
  `README.pt-BR.md`.

## Tema

- Três estados no header (`Sistema`, `Escuro`, `Claro`), persistidos em
  `localStorage["pwm.theme"]`; o padrão é `Sistema`, que acompanha
  `prefers-color-scheme` em tempo real. Escolha manual ignora o sistema.
- Um script inline no `<head>`, antes dos CSS, resolve o tema e o
  `meta[name="theme-color"]` na primeira pintura (sem flash). O seletor só é
  exibido quando o `app.js` inicializa.
- Sem JavaScript a página permanece no tema escuro, com o seletor oculto.
- Os tokens semânticos de cor/estado/sombra são espelhados de
  `ui/theme.css` (mesmos valores nos dois temas); tokens de layout e palco
  ficam locais. O único storage usado são as preferências funcionais de tema e
  idioma — sem cookies, rede ou analytics.

## Copiar

Os botões de copiar nascem ocultos e só aparecem com JavaScript. O feedback
(rótulo "copiado", sucesso e falha) vem de `data-copied-label`, `data-copy-ok`
e `data-copy-fail` em cada botão, no idioma da página; o `app.js` não contém
texto fixo de idioma.

## Antes de publicar

1. `canonical`, `og:url`, `og:image` e `hreflang` já apontam para
   `https://menestrel-mkmb.github.io/PWA-manager/` nas duas páginas; com
   domínio próprio, trocar só essas URLs absolutas no `<head>` de cada
   `index.html`.
2. Conferir se o repositório e os READMEs oficiais respondem 200.
3. Não usar "FOSS", "open source" ou "software livre" enquanto não houver um
   arquivo `LICENSE` na raiz do repositório.
4. Rodar os testes estáticos:

   ```bash
   pytest tests/test_landing_static.py tests/test_landing_theme_static.py \
          tests/test_landing_i18n_static.py
   ```

5. Abrir as duas páginas em 320, 375, 480, 768, 1024 e 1440px, nos dois
   temas, com teclado, zoom 200%, `prefers-reduced-motion` e JavaScript
   desligado. No painel de rede deve haver só requisições locais — nenhum
   cookie ou analytics; os únicos storages são `localStorage["pwm.theme"]` e
   `localStorage["pwm.locale"]`.

## Deploy — GitHub Pages

O workflow `.github/workflows/pages.yml` publica apenas `landing/` como
artefato de Pages (`actions/upload-pages-artifact` com `path: landing` +
`actions/deploy-pages`) a cada push na `main` que toque em `landing/` ou no
próprio workflow; também roda manualmente via `workflow_dispatch`.

1. Uma vez no repositório: **Settings → Pages → Source: GitHub Actions**.
2. Fazer merge na `main` (ou rodar o workflow à mão) e conferir o run em
   **Actions**.

- URL de projeto: `https://menestrel-mkmb.github.io/PWA-manager/` (inglês) e
  `https://menestrel-mkmb.github.io/PWA-manager/pt-br/` (português)
- Os caminhos relativos de `styles.css`, `app.js` e `assets/` funcionam sem
  ajuste.

## Deploy — Cloudflare Workers

Usar **Static Assets** do Workers apontando o diretório para `landing/` na
configuração do Wrangler (`assets.directory = "./landing"`); nenhum Worker
script é necessário. Com a configuração criada fora deste repositório (ou só
quando o host for escolhido), publicar com `wrangler deploy`.

Se um domínio próprio for usado, trocar apenas as URLs absolutas do `<head>`
nas duas páginas; o resto continua relativo.
