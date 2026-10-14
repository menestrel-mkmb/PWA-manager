# Aba Add-ons — UI/API do storage de add-ons (v2.1)

> Status: **implementado (2026-10-06)**. Etapas 1–5 concluídas:
> D-1 (`export_addon` persiste o envelope em `DATA_DIR/addon-envelopes/`,
> `verify_addon` com fallback), D-2 (`addons/<addon-id>.json` no bundle
> rescue), D-3 (`adapter/routes/addons.py`: GET overview, capture, apply em
> lote, verify, rollback; `AddonError`→400/`LookupError`→404), D-4 (store
> `addons` + `AddonsView.js` + aba "Add-ons" no Dashboard), D-5 (testes de
> codec/persistência/bundle/API/UI-static; gates ruff + pytest, **500
> passed**). Pré-requisito já entregue:
> **Plano A** (storage de add-ons, codec + backup raw + estados + CLI) em
> `docs/scripts-tab-enhanced-v2.md` § "Implementação (2026-10-06)" —
> `pwm/addons.py`, `pwm addon export/import/rollback/verify/status`,
> `DATA_DIR/addon-state.json`, testes em `tests/test_addons.py`.
>
> **Delta (docs/addons-ui-v2.md, 2026-10-08)**: a aba Add-ons v2.2 refaz o
> detalhe em **dois grupos** (Instalado / Não instalado), captura **por
> linha**, instalação do add-on por **seed** (XPI do template + pref uuid +
> store IDB vazio — rotas `POST /api/addons/install` e `/uninstall`), e
> `Verify`/`Rollback` genéricos saem da UI (rollback = stage 0 da sessão).
> Este doc descreve o v2.1 e segue válido como base; o desenho atual é o do
> addons-ui-v2.md.
>
> Decisões confirmadas com o usuário (2026-10-06):
> **A1** = aba nova "Add-ons" na UI (ao lado de Scripts);
> **A2** = import em **lote** (vários perfis de uma vez, como o apply de
> scripts); **A3** = envelope do add-on entra no **bundle rescue**
> (`addons/<addon-id>.json`).
>
> **Delta (docs/sidebar-reimagined.md, 2026-10-08)**: o menu lateral ficou
> inteligente — a seção Add-ons tem a sua própria `AddonsSidebar` (entrada
> fixa "Catálogo" + lista) e o `<select>` secundário do detalhe (A7) foi
> **deprecado**: card e menu lateral mudam a MESMA ref (`selectedAddonId`).

## Contexto

O Plano A é CLI-only: captura/import/rollback se demonstram pelo terminal e o
estado vive em `addon-state.json` — invisível ao fluxo normal da UI. Os dois
problemas práticos:

1. **Repicar a config do uBlock entre perfis** (caso de uso central da v2)
   exige consulta CLI + alvos fechados na mão — na UI isso é captura 1× +
   grade de alvos, como o apply de scripts;
2. **Lacuna no "backup completo"**: o `.aes` do lock de persona carrega o
   store do add-on byte a byte (só o estado do momento do lock), mas o
   **envelope portável** (JSON) não entra no bundle rescue — sem ele não
   reconstrói-se a config num perfil novo sem restaurar a persona inteira
   (`scripts.json/addon-storage` estava fora de escopo do v2).

### Mecanismos de backup que já existem (verificação no código)

| Mecanismo | Addon vai? | Evidência |
|---|---|---|
| Lock de persona (`lock_profile`) | ✅ sempre (byte a byte, estado do momento do lock) | `pwm/session.py:47` `_packable_files` exclui só `cache2`/`startupCache`/`shader-cache` — `storage/default/moz-extension+++…/idb/` + `.files/` entram no tar → `.aes` |
| Bundle rescue (`pwm vault export`) | ✅ só o estado do último lock | `pwm/vault.py:297` embala `real-profiles/*.aes` + `vault.json` + `scripts.json`; perfil aberto no momento = versão defasada |
| Envelope portátil (`pwm addon export`) | ❌ não está no bundle | fora de escopo do v2; este doc fecha a lacuna (D-1/D-2) |

### Descobertas do Plano A que moldam o desenho (formato real, 2026-10-06)

