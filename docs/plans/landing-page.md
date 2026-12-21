# Landing page do PWA Manager — v1

> **Status: IMPLEMENTADO (2026-12-19)** — branch `feat/landing-page`;
> commits locais por objetivo; sem push. Publicação e URLs absolutas de
> `canonical`/OG ficam pendentes da escolha entre GitHub Pages e Cloudflare
> Workers.
> **Origem:** pedido do usuário para uma landing pública que explique o que o
> PWA Manager soluciona, com copy para público técnico e leigo e ligação
> futura (v2) com um curso de higiene e segurança na internet.
> **Escopo:** somente `landing/` e teste estático próprio. Nenhuma alteração em
> `ui/`, `pwm/`, `adapter/` ou no instalador.

## 1 · Contexto e decisões fechadas

O PWA Manager é um serviço local para Linux (`systemd --user` + `firefoxpwa`)
que agrupa PWAs em **Personas**, oculta launchers de contextos desligados e
cifra os **Profiles** inativos em repouso. A v1 é uma página estática,
separada do app, em pt-BR e tema escuro.

| # | Decisão |
|---|---|
| D1 | **Público misto**: leigo entende o valor e os limites; a instalação é oferecida só a quem tem Linux e terminal. |
| D2 | **v1 sem curso e sem instalador facilitado**: não há URL pública do curso nem feature de instalação amigável; ambos ficam na v2. O CTA único é instalar no Linux via GitHub/quickstart. |
| D3 | **Verdade primeiro**: a página só afirma o que o produto faz. Cada ato tem um limite curto e há o bloco consolidado "O que o PWA Manager não faz". |
| D4 | **Narrativa linear em quatro atos**: (1) fim do expediente; (2) documento de origem desconhecida; (3) dois Figmas, dois contextos; (4) documento esperado de remetente novo. O mesmo gesto — desligar Personas — se repete. |
| D5 | **Os cenários 2 e 4 são acessados dentro de um PWA** (webmail, Drive, Docs), em Persona separada, com as outras desligadas. O PWA Manager não analisa documentos, não é sandbox e não impede cookie hijack no Profile ativo. |
| D6 | **Visual**: paleta Nord oficial como fonte única de cor, tema escuro apenas (tema claro na v2), sans de sistema, mark SVG próprio e palcos ilustrativos em HTML/CSS (sem screenshots da UI atual, ainda em Bootstrap azul). |
| D7 | **Movimento**: cada ato tem palco próprio que muda de estado uma vez ao entrar na viewport, sem scroll-jacking; `prefers-reduced-motion` e ausência de JS mostram o estado final. |
| D8 | **Privacidade**: v1 100% estática, sem cookies, storage, analytics, fontes remotas ou CDN. Para a v2 ficam permitidos cookies funcionais e recursos remotos com fallback local. |
| D9 | **Portabilidade**: `landing/` sem acoplamento de host e com caminhos relativos; deploy documentado para Cloudflare Workers e GitHub Pages, sem config de host commitada agora. |
| D10 | **Licença pendente**: o repo está público, mas sem `LICENSE`; a v1 aponta para o GitHub e não usa "FOSS", "open source" ou "software livre". |
| D11 | **Idioma**: pt-BR primeiro, com marcação e conteúdo preparados para en-US na v2 (en-US será o idioma principal no futuro). |

## 2 · Fora de escopo / não fazer

- Não alterar `ui/`, `pwm/`, `adapter/`, `scripts/`, README ou tema do app.
- Não criar CTA de curso, lista de espera, formulário, analytics ou captura de
  e-mail; não prometer instalador facilitado nem Windows/macOS.
- Não usar screenshots da UI atual, logotipos de terceiros, imagens geradas ou
  bibliotecas externas.
- Não adicionar workflow/wrangler config até o host ser escolhido.
- Não rodar migrações, seeds, demo destrutivo nem tocar em dados/perfis reais.
- Não commitar `tmp/`, `.demo/`, secrets ou artefatos ignorados. Não fazer push.

## 3 · Arquitetura

```text
landing/
├── index.html
├── styles.css
├── app.js
├── README.md
└── assets/
    ├── mark.svg
    ├── favicon.svg
    ├── favicon-32.png
    └── og.png
```

