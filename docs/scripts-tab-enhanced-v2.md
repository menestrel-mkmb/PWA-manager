# v2 — Plano A: storage de add-ons (uBlock) · Plano B: conflitos de prefs

> Status: **implementado (2026-10-06)**. Plano B (doctor + badge de conflito)
> e Plano A (storage de add-ons: export/import/rollback/verify/status) já
> entregues; API/UI do Plano A ficam para fase 2 (ver "Abertos").
> Pré-requisitos: v1 (aba Scripts,
> `docs/scripts-tab.md`) e v1.1 (portabilidade + cards,
> `docs/scripts-tab-enhanced.md`) já implementadas.
> **Etapa 8 — Add-ons em cards (catálogo → detalhe)**: implementado
> (2026-10-08); ver seção "Etapa 8" abaixo (decisão A7 em
> `docs/addon-tab.md`).
> **Delta (docs/sidebar-reimagined.md, 2026-10-08)**: menu lateral por
> seção — `AddonsSidebar`/`ScriptsSidebar` com entrada fixa "Catálogo"; o
> dropdown secundário do detalhe de add-on foi **removido** (trechos da
> Etapa 8 ajustados abaixo).
> **Delta (docs/addons-ui-v2.md, 2026-10-08)**: instalação de add-on por
> **seed** (`seed_install`/`uninstall_seed`, schema IDB Gecko real) deixa de
> ser "fase futura" — UI/API v2.2 em dois grupos com rollback de stage 0.

## Contexto

### Evidências da investigação (2026-10-05, leitura read-only)

**Storage de add-ons:**

- O padrão de configuração de extensão WebExtensions é `browser.storage.*`
  (permission `"storage"`) — **não** about:config. O caso "vindo de fora" é
  só `storage.managed` (policies + `managed_schema` do addon).
- No disco do Firefox, `storage.local` vira IndexedDB por perfil:
  `<profile>/storage/default/moz-extension+++<UUID>/idb/*.sqlite` (+ `.files/`
  para blobs externos). O `<UUID>` vem da pref `extensions.webextensions.uuids`
  (**por perfil**, perfil DeepSeek: `uBlock0@raymondhill.net → dd5233b1-…`).
- uBlock Origin (perfil DeepSeek): store `storage-local-data` com **37 chaves**:
  - **28 de configuração** (JSON-ish: `selectedFilterLists`, `userFilters`,
    `userSettings`, …) — o que interessa replicar;
  - **9 com blob externo** (`file_ids` → `/cache/*`, `/filters/*`, ex.
    `/cache/easylist`, ~25 MB total) — **cache** que o addon rebaixa/recompila.
- As chaves de IDB no sqlite são ofuscadas **byte −1** (`0dbdif0fbtzmjtu` →
  `/cache/easylist`) — heurística confirmada nos dados.
