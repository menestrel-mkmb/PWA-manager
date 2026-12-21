# Landing page do PWA Manager

Site estático da v1: pt-BR, temas escuro e claro (Sistema, Escuro ou Claro),
paleta Nord, sem build e sem dependências de runtime. O conteúdo fica em
`index.html`; `app.js` ativa o seletor de tema, as transições dos quatro atos
e os botões de copiar.

## Preview local

```bash
python3 -m http.server 8080 --directory landing
# abra http://127.0.0.1:8080
```

## Estrutura

```text
landing/
├── index.html          # conteúdo, metadados e pré-pintura do tema
├── styles.css          # tokens Nord (escuro/claro espelhados do app) + layout
├── app.js              # seletor de tema + IntersectionObserver dos atos + copiar
├── README.md
└── assets/
    ├── mark.svg
    ├── favicon.svg
    ├── favicon-32.png
    └── og.png          # 1200×630, gerado do template HTML/CSS
```

A mesma pasta publica em GitHub Pages (workflow commitado em
`.github/workflows/pages.yml`) ou Cloudflare Workers, com caminhos relativos.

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
  ficam locais. O único storage usado é a preferência funcional de tema — sem
  cookies, rede ou analytics.

## Antes de publicar

1. `canonical`, `og:url` e `og:image` já apontam para
   `https://menestrel-mkmb.github.io/PWA-manager/`; com domínio próprio,
   trocar só essas três URLs absolutas no `<head>` de `index.html`.
2. Conferir se o repositório e o README oficiais respondem 200.
3. Não usar "FOSS", "open source" ou "software livre" enquanto não houver um
   arquivo `LICENSE` na raiz do repositório.
4. Rodar os testes estáticos:

   ```bash
   pytest tests/test_landing_static.py tests/test_landing_theme_static.py
   ```

5. Abrir a página em 320, 375, 768 e 1440px, nos dois temas, com teclado,
   zoom 200%, `prefers-reduced-motion` e JavaScript desligado. No painel de
   rede deve haver só requisições locais — nenhum cookie ou analytics; o único
   storage é o `localStorage["pwm.theme"]` funcional.

## Deploy — GitHub Pages

O workflow `.github/workflows/pages.yml` publica apenas `landing/` como
artefato de Pages (`actions/upload-pages-artifact` com `path: landing` +
`actions/deploy-pages`) a cada push na `main` que toque em `landing/` ou no
próprio workflow; também roda manualmente via `workflow_dispatch`.

1. Uma vez no repositório: **Settings → Pages → Source: GitHub Actions**.
2. Fazer merge na `main` (ou rodar o workflow à mão) e conferir o run em
   **Actions**.

- URL de projeto: `https://menestrel-mkmb.github.io/PWA-manager/`
- Os caminhos relativos de `styles.css`, `app.js` e `assets/` funcionam sem
  ajuste.

## Deploy — Cloudflare Workers

Usar **Static Assets** do Workers apontando o diretório para `landing/` na
configuração do Wrangler (`assets.directory = "./landing"`); nenhum Worker
script é necessário. Com a configuração criada fora deste repositório (ou só
quando o host for escolhido), publicar com `wrangler deploy`.

Se um domínio próprio for usado, trocar apenas as URLs absolutas do `<head>`;
o resto da página continua relativo.