- `object_data.data` = **Snappy** (varint = tamanho original) do structured
  clone; clone = `[par HEADER (data=3)]` + pares (`data u32` + `tag u32` LE;
  double = 8 bytes crus; sem trailer); string latin1 = `len | 0x80000000`,
  two-byte = `len` (code units) UTF-16LE; pad de zeros até 8;
- chaves `object_data.key` = `byte+1` da chave real; `data` INTEGER
  `4294967296` = blob externo (`idb/.files/`);
- cache regenerável = `/cache/*`/`/filters/*` (inline **ou** externo) —
  export real do uBlock: **11 chaves de config + 26 de cache puladas**;
- codec é canônico (strings re-encodadas latin1 quando possível): o import
  **não** garante byte-identidade, garante equivalência canônica verificada
  por re-leitura (A3 do v2) — a UI nunca deve prometer "byte igual".

## Decisões

| # | Decisão |
|---|---|
| A1 | **Aba nova "Add-ons"** no Dashboard (mesmo padrão da aba Scripts), não seção em Estado Atual nem bloco dentro de ScriptsView. |
| A2 | **Import em lote** pela UI: captura 1× no perfil de referência → `POST /api/addons/apply` com `targets[]` → resultado `{applied, skipped, failed}` como no lote de scripts; guarda anti reentrada via `activity.running`. |
| A3 | **Envelope no bundle**: `export_addon` persiste o último envelope em `DATA_DIR/addon-envelopes/<addon-id>.json` e `pwm vault export` o embute como `addons/<addon-id>.json` (mesmo mecanismo do `scripts.json`). |
| A4 | **Sem confirmação destrutiva além do dialog.confirm da casa**: o backup raw automático (A1 do v2) + rollback por divergência são a garantia; UI mostra o aviso "sobrescreve a config atual (com backup automático)". |
| A5 | `AddonError` → 400 e `LookupError` → 404 na API (espelho de `ScriptError` em `adapter/routes/scripts.py:52`); CLI inalterada. |
| A6 | Presença de addon "lite" na UI: lista de perfis derivada de `prefs.js` (`extensions.webextensions.uuids`) — **não** é a fase futura de presença (XPI/policies); só o que o Plano A já usa. |
| A7 | **Catálogo em cards** (Etapa 8 de `docs/scripts-tab-enhanced-v2.md`, espelho do E6 da aba Scripts): sem seleção = grade de cards (nome + badge de nº de perfis + linha de resumo "X de Y instalado(s) · N em uso"); clique no card = detalhe (Voltar + lista de perfis). A seleção mora na store (`selectedAddonId` + `closeAddonDetail`, espelho de `selectedScriptId`); o `<select>` de add-ons que era o seletor secundário do detalhe foi **deprecado** pelo menu lateral inteligente (`AddonsSidebar`, `docs/sidebar-reimagined.md` D6) — card e item do menu mudam a mesma ref. |

## Escopo

### D-1 · Persistência do envelope (A3) — `pwm/addons.py`

- `export_addon` grava também `DATA_DIR/addon-envelopes/<addon-id>.json`
  (escrita atômica `tempfile` + `os.replace`, `mode 0o600` — mesmo padrão de
  `save_states`);
- `verify_addon`: ordem do envelope = argumento explícito →
  `envelope_path` do estado → **envelope persistido** (fallback novo; serve
  o `pwm addon verify` sem arquivo);
- `resolve_persisted_envelope(addon_id) -> Path | None` para a API/bundle.

### D-2 · Bundle rescue — `pwm/vault.py::export_bundle`

- após o bloco do `scripts.json` (`:302`), embutir todos os
  `addon-envelopes/*.json` como `addons/<nome-do-arquivo>`;
- README do bundle: seção "addons/" (o que é, como importa via
  `pwm addon import`);
- import do bundle (`import_bundle`) **não** aplica nada de add-on (só
  perfis/vault/scripts — coerente com o escopo atual).

### D-3 · API — `adapter/routes/addons.py` (novo)

Padrões de `routes/scripts.py`: `Depends(get_aes_key)` (401), Pydantic
`BaseModel` p/ bodies, work pesado em `asyncio.to_thread`, wrap
`AddonError→400` / `LookupError→404`.