- Infra de presença **já existe**: `runtime/distribution/policies.json`
  (LibreWolf) traz `ExtensionSettings` com `uBlock0@raymondhill.net` =
  `normal_installed` + `install_url` AMO; o template do firefoxpwa já tem
  `extensions/*.xpi` (uBlock + langpacks); `extensions.json` de cada perfil
  expõe `defaultLocale.name` ("uBlock Origin", "Brazilian Portuguese
  Dictionary") — referência de nome pronta.

**Conflitos de prefs (varredura read-only nos 90 sites + template):**

| Checagem | Resultado |
|---|---|
| Chave duplicada com valores diferentes dentro de um `user.js` | **0** em 91 arquivos |
| Mesma chave em 2+ scripts com valores diferentes | **0** em 4 scripts |
| Matriz script×perfil (`status_prefs`) | **0 divergent**; `missing` 1–2 (perfis pós-lote) |

**Gaps do check atual** (`pwm/userjs.py`):

1. `status_prefs` (`:93`) lê o valor da **última linha** de cada chave
   (semântica last-wins do Firefox) — uma linha antiga conflituosa no meio do
   arquivo é invisível; e `set_prefs` (`:141`) substitui só a **última**
   ocorrência → sobras antigas permanecem.
2. Colisão entre scripts (A e B disputam chave K) não é fator — aplicam-se a
   sites diferentes (decisão B3).
3. Apply em `divergent` sobrescreve silenciosamente (`_mutate` só pula
   `unavailable`) — **ok por decisão B3**.

### Decisões (confirmadas com o usuário)

| # | Decisão |
|---|---|
| A1 | **Rollback garantido por backup raw**: todo import grava primeiro cópia byte a byte do diretório do store (`idb/` + `.files/` + `-wal/-shm`) em `BACKUP_DIR/addon-store/<profile>/<addon>/<ts>/` com manifest+hash; rollback = restaurar bytes crus — **nunca passa por decode**. |
| A2 | **Cache separado**: chaves com blob externo (`file_ids`, 9 chaves `/cache/*`+`/filters/*`) são cache que o uBlock regenera → export **não** as carrega; entram em `skipped: [{key, reason: "cache-blob"}]` no envelope (estado declarado, nunca truncamento mudo); import não escreve nem apaga os blobs (o addon recompila). |
| A3 | Import tem **verificação obrigatória** (re-leitura + decode + compare canônico contra o envelope): ok → `verified`; falha → **rollback automático** → `failed(reason)` visível. Nunca sucesso silencioso. |
| A4 | Export/import trabalham sobre **decode/encode do subconjunto** do structured clone do Gecko (string/number/bool/null/array/object/Date). Tipo fora do subconjunto ⇒ export **failed** com a chave listada. |
| A5 | Estado do ciclo de vida por (perfil × addon) em arquivo (`DATA_DIR/addon-state.json`), sem migração de schema; superfícies: CLI primeiro, API/UI depois (ver "Abertos"). |
| B1 | **Todas as chaves de `user.js` devem ser checadas**: o doctor varre todos os arquivos e todas as chaves (duplicata interna com valores divergentes = conflito); o status por site já compara **todas** as chaves do script contra o arquivo (`status_prefs`). |
| B2 | Indicação mínima na UI: (a) no site que já tem outra config, o badge passa a indicar **conflito** (status `divergent` inalterado, só o texto); (b) se a seleção contém ≥1 site em conflito (inclusive ao marcar "Selecionar todos"), aparece **"conflito detectado"** ao lado do botão de aplicar. |
| B3 | Sobrescrever com o aviso visível é aceito (usuário está testando); script 1 no site X e script 2 no site Y pode coexistir mesmo conflitando entre si — **sem bloqueio, sem matriz cross-script obrigatória, sem contador de sobrescrita**. |

---

## Plano A — storage de add-ons com ciclo de vida demonstrável

### A-1 · Formato do envelope

```json
{
  "format": "pwm-addon-storage",
  "version": 1,
  "addon_id": "uBlock0@raymondhill.net",
  "addon_name": "uBlock Origin",
  "source_profile": "01KVATX7SSE5Z7Z0T58RSPB0E3",
  "captured_at": "2026-10-06T00:00:00+00:00",
  "keys": {
    "userSettings": { "...": "..." },
    "userFilters": "…"
  },
  "skipped": [
    { "key": "/cache/easylist", "reason": "cache-blob" }
  ]
}
```

- `keys`: 28 chaves de config (decode do structured clone, subconjunto A4);
  valor `Date` vira wrapper `{"$date": "<ISO>"}` (roundtrip no encoder);
- `skipped`: só cache (A2) — export continua `ok` com aviso impresso
  (`N chave(s) de cache ignorada(s)`); estado registra `exported (partial)`;
- tipo fora do subconjunto ⇒ **export failed** listando a chave (ciclo de
  vida demonstra a falha, requirement central).

### A-2 · Export (leitura/decode) — `pwm/addons.py` (módulo novo)

1. Resolver store: ler `extensions.webextensions.uuids` do perfil de
   referência → `<UUID>` do addon → `storage/default/moz-extension+++<UUID>/`;
2. perfil deve existir e **não estar em uso** (`profiles_io.is_profile_in_use`
   — guarda dos add-ons; os scripts deixaram de usá-lo, veja
   `docs/refactor-async-life-cycles.md` §2.3); em uso ⇒ erro claro
   (o Firefox pode reescrever `extensions.json` ao fechar);
3. abrir `idb/*.sqlite` em `mode=ro&immutable=1` (nunca escrever no store de
   origem); decodificar `object_data`: chave = bytes −1, valor = structured
   clone (subconjunto A4); `file_ids != ''` ⇒ vai para `skipped` (A2);
4. montar envelope → arquivo.

CLI: `pwm addon export <addon_id> [--profile REF] [-o arquivo.json]`
(default `./<addon-id>.json`; `-` = stdout, padrão da família script).

### A-3 · Import (backup → write → verify → estados) — implementado

1. Valida envelope (`format`/`version`/`addon_id`) — erro = `AddonError`
   (converte em 400 na API, mesmo espelho de `ScriptError`);
2. alvo: perfil existe + fechado (guard idêntico ao apply de scripts);
3. **backup raw primeiro (A1)**: copia o diretório inteiro
   `moz-extension+++<UUID>` → `BACKUP_DIR/addon-store/<profile>/<addon>/<ts>/`
   + `manifest.json` (hash sha256 por arquivo, tamanho, firefox version,
   hash do envelope importado);
4. escrever: upsert das chaves de `keys` em `object_data` (encoder do
   subconjunto); blobs de cache intocados;
5. **verificação (A3)**: reabrir, re-decodificar, comparar canônico contra o
   envelope: ok → `verified`; falha → **restaurar o backup raw
   automaticamente** ⇒ estado `failed(reason)` + mensagem com o detalhe;
6. estado registrado em `DATA_DIR/addon-state.json`.

CLI:

- `pwm addon import <arquivo.json> --profile <ID>` (imprime estado final);
- `pwm addon rollback <profile> [--addon ID] [--to <ts> | --latest]`
  (restaura bytes crus, re-verifica hash do manifest);
- `pwm addon verify <profile> <addon_id>` (re-read + compare;
  `failed` ⇒ sugere rollback);
- `pwm addon status` (tabela dos estados por perfil × addon).

### A-4 · Ciclo de vida (estados)

```
never → exported → imported-unverified → verified
            ↘ failed(reason) ─ auto-rollback → rolled-back
```

- `imported-unverified` é transitório (só existe entre passo 4 e 5);
- qualquer passo que lance exceção **antes** do write ⇒ backup existe mas
  store intacto ⇒ estado `failed` sem rollback necessário (não confundir
  com `rolled-back`);
- activity log registra cada transição (`addLog`/CLI print no padrão da casa).

### A-5 · Testes

- fixtures: store IDB sintético (sqlite pequeno criado no teste com as
  tabelas `object_store`/`object_data` no formato observado) → roundtrip
  export→import→verify; chaves com `file_ids` ⇒ `skipped`;
- import: backup raw criado antes da escrita (hash conferido); verificação
  forçada a falhar (mutar envelope depois do write) ⇒ rollback automático e
  estado `failed`; rollback manual `--latest` restaura byte a byte;
- export de perfil em uso ⇒ erro; envelope com tipo fora do subconjunto ⇒
  export failed com a chave;
- 401/400 na API (quando existir), exit 1 na CLI.

## Implementação (2026-10-06)

| Entrega | Onde |
|---|---|
| Codec Snappy + subconjunto SM (decode/encode/canonical) | `pwm/addons.py` (snappy puro Python, sem dependência nova) |
| Backup raw + restore byte-exata (A1) | `pwm/addons.py` (`backup_store`/`restore_backup`; árvore = caminhos relativos ao perfil) |
| Estados (A4/A5) | `DATA_DIR/addon-state.json` (`record_state`/`status_rows`; histórico das últimas 20 transições) |
| CLI `pwm addon` (A2/A3) | `export`/`import`/`rollback`/`verify`/`status` em `pwm/cli.py` (`addon_app`) |
| Testes (A-5) | `tests/test_addons.py` — codec com vetores reais (`/version`, `double`), store IDB sintético, ciclo completo, rollback forçado/manual, CLI exit codes |

**Formato real de `object_data.data`** (engenharia reversa + StructuredClone.cpp,
antes indefeso no doc):

1. O blob no sqlite é **Snappy** (varint inicial = tamanho original) — era isso
   que impedia ler os pares direto do hex;
2. clone = `[par HEADER (data=3)]` + pares do valor (`data u32` + `tag u32`
   LE; double = 8 bytes crus; sem trailer);
3. string latin1: `data = len | 0x80000000`; two-byte: `data = len` (code
   units), chars UTF-16LE; pad de zeros até 8;
4. chaves: `object_data.key` = `byte+1` da chave real (leitura `−1`);
5. `data` INTEGER 4294967296 = blob externo em `idb/.files/` (cache).

**Refino de A2 no real**: além de `file_ids`/blob externo, as strings inline
de `/cache/…` (17 chaves, até 290 kB) também são cache regenerável — o skip
usa `CACHE_PREFIXES = ("/cache/", "/filters/")` (mapeio `/filters/` por
simetria). Export real do uBlock: **11 chaves de config + 26 de cache
puladas** (não 28/9 como estimado na leitura inicial — o 28 incluía as
strings de cache inline como "config").

**Codec por re-encodagem canônica**: strings foram re-encodadas como latin1
quando possível (a escolha latin1/two-byte do SM perde-se no decode e é
invisível ao addon); por isso o import não garante byte-identidade com o
blob original — garante equivalência canônica, verificada pela re-leitura
(A3). Nos testes, o vetor `/version` é byte-idêntico ao blob real.

## Plano B — conflitos de prefs: doctor + indicação na UI

### B-1 · Doctor (`pwm script doctor`) — todas as chaves (B1)

- Novo serviço em `pwm/userjs.py`: `find_conflicts(path) -> dict` — varre
  **todas as linhas** de todas as chaves; reporta chave com **valores
  divergentes** entre ocorrências (duplicata com valor igual é inofensiva,
  não reporta);
- `pwm/scripts.py`: `doctor()` aplica `find_conflicts` em todos os perfis
  dos sites + template, devolve `{profile, key, occurrences:[{line, value}]}`;
- CLI: `pwm script doctor [--profile ID]` — imprime relatório; **exit 1** se
  houver conflito (demonstrável em gate/CI; acervo real hoje: 0);
- escopo é só disco (`user.js`) — sem tocar no DB, sem rede.

### B-2 · UI (`ui/components/ScriptsView.js` + store)

- **(a) por site**: `STATUS_LABEL.divergent` (`:21`) muda de `"divergente"`
  para `"conflito"` (valor de status `divergent` inalterado — API/testes
  existentes intactos); badge `bg-warning` já existente (`badgeFor :78`);
- **(b) junto do aplicar**: computed
  `conflictSelected = selected algum item com status 'divergent'` → ao lado
  do botão "Adicionar aos selecionados (N)" (`:405`) renderiza
  `<span class="badge bg-warning text-dark">conflito detectado</span>`;
  marcar "Selecionar todos" (`:400`) inclui os sites em conflito ⇒ badge
  aparece (é exatamente o caso pedido);
- **(c) sobrescrever é permitido** (B3): nenhum bloqueio, nenhum confirm
  novo, nenhum contador; o aviso some se a seleção não tiver conflito;
- zero `alert/confirm/prompt` nativos (regra `NATIVE_DIALOG`).

### B-3 · Testes

- `tests/test_userjs.py`: fixture com linha duplicada conflituosa ⇒
  `find_conflicts` reporta (linha/valores); arquivo com duplicata de valor
  igual ⇒ limpo; arquivo limpo ⇒ vazio (acervo real: 0);
- `tests/test_cli.py`: `script doctor` exit 0 limpo / exit 1 com fixture;
- `tests/test_ui_static.py`: `"conflito detectado"` no view,
  `STATUS_LABEL` com `divergente: "conflito"`, `conflictSelected` no retorno
  do componente; asserts existentes intactos (verificado: nenhum assert
  atual fixa o literal `"divergente"`).

## Etapas (sequência sugerida)

| # | Etapa | Entrega |
|---|---|---|
| 1 | B-1: `find_conflicts` + `doctor()` + CLI | demonstração de conflitos (exit code) |
| 2 | B-2: UI (badge + "conflito detectado") | indiciação por site e no aplicar |
| 3 | B-3: testes de B | verdes |
| 4 | A-1/A-2: decoder + `export` (serviço + CLI) | envelope com `skipped` |
| 5 | A-3: backup raw + encoder + verify + rollback + estados | ciclo de vida completo |
| 6 | API (opcional, ver "Abertos") + testes de A | paridade com família script |
| 7 | Docs (este doc → implementado; ponteiros em `scripts-tab.md` e `scripts-tab-enhanced.md`) + gates (`ruff`/`mypy`/`pytest`/`validate_phase4.sh`) + deploy | ship |
| 8 | **8-1…8-5**: Add-ons em cards (catálogo → detalhe) | aba Add-ons no mesmo padrão da aba Scripts; troca de add-on pelo menu lateral (dropdown do detalhe deprecado — `docs/sidebar-reimagined.md`) |

## Etapa 8 — Add-ons em cards (catálogo → detalhe) — implementado (2026-10-08)

> Espelha o padrão E6 da aba Scripts (`docs/scripts-tab-enhanced.md`): sem
> seleção = grade de cards; clique no card = tela de detalhe com a lista de
> sites/perfis. O `<select>` de add-ons do detalhe era o seletor secundário
> previsto aqui — com o menu lateral inteligente
> (`docs/sidebar-reimagined.md`, D6) ele foi **removido**: a `AddonsSidebar`
> lista os mesmos add-ons e mexe na mesma ref (`selectedAddonId`).

### 8-1 · Store (`ui/stores/dashboard.js`)

- novo ref `selectedAddonId` (ao lado de `addonsList`, `:709`);
- `loadAddons()` limpa `selectedAddonId` se o id sumir da lista (espelho
  da guarda em `loadScripts`, `:516-520`);
- nova função `closeAddonDetail()` (espelho de `closeScriptDetail`,
  `:536`); `selectedAddonId` + `closeAddonDetail` entram no return da
  store (`:859`/`:866`) — seleção sobrevive a troca de abas, como em
  Scripts.

### 8-2 · UI (`ui/components/AddonsView.js`)

- remover o ref local `selectedAddonId` e o fallback `addonsList[0]` do
  computed `item` → sem seleção, `item = null` e o catálogo renderiza;
- template em 3 ramos (mesma estrutura da `ScriptsView`):
  1. `!store.addonsList.length` → empty state atual (inalterado);
  2. `!item` → **grade de cards** `row row-cols-1 row-cols-md-2 row-cols-xl-3 g-3`:
     card `<button class="card addon-card h-100 text-start w-100">` com
     **título (`addon_name`) + badge (`profiles.length`) + linha de resumo**
     (`"3 de 5 instalado(s) · 1 em uso"`, helper `cardSummary(a)`); header
     só com a contagem (`N add-on(s)`) — Capturar/Baixar/Carregar exigem
     add-on selecionado e ficam no detalhe;
  3. `item` → **detalhe**: botão `Voltar` (`closeDetail()` →
     `store.closeAddonDetail()`) + header com o nome do add-on (o dropdown
     secundário foi removido no delta `docs/sidebar-reimagined.md`, D6),
     botões de captura/import, resumo do envelope + lista de perfis
     **inalterada**;
- `selectAddon(id)` passa a gravar `store.selectedAddonId` — hoje delegado a
  `store.selectAddon()` (card e `AddonsSidebar` compartilham a MESMA ref) e
  limpar checkboxes + envelope importado;
- watcher local de id ófão em `addonsList` sai (a store já faz a limpeza);
- `onMounted` ganha o mesmo espelho do ScriptsView (recarrega se a store
  estiver fria).

### 8-3 · CSS (`ui/index.html`)

- nova classe `.addon-card` espelhando `.script-card` (`:62-69`), incluindo
  clamp de 2 linhas para a linha de resumo; `.script-card` intacta (está
  fixada por teste).

### 8-4 · Testes (`tests/test_ui_static.py`)

- novo `test_addons_cards_ui` (espelho de
  `test_scripts_v11_cards_and_portability_ui`): `"addon-card"`,
  `"row-cols"`, `"Voltar"`, `closeAddonDetail` (view + `function` na store),
  `selectedAddonId` na store, **ausência** do dropdown secundário
  (`form-select not in view` — delta `docs/sidebar-reimagined.md` D6),
  `.addon-card` em `index.html`, zero `NATIVE_DIALOG`;
- asserts existentes da aba Add-ons (`test_addons_view_wired_to_store`,
  `test_addons_view_no_underscore_prefixed_template_props`) seguem
  passando: todos os literais pinados migram para o ramo de detalhe,
  nenhum é removido.

### 8-5 · Docs

- `docs/addon-tab.md`: nova decisão **A7** + nota na D-4 — catálogo em
  cards, seleção na store (`selectedAddonId`); o dropdown secundário foi
  depois deprecado pelo menu lateral inteligente
  (`docs/sidebar-reimagined.md`, D6).

## Riscos / verificações

- **R1 — encoder/decoder do structured clone** é formato interno do Gecko
  (`js/src/vm/StructuredClone.h`), sem contrato público: subset fixo (A4) +
  roundtrip `decode(encode(x)) == x` nos testes; se o encoder se mostrar
  frágil, **fallback**: import por snapshot raw (A1 já faz o backup —
  restaurar de um snapshot de referência) mantendo o JSON como artefato
  portátil/diffável de leitura.
- **R2 — perfil em uso / WAL**: store só é tocado com perfil fechado
  (`profile_ops` + `is_profile_in_use`, mesmo guard do apply); cópia raw
  inclui `-wal`/`-shm` (SQLite refaz o journal no destino).
- **R3 — versão do runtime**: snapshot é válido para a versão do Firefox do
  runtime gerido (instalação única `/usr/bin/firefoxpwa` + runtime em
  `~/.local/share/firefoxpwa/runtime`); atualização do runtime ⇒ re-exportar
  da referência (documentar no `--help`).
- **R4 — cache ficantina no alvo**: import não escreve blobs; se
  `selectedFilterLists` mudou, o uBlock recompila sozinho — validar 1× em
  smoke (listas atualizam sem interação).
- **R5 — doctor falso positivo**: duplicata com valor igual não é conflito
  (regra B-1); usuário editou `user.js` à mão com valores diferentes é
  **conflito real** e deve aparecer — é o objetivo.
- **B — texto do badge**: nenhum teste fixa hoje o literal `"divergente"`
  (verificado por grep) — a troca por `"conflito"` (B-2a) não quebra asserts
  existentes.

## Fora de escopo (v2)

- Presença de add-on (entidade XPI/policy, dicionário seletivo, referência de
  nome via `extensions.json`) — fase futura (ver "Abertos"); a política
  `ExtensionSettings` e o template `extensions/` já cobrem uBlock.
- `storage.sync` (FxA) e `storage.managed` (policies de addon).
- Matriz/validação de colisão cruzada entre scripts (B3).
- Criptografar o envelope de addon (perfil/`user.js` já seguem o threat model
  existente; addon store é dado do perfil).
- ~~`scripts.json`/addon-storage no bundle rescue~~ — entregue em
  `docs/addon-tab.md` (D-2: `addons/<addon-id>.json` no bundle).

## Abertos (decisão antes da API/UI do Plano A)

1. **Perfil de referência** do primeiro export do uBlock: hoje a CLI resolve
   automaticamente (perfil único ⇒ exporta; ambíguo ⇒ exige `--profile`
   listando os candidatos). Ficou por decidir apenas um "padrão de referência"
   explícito, se desejado.
2. **Superfície da API/UI do Plano A**: resolvido — implementado e
   documentado em `docs/addon-tab.md` (aba "Add-ons", lote, envelope no
   bundle rescue; `AddonError` → 400 em `adapter/routes/addons.py`).
3. **Presença de addon** (dicionário em perfis selecionados etc.): mesmo
   doc, fase 2, ou doc separado.