- HTML/CSS/JS puro, sem build e sem dependências de runtime. Conteúdo no HTML;
  JS apenas como melhoria progressiva (transições dos atos e copiar).
- Caminhos relativos em tudo que é interno. `canonical`, `og:url` e `og:image`
  absolutos ficam pendentes da escolha de host/domínio.

## 4 · Sistema visual

### 4.1 Cores (Nord oficial, por papel)

| Papel | Token | Hex | Regra |
|---|---|---|---|
| Fundo | `--bg` | `nord0 #2E3440` | Fundo da página |
| Superfície | `--surface` | `nord1 #3B4252` | Painéis e palcos |
| Superfície elevada | `--surface-2` | `nord2 #434C5E` | Hover/estado; não usar texto pequeno em `nord8` aqui (4,31:1) |
| Borda | `--border` | `nord3 #4C566A` | Traço/decorativo; nunca texto (1,69:1 sobre `nord0`) |
| Texto primário | `--text` | `nord6 #ECEFF4` | Títulos e corpo (10,84:1 sobre `nord0`) |
| Texto secundário | `--text-2` | `nord5 #E5E9F0` | Corpo auxiliar (10,26:1) |
| Texto apagado | `--text-muted` | `nord4 #D8DEE9` | Legendas e metadados (9,25:1) |
| Ativo/link | `--accent` | `nord8 #88C0D0` | Links e contexto ativo (6,24:1 sobre `nord0`; 5,03:1 sobre `nord1`) |
| Hover/destaque | `--accent-2` | `nord7 #8FBCBB` | Hover do CTA e detalhes |
| Traço/selo | `--accent-deep` | `nord10 #5E81AC` | Ícones e traços; nunca fundo com texto `nord6` (3,50:1) |
| Limite/atenção | `--limit` | `nord13 #EBCB8B` | Notas de limite (8,00:1) |
| Seguro/ok | `--ok` | `nord14 #A3BE8C` | Estados concluídos (6,13:1) |
| Perigo | `--danger` | `nord11 #BF616A` | Ícone/borda; texto sempre em `nord6` |

- CTA primário: fundo `nord8`, texto `nord0`, hover `nord7`.
- Foco visível (3px, offset) em `nord8`/`nord6`; alvos de toque ≥ 44px.
- `color-scheme: dark`; tokens semânticos prontos para o tema claro da v2.

### 4.2 Tipografia, layout e marca

- Sans de sistema em todo o site (sem fonte externa); monoespaçada de sistema
  para comandos e rótulos funcionais.
- H1 fluido (`clamp` ~2.75–5.5rem), entrelinha ~0.98, tracking apertado;
  corpo ~1.05–1.2rem, entrelinha 1.6, largura máxima ~62ch.
- Container ~1200px; atos em duas colunas (texto + palco), empilhando no
  mobile. Superfícies planas, borda 1px, raio contido, sem brilho neon.
- Mark SVG: três janelas/contextos empilhados — um ativo em `nord8`, dois
  apagados em `nord2`/`nord3` — + wordmark "PWA Manager". Favicon derivado.
- `og.png` 1200×630 com mark, wordmark e "Abra o trabalho. Feche o resto.".

## 5 · Seções e copy

### Header
Marca + âncoras **Atos**, **Como funciona**, **O que não faz**, **Instalar**,
**GitHub ↗**. No mobile: marca + CTA "Instalar".

### Hero
- **H1**: Abra o trabalho. Feche o resto.
- **Subhead**: "O PWA Manager organiza seus PWAs — os aplicativos instalados
  pelo Firefox — em Personas. Ao desligar uma Persona, os launchers somem do
  menu e os Profiles daquele contexto ficam cifrados em repouso. No seu
  computador, sem nuvem."
- **CTA**: "Instalar no Linux" → `#instalar`; secundário "Ver no GitHub ↗".
- **Requisitos visíveis**: Linux · systemd `--user` · `firefoxpwa`.
- **Palco**: menu estilizado com contextos "Trabalho" (ativo) e "Pessoal"
  (selado), marcado como ilustração.

### Quatro atos — abertura
"Quatro situações, o mesmo gesto." + "Desligar o que não é daquele momento."

