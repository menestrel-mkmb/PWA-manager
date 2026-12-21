# Resync de docs, screenshots e OG pós-PR #12/#13

> **Status: IMPLEMENTADO (2026-12-20)** — branch `docs/resync-post-worker`,
> commits locais por objetivo, sem push.
> **Origem:** a `main` (`555bdf9`) já integrou o logo/favicons novos (PR #12)
> e a landing no GitHub Pages (PR #13), mas `landing/assets/og.png`, os
> screenshots do README e alguns textos ainda estão no estado anterior.
> **Escopo:** `landing/assets/og.png`, `landing/index.html` (metadado),
> `docs/screenshots/`, `README.md`, `README.pt-BR.md`,
> `tests/test_landing_static.py` e este plano. Sem mudanças no app, backend,
> API, CLI, banco ou assets de marca (já sincronizados).

## 1 · Decisões fechadas

| # | Decisão |
|---|---|
| D1 | **Screenshots canônicos = 11 arquivos**: `01-dashboard-pt-br.png`, `02-login-en-us.png`, `03-dashboard-en-us.png`, `04-persona-family-en-us.png`, `05-current-state-en-us.png`, `06-scripts-catalog-en-us.png`, `07-script-detail-en-us.png`, `08-addons-catalog-en-us.png`, `09-addon-detail-en-us.png`, `10-security-en-us.png`, `11-dashboard-light-pt-br.png`. Remover os 6 aliases PT duplicados e renomear `10-seguranca-en-us.png` para `10-security-en-us.png`; os dois READMEs apontam para o conjunto canônico. |
| D2 | **Capturas novas** via sandbox `demo/` + Chromium/ChromeDriver headless: viewport 1440×900, `deviceScaleFactor=2` (PNG 2880×1800), tema escuro em 01–10 e claro em 11; UI em `pt-BR` em 01 e 11 e `en-US` em 02–10, com o locale fixado explicitamente em `localStorage["pwm.locale"]` para o seletor mostrar a bandeira ativa. |
| D3 | **`og.png` 1200×630** redesenhado com o mark novo, wordmark, headline atual ("Abra o trabalho. Feche o resto.") e legenda alinhada ao `og:description` ("Seus aplicativos do Firefox, separados por contexto. Launchers ocultos e Profiles cifrados em repouso."), nos tokens Nord da landing. |
| D4 | **URL canônica de clone = HTTPS** (`https://github.com/menestrel-mkmb/PWA-manager.git`): a landing e o prompt de IA já usam HTTPS e o teste estático proíbe `git@github.com`; os READMEs passam a usar HTTPS em produção e desenvolvimento. |
| D5 | **Limpeza de copy**: remover o aviso duplicado em português do topo do `README.md`; atualizar a descrição do seletor de idioma para `Sistema / PT / EN` nos dois READMEs; unificar a `meta description` da landing com o `og:description` ("Local, sem nuvem e para Linux."). |
| D6 | **Guarda de paridade**: teste estático compara bytes de `mark.svg`, `favicon.svg` e `favicon-32.png` entre `ui/assets/` e `landing/assets/` para evitar nova divergência. |

## 2 · Fora de escopo

- Alterar `ui/`, `pwm/`, `adapter/`, `demo/`, scripts de instalação ou workflow.
- Redesenhar a landing ou mudar seu tema/seções.
- Editar planos históricos (`docs/plans/demo.md`, `docs/plans/ui-nord-theme.md`, etc.).
- Commitar script temporário de captura ou `og` template; artefatos de geração ficam em `/tmp/opencode`.
- Fazer push.

## 3 · Objetivos (um commit local cada)

1. **`docs(plans): add docs resync post-worker plan`** — este documento.
2. **`fix(landing): refresh social preview`** — novo `landing/assets/og.png` + `meta description` alinhada em `landing/index.html`.
3. **`docs(readme): refresh screenshots and remove duplicate aliases`** — regenerar os 11 screenshots canônicos, remover os 6 aliases PT e `10-seguranca-en-us.png`, atualizar links/alt nos dois READMEs.
4. **`docs(readme): align clone URL and switcher wording`** — clone HTTPS nos dois READMEs, aviso duplicado removido, texto do seletor (Sistema/PT/EN).
5. **`test(landing): guard brand asset parity`** — teste de igualdade dos assets de marca `ui` × `landing`.
6. **`docs(plans): record docs resync results`** — status/resultado deste plano.

## 4 · Critérios de aceite

- `docs/screenshots/` contém exatamente os 11 PNGs canônicos, todos 2880×1800.
- Todos os screenshots mostram o logo novo, o seletor de idioma com globo `Sistema` e os toggles arredondados; 01/11 em pt-BR, 02–10 em en-US; 11 no tema claro.
- `landing/assets/og.png` tem 1200×630, mark novo e legenda atual; nenhuma referência ao logo antigo ou à frase antiga "O que não está em uso fica oculto — e cifrado no disco.".
- Nenhum link de screenshot nos READMEs aponta para arquivo ausente; ambos usam os mesmos nomes canônicos.
- Os dois READMEs usam apenas HTTPS no clone; `README.md` sem aviso duplicado; seletor descrito como Sistema/PT/EN.
- `pytest tests/test_landing_static.py tests/test_landing_theme_static.py tests/test_ui_theme_static.py tests/test_ui_static.py` verde; `ruff check` nos arquivos tocados verde.

## 5 · Resultado

- **IMPLEMENTADO (2026-12-20)** na branch `docs/resync-post-worker`, sem push.
- Commits: `23b3649` (este plano), `06f8694` (OG + `meta description`),
  `ef51198` (11 screenshots canônicos, remoção dos 6 aliases e rename do 10),
  `dde3474` (clone HTTPS + copy dos READMEs), `e62618b` (guarda de paridade).
- `docs/screenshots/`: 11 PNGs 2880×1800 via `demo/run.sh` + Chromium 159 /
  ChromeDriver headless (1440×900 @2x); 01/11 pt-BR (11 no tema claro), 02–10
  en-US no tema escuro; logo novo, globo `Sistema` e toggles arredondados.
- `landing/assets/og.png`: 1200×630 RGB com mark novo, headline e legenda
  atual; `meta description` da landing igual ao `og:description`.
- Testes: `pytest tests/test_landing_static.py tests/test_landing_theme_static.py tests/test_ui_theme_static.py tests/test_ui_static.py`
  verde; `ruff check tests/test_landing_static.py` verde.
- Sem migrações; scripts temporários de captura/OG ficaram só em
  `/tmp/opencode` (não versionados) e `.demo/` segue ignorado.