| Rota | Body | Serviço (`pwm.addons`) | Retorno |
|---|---|---|---|
| `GET /api/addons` | — | presença-lite (scan `prefs.js` dos perfis de `sites` + dirs reais) + `status_rows()` + backups por (perfil, addon) | `{items:[{addon_id, addon_name, profiles:[{profile_id, site_name?, installed, state, reason, updated_at, backups:[ts]}]}]}` |
| `POST /api/addons/capture` | `{addon_id, profile_id}` | `export_addon()` | envelope completo (preview/download) |
| `POST /api/addons/apply` | `{addon_id, source_profile?, envelope?, targets:[profile_id]}` | captura 1× (se `source_profile`) → sequencial: `import_addon()` por alvo | `{applied:[{profile_id, state, written, kept}], skipped:[{profile_id, reason}], failed:[{profile_id, error}]}` |
| `POST /api/addons/verify` | `{addon_id, profile_id}` | `verify_addon()` | `{state, keys}` |
| `POST /api/addons/rollback` | `{addon_id, profile_id, ts?}` | `rollback_addon()` | `{state, restored_files, backup}` |

- `apply` em lote é **sequencial** (o `import_addon` já serializa por
  `profile_ops`); um alvo falho não derruba os demais (mesma política do
  `_mutate` de scripts); progresso via `activity` da tela (sem SSE novo);
- `envelope` opcional no body do `apply`: usar um JSON carregado por arquivo
  (ex. bundle rescue baixado) no lugar de capturar da referência;
- registrar o router em `adapter/main.py` (imports + `include_router`).

### D-4 · UI — aba "Add-ons" (A1/A2/A7)

1. `ui/stores/dashboard.js` — seção `addons` ao lado da seção scripts
   (`:504`): estado `addonsList`, `addonCapture` (último envelope capturado),
   `selectedAddonId` (seleção do detalhe, A7 — limpo em `loadAddons()` se o
   id sumir da lista), funções `loadAddons()`, `closeAddonDetail()`,
   `captureAddon(addonId, profileId)`,
   `applyAddons(targets, {addonId, sourceProfile?, envelope?})`,
   `verifyAddon(profileId)`, `rollbackAddon(profileId, ts?)` — addLog/
   pushToast padrão da casa; download do JSON copiando o bloco de
   `exportScripts()` (`:644`: Blob + `URL.createObjectURL` + `.click()`);
2. `ui/components/AddonsView.js` (novo, mesmo padrão de `ScriptsView.js`):
   - **Catálogo em cards (A7)**: sem seleção = grade
     `row-cols-1/md-2/xl-3` de `addon-card` (título + badge de nº de perfis
     + resumo "X de Y instalado(s) · N em uso"); clique = detalhe com
     botão **Voltar**; a troca de add-on no detalhe é feita pelo menu
     lateral (o dropdown secundário foi removido no delta
     `docs/sidebar-reimagined.md`, D6); Capturar/Baixar/Carregar só
     aparecem no detalhe;
   - **Captura**: select do perfil de referência (perfis `installed`) +
     botão "Capturar config" → resumo `N chave(s) exportada(s), M de cache
     ignorada(s)` + botão baixar JSON (nome
     `pwm-addon-<stamp>.json`, padrão do export de scripts);
   - **Grid de alvos**: linha por perfil — badge de estado
     (`verified`=verde, `failed`=vermelho + motivo, `rolled-back`=cinza,
     `exported`=azul, `exported (partial)`=azul, `never`=secundário; razão
     `em uso`/`criptografado` no label) + checkbox só nos alvos elegíveis
     (instalado e fechado); "Selecionar todos";
   - botão **"Importar nos selecionados (N)"** + `dialog.confirm` (A4):
     "sobrescreve a config atual do addon nos N perfis (backup automático do
     store antes da escrita; divergência ⇒ rollback)";
   - **Tabela de estados**: ações inline `verify` / `rollback` (dropdown dos
     backups `ts` disponíveis) + histórico (últimas transições) em
     `<details>` por linha;
   - zero `alert/confirm/prompt` nativo (regra `NATIVE_DIALOG`).
3. `ui/components/Dashboard.js`: aba no `<ul class="nav nav-tabs">` (hoje
   ACIMA do `.body`, englobando sidebar + contêiner) +
   `<AddonsView v-else-if="store.mainTab === 'addons'" />`;
   `mainTab` virou a SEÇÃO ativa (default `"personas"` — ver
   `docs/sidebar-reimagined.md`).