1. **Fim do expediente** — Persona Trabalho desligada: launchers somem na
   hora; Profiles fechados são cifrados com AES-256-GCM em repouso, mesmo sem
   partição criptografada; "Cifra ao sair" tranca ao encerrar a sessão.
   **Limite:** troca manual, sem horário; PWA aberto adia a cifragem do
   Profile (launcher some na hora; cifragem fica pendente até fechar).
2. **Documento de origem desconhecida** — abrir dentro de um PWA (webmail,
   Drive, Docs) em Persona separada, com as pessoais desligadas; as outras
   Personas ficam ocultas e cifradas.
   **Limite:** não analisa o documento, não bloqueia links, não é sandbox; o
   Profile de triagem ativo continua disponível.
3. **Dois Figmas, dois contextos** — Figma da empresa e pessoal em Personas e
   Profiles diferentes; só o launcher da Persona ativa aparece, o outro fica
   cifrado.
   **Limite:** não sabe qual conta está logada dentro do app; com as duas
   Personas ativas, os dois launchers ficam disponíveis.
4. **O documento esperado, de remetente novo** — documento do cartório
   esperado, remetente novo: desligar Personas sensíveis (banco, e-mail
   pessoal, trabalho) antes de abrir no contexto de triagem.
   **Limite:** não detecta phishing, não verifica remetentes, não impede
   cookie hijack no Profile ativo; reduz o alcance porque as outras Personas
   não estão disponíveis nem legíveis em repouso. É uma camada, não a única.

### Como funciona
Quatro passos: **Agrupe** → **Ligue ou desligue** → **Feche para selar** → **Só
sua chave abre**. Bloco "O detalhe técnico": AES-256-GCM nos Profiles,
SQLCipher no banco, metadados selados, PBKDF2-SHA256 (600 mil iterações),
chave de 32 bytes só em RAM, sessão `HttpOnly` (TTL padrão 15 min), serviço
`systemd --user` sem `sudo`, loopback, sem conta/nuvem.

### O que o PWA Manager não faz
"Ele é uma camada de segurança para seus PWAs do Firefox — não a única."

- Não é antivírus nem sandbox; não inspeciona documentos, links, e-mails ou
  anexos.
- Não impede cookie hijack nem outras falhas dentro do Profile ativo e
  desbloqueado.
- Não é gerenciador de senhas nem cofre de arquivos; não cifra arquivos fora
  dos Profiles gerenciados nem a partição inteira (usar criptografia de disco).
- Não isola a navegação comum do Firefox fora dos PWAs do `firefoxpwa`.
- Não escolhe a conta certa dentro de um app; duas Personas ativas com o mesmo
  PWA deixam os dois launchers disponíveis.
- Não troca Personas por horário; a troca é manual, com "Cifra ao sair" ao
  encerrar a sessão.
- Não é navegador nem instalador de PWAs; gerencia os PWAs já existentes no
  `firefoxpwa`.
- Não roda em Windows ou macOS nesta versão; requer Linux com
  `systemd --user` e `firefoxpwa`.

### Instalação (`#instalar`)
Requisitos (Linux com `systemd --user`, Python 3.11+, `git`, `firefoxpwa` no
`PATH`), aviso de que as senhas nascem no primeiro acesso em
`http://127.0.0.1:8765`, bloco copiável com clone HTTPS:

```bash
git clone https://github.com/menestrel-mkmb/PWA-manager.git
cd PWA-manager
./scripts/install-service.sh
```

Link para o `README.pt-BR.md` e bloco copiável "Instalar com ajuda de uma IA":
prompt que manda conferir pré-requisitos, seguir só o README oficial, listar
um comando por vez e esperar confirmação, com aviso de que a IA pode errar.

### Rodapé
Marca, "Seus aplicativos do Firefox, separados por contexto.", links GitHub,
README e "Voltar ao topo". Sem selo FOSS e sem promessas futuras.

## 6 · Comportamento, acessibilidade e performance

- Estado final dos palcos no HTML/CSS. Script mínimo no `<head>` adiciona
  `.js` antes da pintura; `IntersectionObserver` dispara a transição uma vez
  por ato. Sem JS ou com `prefers-reduced-motion`, estado final direto.
- Transições só em `opacity`/`transform`, 400–600ms, sem loop/scroll-jacking.
- Botões de copiar ativados por JS (sem botão morto sem JS), confirmação em
  `aria-live="polite"`, fallback de seleção; texto sempre visível e selecionável.
