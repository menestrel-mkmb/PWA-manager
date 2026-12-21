# Landing page no GitHub Pages — metadados absolutos e deploy via Actions

> **Status: IMPLEMENTADO (2026-12-20)** — branch
> `feat/landing-on-gh-pages`; commits locais por objetivo, sem push.
> **Origem:** a landing está pronta em `landing/` (estática, sem build,
> caminhos relativos), o repositório é público e o Pages ainda não foi
> ativado. Faltam as URLs absolutas do `<head>` e o deploy.
> **Escopo:** `landing/index.html`, `landing/README.md`,
> `.github/workflows/pages.yml`, `tests/test_landing_static.py` e docs. Sem
> mudanças no app, backend, API, CLI ou banco.

## 1 · Decisões fechadas

| # | Decisão |
|---|---|
| D1 | **GitHub Actions publica o artefato `landing/`**. Sem branch `gh-pages`, sem mover arquivos para a raiz e sem symlink: o Pages não segue symlinks em deploy por branch e os caminhos relativos (`./styles.css`, `./app.js`, `./assets/...`) quebrariam se resolvidos a partir da raiz. |
| D2 | **URL base** `https://menestrel-mkmb.github.io/PWA-manager/`. Só `canonical`, `og:url` e `og:image` ficam absolutos; todo o resto continua relativo. |
| D3 | **Sem build, sem Jekyll, sem `.nojekyll`**: `actions/upload-pages-artifact` envia `landing/` direto como artefato de Pages. |
| D4 | **Actions pinadas pelas majors atuais** (conferidas em 2026-12-20): `actions/checkout@v7`, `actions/configure-pages@v6`, `actions/upload-pages-artifact@v5`, `actions/deploy-pages@v5`. |
| D5 | **Gatilhos e permissões**: push na `main` com filtro `paths` (`landing/**` e o próprio workflow) + `workflow_dispatch`; `contents: read`, `pages: write`, `id-token: write`; `concurrency` grupo `pages` sem cancelar deploy em andamento; environment `github-pages`. |
| D6 | **Guarda estática**: `<link rel="canonical">` é metadado, não recurso de runtime; deixa de entrar na checagem de recursos locais e ganha assert próprio com `og:url`/`og:image`. |
| D7 | **Docs atualizadas**: `landing/README.md` descreve o workflow commitado e a ativação única; a seção do Cloudflare Workers continua válida sem mudança. |
| D8 | **Ativação única manual** (fora do repo): **Settings → Pages → Source: GitHub Actions** antes do primeiro deploy; o workflow não tenta habilitar o Pages sozinho. |

## 2 · `<head>` (`landing/index.html`)

- Trocar o comentário da linha 8 por
  `<!-- Deploy: URL absoluta do GitHub Pages; trocar aqui se usar domínio próprio. -->`.
- Adicionar `<link rel="canonical" href="https://menestrel-mkmb.github.io/PWA-manager/">`.
- Adicionar `<meta property="og:url" content="https://menestrel-mkmb.github.io/PWA-manager/">`.
- Adicionar `<meta property="og:image" content="https://menestrel-mkmb.github.io/PWA-manager/assets/og.png">`.
- Nada mais muda: favicons, CSS, JS, âncoras e links internos permanecem
  relativos.

## 3 · Workflow (`.github/workflows/pages.yml`)

```yaml
name: Deploy da landing para GitHub Pages

on:
  push:
    branches: [main]
    paths:
      - "landing/**"
      - ".github/workflows/pages.yml"
  workflow_dispatch:

permissions:
  contents: read
  pages: write
  id-token: write

concurrency:
  group: pages
  cancel-in-progress: false

jobs:
  deploy:
    runs-on: ubuntu-latest
    environment:
      name: github-pages
      url: ${{ steps.deploy.outputs.page_url }}
    steps:
      - uses: actions/checkout@v7
      - uses: actions/configure-pages@v6
      - uses: actions/upload-pages-artifact@v5
        with:
          path: landing
      - id: deploy
        uses: actions/deploy-pages@v5
```

## 4 · Testes (`tests/test_landing_static.py`)

- `_Collector`: guardar `rel="canonical"` em `self.canonical` e não incluí-lo
  em `self.resources` (o teste de recursos locais só vale para recursos de
  runtime).
- Novo teste `test_deploy_metadata_uses_github_pages_url`: `canonical` e
  `og:url` iguais à URL base do projeto e `og:image` igual a
  `<base>assets/og.png`.

## 5 · Documentação (`landing/README.md`)

- "Antes de publicar" item 1: as três URLs já apontam para o GitHub Pages;
  trocar apenas se houver domínio próprio.
- "Deploy — GitHub Pages": substituir a "opção sem arquivo de workflow" pela
  descrição do workflow commitado (gatilhos + artefato) e a ativação única
  em Settings → Pages → Source: GitHub Actions.
- "Deploy — Cloudflare Workers" e o parágrafo de domínio próprio ficam como
  estão.

## 6 · Objetivos (um commit local cada)

1. **`docs(landing): add GitHub Pages deploy plan`** — este documento.
2. **`feat(landing): set GitHub Pages metadata and guard`** —
   `landing/index.html` + `tests/test_landing_static.py`.
3. **`feat(landing): add GitHub Pages deploy workflow`** —
   `.github/workflows/pages.yml`.
4. **`docs(landing): document GitHub Pages workflow`** —
   `landing/README.md` + status/resultado deste plano.

## 7 · Verificação

- `pytest tests/test_landing_static.py tests/test_landing_theme_static.py`.
- Conferir que o YAML do workflow é válido e que o caminho `landing`
  existe.
- Após o merge (fora deste branch): ativar Settings → Pages → Source: GitHub
  Actions, conferir o run em Actions e `curl -I` 200 em `/`,
  `/styles.css`, `/app.js` e `/assets/og.png`.

## 8 · Fora de escopo

- Mudar a arquitetura do repo, mover `landing/` para a raiz ou `docs/`,
  symlinks, branch `gh-pages`.
- `twitter:image`, `.nojekyll`, `CNAME`/domínio próprio.
- Push, ativar o Pages no GitHub ou disparar o deploy real.

## 9 · Resultado (2026-12-20)

- **`<head>`:** `canonical`, `og:url` e `og:image` absolutos para
  `https://menestrel-mkmb.github.io/PWA-manager/`; `tests/test_landing_static.py`
  deixou de tratar `canonical` como recurso de runtime e ganhou
  `test_deploy_metadata_uses_github_pages_url` (3 asserts).
- **Workflow:** `.github/workflows/pages.yml` com push na `main` filtrado por
  `landing/**` + o próprio arquivo, `workflow_dispatch`, permissões de Pages,
  `concurrency` grupo `pages` e environment `github-pages`.
- **Testes:** `pytest tests/test_landing_static.py tests/test_landing_theme_static.py`
  → 25 passed; suíte completa → `910 passed`; `ruff check` limpo; YAML do
  workflow validado com PyYAML.
- **Docs:** `landing/README.md` atualizado (URLs preenchidas, workflow e
  ativação do Pages); seção do Cloudflare intacta.
- **Não executado neste branch:** ativação em Settings → Pages, push e deploy
  real — ficam para o merge na `main`.