### D-5 · Testes

- `tests/addons_fixtures.py` (novo): helpers extraídos de
  `tests/test_addons.py` (`_make_store`/`_make_profile`/`_rows_config`/
  `_store_hash`) — reusados por ambos;
- `tests/test_addons.py` (novos): envelope persistido no export; `verify`
  fallback sem path;
- `tests/test_addons_api.py` (novo):
  - 401 sem sessão; 400 com `AddonError` (envelope inválido/perfil em uso);
    404 (alvo desconhecido);
  - ciclo completo com store IDB sintético: GET → capture → apply em 2 alvos
    (1 com perfil em uso ⇒ `skipped`) → verify → rollback → GET reflete os
    estados;
  - bundle: `export_bundle` contendo `addons/<addon-id>.json`;
- `tests/test_ui_static.py`: asserts no padrão da casa (aba "Add-ons" no
  Dashboard, componente `AddonsView`, métodos da store presentes) +
  `test_addons_cards_catalog_ui` (catálogo em cards, Voltar, seleção na
  store; **dropdown secundário removido** — A7 + `docs/sidebar-reimagined.md`
  D6) + `test_smart_sidebar_switches_by_section`;
- gates: `ruff` + `pytest` completos (baseline atual: 491 passed).

### D-6 · Docs

- este doc → `implementado` quando as etapas fecharem;
- `docs/scripts-tab-enhanced-v2.md`: "Fora de escopo" — remover a linha do
  bundle (`scripts.json/addon-storage no bundle rescue`) e apontar para este
  doc; "Abertos #2" resolvido (aba Add-ons = A1).

## Etapas (sequência)

| # | Etapa | Entrega |
|---|---|---|
| 1 | D-1 (persistência + fallback verify) + testes | envelope sempre disponível p/ verify/bundle |
| 2 | D-2 (bundle rescue com `addons/`) + teste | backup completo carrega a config portável |
| 3 | D-3 (API + rotas registradas) | superfície HTTP completa |
| 4 | D-4 (store + `AddonsView` + aba) | ciclo completo pela UI |
| 5 | D-5 (testes restantes) + gates + D-6 (docs) | ship |

## Riscos / verificações

- **R1 — `GET /api/addons` lê `prefs.js` de ~90 perfis por request**: barato
  (arquivos pequenos, disco local); se pesar em uso real, cache curto depois
  (otimização fora do V1);
- **R2 — lote com muitos alvos**: sequencial por natureza (lock por perfil);
  UI mostra progresso via `activity` (phase "addons"); nenhuma operação
  concorrente no mesmo perfil (F11-D1);
- **R3 — envelope grande no body do `apply`** (~80 kB no caso real do uBlock,
  maior com `userFilters` grande): padrão JSON POST é adequado; UI envia
  `source_profile` por padrão (sem carregar arquivo);
- **R4 — rollback pela UI** só restaura backups existentes com manifest
  conferido (hash sha256) — mesma garantia da CLI; perfil precisa estar
  fechado (guard idêntico);
- **R5 — `addon-envelopes/` cresce 1 arquivo por addon** (sobrescrito por
  export) — tamanho esperado ≤ ~100 kB/addon; sem rotação no V1;
- **R6 — perfis não vinculados a sites** (ex.: perfil de referência sem site
  no manager) aparecem na grid com `site_name` ausente — mostra o ULID;
  não é erro.

## Fora de escopo (v2.1)

- Presença de add-on completa (entidade XPI/policy, dicionário seletivo,
  lock de addon) — segue fase futura (A6 é só leitura de `prefs.js`);
  **instalação por seed agora existe** (`seed_install`, XPI do template +
  pref + store vazio) — ver `docs/addons-ui-v2.md` D6; a instalação
  "oficial" gerida pelo Firefox (escrever `extensions.json`,
  `addonStartup.json.lz4`, `.metadata-v2`) segue fora;
- Edição/criação de chaves de config do addon pela UI (o envelope é
  capturado do addon, não editado à mão);
- `storage.sync` (FxA) e `storage.managed` (policies de addon);
- Import do bundle aplicando add-ons automaticamente (D-2 importa nada);
- API/UI para histórico de backups por perfil além do último N listados.