- `lang="pt-BR"`, skip link, um `<h1>`, landmarks, hierarquia de títulos,
  palcos decorativos com legenda visível "Ilustração", foco visível, alvos
  ≥ 44px, zoom 200%, matriz 320/375/768/1280/1440px.
- Zero requisições a terceiros; sem cookies, analytics ou storage na v1;
  `theme-color #2E3440`, title e description focados em separar contextos,
  ocultar launchers e cifrar Profiles em repouso.

## 7 · Objetivos (um commit local cada)

1. **Plano** — este documento.
2. **Base estática, Nord e hero** — `landing/index.html`, `styles.css`,
   assets de marca/favicon e header/hero/palco inicial.
3. **Quatro atos** — narrativa linear, palcos em HTML/CSS, notas de limite e
   `app.js` com observer e estados finais acessíveis.
4. **Mecanismo, limites, instalação e rodapé** — seções restantes, bloco
   técnico, prompt de IA, copiar e metadados/OG.
5. **Documentação e testes** — `landing/README.md` com preview/deploy,
   `tests/test_landing_static.py` e checklist final.

## 8 · Verificação

- `python3 -m http.server 8080 --directory landing` para preview.
- Teste estático (`pytest tests/test_landing_static.py`) cobrindo: links
  oficiais, ausência de recursos remotos/cookies/analytics, presença dos quatro
  atos e limites, ausência de "FOSS/open source" e de promessas proibidas,
  assets referenciados existentes.
- Navegador: matriz de viewports, teclado, zoom 200%, `prefers-reduced-motion`,
  JS desligado, sem overflow horizontal, contraste medido, painel de rede sem
  terceiros e sem erros de console.
- Checklist de lançamento: GitHub/README 200; links internos e âncoras; sem
  menção a FOSS enquanto não houver `LICENSE`; sem promessa de curso ou
  instalador facilitado; `canonical`/OG absolutos só quando o host for escolhido.

### Resultado da verificação (2026-12-19)

- `pytest tests/test_landing_static.py`: **13 testes passando**; suíte completa:
  **889 testes passando**; `ruff check tests/test_landing_static.py` limpo.
- Preview local em Chromium headless: sem overflow horizontal em
  320/375/390/768/1024/1280/1440px (inclusive com o bloco de IA aberto);
  `IntersectionObserver` dispara os quatro atos uma vez; `prefers-reduced-motion`
  mostra o estado final sem armar transições; botões de copiar funcionam com
  confirmação e reset; detalhes de IA abre por clique; sem erros de console.
- Rede: apenas `styles.css`, `app.js` e `assets/mark.svg` locais; sem cookies,
  `localStorage` ou `sessionStorage`; âncoras internas e ícones SVG resolvem;
  GitHub e README oficiais respondem 200.
- Pendências de lançamento (não bloqueiam o código): escolher host e preencher
  `canonical`/`og:url`/`og:image`; adicionar `LICENSE` antes de qualquer selo
  FOSS; validação visual em navegador real com leitor de tela fica para o QA
  humano.

## 9 · Mapa da v2 (não implementar agora)

| Item | Depende de | Observação |
|---|---|---|
| CTA e caminho do curso | URL pública do curso | Segundo caminho explícito; curso é camada educacional |
| CTA de instalação facilitada | Plano separado da feature de instalação amigável | Não vira dependência da v1 |
| Selo FOSS / licença no rodapé | Arquivo `LICENSE` no repo | Antes disso, só link para o GitHub |
| Windows | Roadmap do produto | Landing só menciona quando existir suporte |
| Cookies funcionais, CDN/fontes remotas | Necessidade real da v2 | Permitidos com fallback local; sem rastreamento |
| Screenshots reais da UI | App adotar o tema Nord | Hoje a UI está em Bootstrap azul |

O tema claro (`Sistema`/`Escuro`/`Claro`) e os tokens espelhados do app foram
entregues fora desta v2 em `docs/plans/landing-page-dark-light.md`. A versão
en-US na raiz (pt-BR em `/pt-br/`), com seletor de idioma
`Sistema`/bandeiras, OG próprio e strings de copiar fora do JS, foi entregue
em `docs/plans/landing-page-i18n.md`.
