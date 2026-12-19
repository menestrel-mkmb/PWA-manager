# Landing page do PWA Manager

Site estático da v1: pt-BR, tema escuro, paleta Nord, sem build e sem
dependências de runtime. O conteúdo fica em `index.html`; `app.js` só ativa as
transições dos quatro atos e os botões de copiar.

## Preview local

```bash
python3 -m http.server 8080 --directory landing
# abra http://127.0.0.1:8080
```

## Estrutura

```text
landing/
├── index.html          # conteúdo e metadados
├── styles.css          # tokens Nord + layout + estados dos palcos
├── app.js              # IntersectionObserver dos atos + copiar
├── README.md
└── assets/
    ├── mark.svg
    ├── favicon.svg
    ├── favicon-32.png
    └── og.png          # 1200×630, gerado do template HTML/CSS
```

Não há configuração de host commitada: a mesma pasta publica em GitHub Pages
ou Cloudflare Workers, com caminhos relativos.

## Antes de publicar

1. Escolher o host e preencher no `<head>` de `index.html` os valores
   absolutos marcados no comentário `Deploy`: `canonical`, `og:url` e
   `og:image` (`https://SEU-HOST/assets/og.png`).
2. Conferir se o repositório e o README oficiais respondem 200.
3. Não usar "FOSS", "open source" ou "software livre" enquanto não houver um
   arquivo `LICENSE` na raiz do repositório.
4. Rodar os testes estáticos:

   ```bash
   pytest tests/test_landing_static.py
   ```

5. Abrir a página em 320, 375, 768 e 1440px, com teclado, zoom 200%,
   `prefers-reduced-motion` e JavaScript desligado. No painel de rede deve
   haver só requisições locais — nenhum cookie, storage ou analytics.

## Deploy — GitHub Pages

Opção sem arquivo de workflow no repositório: configurar **Settings → Pages →
Source: GitHub Actions** e criar um workflow que envie apenas `landing/` como
artefato de Pages (`actions/upload-pages-artifact` com `path: landing` +
`actions/deploy-pages`). Também funciona publicando o conteúdo de `landing/`
em uma branch dedicada.

- URL de projeto esperada: `https://menestrel-mkmb.github.io/PWA-manager/`
- Os caminhos relativos de `styles.css`, `app.js` e `assets/` funcionam sem
  ajuste.

## Deploy — Cloudflare Workers

Usar **Static Assets** do Workers apontando o diretório para `landing/` na
configuração do Wrangler (`assets.directory = "./landing"`); nenhum Worker
script é necessário. Com a configuração criada fora deste repositório (ou só
quando o host for escolhido), publicar com `wrangler deploy`.

Se um domínio próprio for usado, trocar apenas as URLs absolutas do `<head>`;
o resto da página continua relativo.
