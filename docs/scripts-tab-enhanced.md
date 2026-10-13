# Aba Scripts — v1.1: portabilidade (JSON) + UI em cards

> Status: **implementado** (branch `feat/scripts-tab`). Etapas 1–8 concluídas:
> serviço `export_scripts`/`import_scripts` (merge upsert por id / `--replace`),
> `GET /api/scripts/export` + `POST /api/scripts/import`, CLI
> `pwm script export|import`, `scripts.json` no bundle rescue
> (export + import sem extrair para o disco), store `exportScripts`/
> `importScripts`, UI em grade de cards → detalhe com Voltar, testes novos
> (api/vault/cli/ui_static) e gates verdes (ruff, mypy, pytest, ESM).

## Contexto

A lista de scripts é **conteúdo do DB**: tabela `scripts` no `persona_manager.db`
(`PWM_DB_PATH` — produção: `~/.local/share/pwa-manager/persona_manager.db`;
dev: `data/persona_manager.db`). O que os scripts *declaram* (prefs) vive nessa
tabela; a materialização fica nos `user.js` dos perfis.

Cobertura de backup/restauração **hoje**:

| Mecanismo | Cobre scripts? | Restauração |
|---|---|---|
| `pwm db backup` (`pwm/db.py:209`, cópia consistente → `backups/`) | Sim (DB inteiro) | Não há `pwm db restore` — troca manual de arquivo, serviço parado, arrasta junto personas/sites |
| `pwm vault export` (bundle rescue `.tar.gz`) | **Não** — só `profiles/ + real-profiles/ + vault.json + README` | `pwm vault import` (também sem scripts) |
| `pwm catalog backup/restore` | Não (só `config.json` do firefoxpwa) | — |

Gaps: (1) restauração seletiva da lista não existe; (2) a troca de máquina /
resgate pós-formatação (bundle) **perde a lista de scripts**; (3) não há
caminho de export/import dedicado (legível, versionável em git).

Segunda frente: a UI da aba (`ui/components/ScriptsView.js`) usa **pills
apertadas** no header (`:227-239`) com a descrição reduzida a 1 linha —
espaço insuficiente para mostrar título + descrição; a navegação atual
(pill → detalhe embaixo) não separa "catálogo" de "detalhe do script".

### Decisões (confirmadas com o usuário)

| # | Decisão |
|---|---|
| E1 | Formato de portabilidade = **JSON simples** (`pwm-scripts`, v1) — conteúdo **não sensível**, sem criptografia, `.json` também na UI. |
| E2 | Scripts entram no **bundle rescue**: `pwm vault export` inclui `scripts.json` e `pwm vault import` aplica (upsert). |
| E3 | Comandos CLI dedicados: `pwm script export` / `pwm script import` (paridade com a API). |
| E4 | Botões **Exportar / Importar** na aba Scripts disparam o mesmo formato JSON. |
| E5 | Semântica de import: **merge (upsert por `id`)** como default em CLI e UI; `--replace` (remove os não listados) **só via CLI** — destrutivo, não vira botão na UI. |
| E6 | UI v1.1: **grid de cards** (título + descrição + badge de nº de prefs) quando nenhum script selecionado; clique no card → **tela de detalhe** (voltar + template + sites + Editar/Excluir). |
| E7 | Export **sempre inclui os seeds** (roundtrip fiel; apagar seed depois continua permitido, como em v1). |
| E8 | Nenhuma migração de schema (a tabela `scripts` da v1 já serve); upsert = `INSERT … ON CONFLICT(id) DO UPDATE`. |

---

## Etapa 1 — Serviço de export/import (`pwm/scripts.py`)

Formato do arquivo (payload único):

```json
{
  "format": "pwm-scripts",
  "version": 1,
  "exported_at": "2026-10-05T22:00:00+00:00",
  "scripts": [
    {
      "id": "seed-permissoes",
      "title": "Bloquear permissões (…)",
      "description": "…",
      "prefs": [{"key": "permissions.default.geo", "value": 2}],
      "sort_order": 1
    }
  ]
}
```

- `export_scripts() -> dict` — monta o payload a partir de `list_scripts()`
  (inclui seeds; preserva `id` e `sort_order`).
- `import_scripts(payload, *, replace: bool = False) -> dict`
  retorna `{"created": n, "updated": n, "removed": n}`:
  - valida `format == "pwm-scripts"` e `version == 1` (diferente → `ScriptError`);
  - por entrada: `title` obrigatório (strip) + `normalize_prefs(prefs)`
    (mesma validação do CRUD: bool|int|str, chave não vazia, sem duplicata) —
    erro aponta o índice (`Pref #N` / `Entrada #N`);
  - `id` **opcional**: ausente/vazio → gera um novo (mesmo padrão
    `secrets.token_hex(6)` de `create_script`); presente → upsert por id;
  - **merge**: upsert por id dentro de **uma transação**
    (`INSERT INTO scripts (…) VALUES (…) ON CONFLICT(id) DO UPDATE SET …`,
    `updated_at = CURRENT_TIMESTAMP`);
  - **replace**: `DELETE FROM scripts WHERE id NOT IN (…)` dos ids importados
    (seeds saem se não estiverem no arquivo — E7 documenta isso);
  - `sort_order`: usa o do arquivo se presente, senão `MAX(sort_order)+1`
    na ordem do arquivo.
- Erros = `ScriptError` (a API já converte em 400 via `_wrap_script_error`).

## Etapa 2 — API (`adapter/routes/scripts.py`)

| Endpoint | Body | Retorna |
|---|---|---|
| `GET /scripts/export` | — | payload JSON + `Content-Disposition: attachment; filename="pwm-scripts.json"` |
| `POST /scripts/import` | `{scripts: [...], replace: bool = false}` | `{created, updated, removed}` (400 em dados inválidos) |

- Ambos com `Depends(get_aes_key)` (padrão das demais rotas do router).
- `ScriptError` → 400 pelo `_wrap_script_error` existente.

## Etapa 3 — CLI (`pwm/cli.py`, sob o `script_app` existente)

- `pwm script export [DEST]`
  - default: `./scripts.json`; `-` = **stdout** (pipeável);
  - imprime `[green]N script(s) exportados -> <path>[/]`.
- `pwm script import SRC [--replace|--merge]`
  - default **merge**; `--replace` é a única superfície destrutiva;
  - imprime resumo `criados/atualizados/removidos`;
  - `ScriptError` → `console.print` vermelho + `raise typer.Exit(1)`
    (padrão dos demais comandos).
- Sem senha/chave: conteúdo não sensível (E1) — não usa `get_aes_key`.

## Etapa 4 — Bundle rescue (`pwm/vault.py`)

- `export_bundle` (`:274`): adiciona o membro **`scripts.json`** na raiz do tar
  (payload de `export_scripts()`, import lazy dentro da função para não criar
  ciclo);
  - se a tabela `scripts` não existir no DB (DB vazio/antigo): **warning no
    log e segue** — o bundle nunca falha por causa disso;
  - o membro só entra se houver scripts (payload `scripts` não vazio? não:
    entra sempre que o schema existir — export vazio `[]` também é informação).
- `import_bundle` (`:315`): lê `scripts.json` **direto do tar** (sem extrair
  para o disco — não sujar `DATA_DIR`), aplica `import_scripts(..., merge)`;
  - schema ausente (DB não inicializado) → **warning + continua**
    (o README do bundle já manda rodar `pwm init` antes; o resgate não pode
    quebrar por causa dos scripts);
  - se o membro não existir (bundle antigo) → segue como hoje (silencioso).
- `safe_extractall` ganha skip do membro `scripts.json` (ou ele é lido antes
  e removido da extração) — nenhum `scripts.json` solto no `DATA_DIR`.
- `_README` (`:25`) atualizado:
  - item `scripts.json -> lista de scripts declarativos (prefs em lote)`;
  - item `pwm vault import` já cobre scripts (nenhum passo novo).

## Etapa 5 — UI: store (`ui/stores/dashboard.js`)

- `exportScripts()`:
  - `Api.get("/scripts/export")` (401 → modal de sessão já tratado pelo
    `maybeSessionExpired`);
  - monta `Blob` do `JSON.stringify(payload, null, 2)` +
    `URL.createObjectURL` → `<a download="pwm-scripts-YYYY-MM-DD.json">` →
    `click()` → `URL.revokeObjectURL` (padrão download via blob, já que o
    `Api.request` só devolve JSON parseado);
  - `addLog` + `pushToast("N script(s) exportado(s)")`.
- `importScripts(payload)`:
  - guarda `activity.running` (anti-reentrada, mesmo padrão dos demais);
  - `POST /scripts/import` com `{scripts: payload.scripts, replace: false}`
    (UI nunca manda `replace`, E5);
  - `addLog` com resumo + `pushToast` (success/warning conforme contagens);
  - `loadScripts()` para refletir o merge.
- Exportar no bloco `return {}`.

## Etapa 6 — UI: redesign (`ui/components/ScriptsView.js` + CSS no `ui/index.html`)

Duas telas dentro da aba, chaveadas por `current` (script selecionado):

### 6a. Grid de cards (nenhum selecionado)

- Header: **Novo · Importar · Exportar** (Importar/Exportar `btn-outline`);
  Exportar desabilitado só se `running` (export vazio é válido);
- Grid responsivo com classes Bootstrap:
  `row row-cols-1 row-cols-md-2 row-cols-xl-3 g-3`;
- Card (`.script-card`, novo estilo no bloco `<style>` do `index.html`):
  - `cursor: pointer`, hover com borda/borda destacada (`border-primary`);
  - `<h6>` título;
  - descrição em `small text-secondary` com **2 linhas** e `line-clamp`
    (`-webkit-line-clamp: 2`), placeholder "—" quando vazia;
  - badge `bg-secondary` com nº de prefs;
  - clique → `select(id)` (já existe: seta `selectedScriptId` +
    `loadScriptStatus`);
- Estado vazio mantido ("Criar o primeiro script").

### 6b. Detalhe (script selecionado)

- Header: **← Voltar** (limpa seleção: `selectedScriptId = null`,
  `scriptStatus = null`), título + descrição, **Editar · Excluir**
  (botões saem do grid para cá);
- Corpo **inalterado**: linha fixa "Template — perfis novos" (D1 da v1),
  seleção em lote, alerta informativo de "em uso" (D2 revisado: nada é
  pulado; efeito ao reiniciar), lista de sites com badges;
- manter os guards de `running` e os asserts estáticos existentes.

### 6c. Importar / Exportar

- **Importar**: `<input type="file" accept=".json,application/json" hidden>`
  + botão que chama `input.click()`; `change` → `FileReader.readAsText` →
  `JSON.parse` (parse inválido → `dialog.alert` amigável) → valida shape
  mínima (`Array.isArray(data.scripts)`) →
  `dialog.confirm("Importar N script(s)? Mesclando por ID — scripts com o
  mesmo ID serão sobrescritos.")` → `store.importScripts(data)`;
- **Exportar**: `store.exportScripts()`;
- **Zero** `alert/confirm/prompt` nativos (regra do `NATIVE_DIALOG` em
  `tests/test_ui_static.py`) — modais internos `pwm-modal*` já existentes
  continuam para o CRUD.

### 6d. CSS

- No bloco de estilos de `ui/index.html`: `.script-card`
  (altura consistente `h-100`, transição de borda, `line-clamp: 2` em
  `.script-card .script-desc`).

## Etapa 7 — Testes

- `tests/test_scripts_api.py`:
  - export: 200 + `format`/`version` + presença dos 2 seeds + ids estáveis;
  - import merge: cria (id novo), atualiza (mesmo id), **não toca** os demais
    (roundtrip export→import = mesmo conteúdo);
  - import `replace=true`: remove os não listados (seed some se ausente);
  - prefs inválidas / `format` desconhecido / `version` errada → 400 com
    mensagem;
  - 401 sem sessão nos dois endpoints.
- `tests/test_vault.py`:
  - `export_bundle` contém `scripts.json` (payload idêntico a
    `export_scripts()`);
  - `import_bundle` faz upsert roundtrip (cria/atualiza, não duplica);
  - bundle **sem** `scripts.json` (antigo) → import segue normal;
  - `scripts.json` não é extraído para o `DATA_DIR`.
- `tests/test_cli.py`:
  - `script export` → arquivo com seeds; `-` → stdout;
  - `script import` merge idempotente (rodar 2× = mesma contagem, 0 created
    na 2ª);
  - `script import --replace` remove não listados;
  - `ScriptError` → exit 1.
- `tests/test_ui_static.py`:
  - novo teste: grid de cards (`.script-card` / `row-cols`), botões
    Exportar/Importar presentes, `<input type="file" hidden>`, botão Voltar
    no detalhe, `store.exportScripts`/`store.importScripts` no store;
  - preservar os asserts existentes (`">Scripts</button>"`,
    `selectTab('scripts')`, `store.loadScripts()`,
    "Adicionar aos selecionados", `NATIVE_DIALOG` sem match);
  - adicionar `exportScripts`/`importScripts` aos literals exigidos em
    `test_scripts_view_wired_to_store` (ou novo teste — sem alterar o
    sentido dos atuais).
- `tests/test_userjs.py` e migrações: **intocados** (nenhum schema novo, E8).

## Etapa 8 — Docs, gates e deploy

- `docs/scripts-tab.md`: ponteiro para este doc no header (v1.1).
- Gates: `ruff check .` → `mypy pwm adapter` → `pytest` →
  `./scripts/validate_phase4.sh` (parse ESM + importmap + fluxo de API).
- Deploy no serviço real: `./scripts/install-service.sh --yes` com
  `PWM_TEST_PASSWORD` (o installer já faz smoke + apply end-to-end desde o
  fix da v1) + smoke no navegador:
  1. aba Scripts → grid de cards renderizado;
  2. card → detalhe → Voltar;
  3. Exportar → download do `.json`;
  4. Importar → confirm → merge (sem duplicar seeds);
  5. `pwm vault export` → `tar tzf` mostra `scripts.json`.
- Inclui nesta branch os fixes ainda **não commitados** da v1:
  `scripts/install-service.sh` (unlock antes do apply) e
  `scripts/validate_phase4.sh` (chave real no unlock).

## Riscos / verificações

- **Import com ids duplicados no arquivo**: o upsert processa em ordem —
  definir: último vence (ou rejeitar duplicata com `ScriptError`; preferência:
  **rejeitar** — arquivo exportado nunca teria duplicatas, então duplicata
  = arquivo manipulado à mão).
- **`import_bundle` sem DB**: warning + segue (E2/README garantem `pwm init`
  antes); nunca derrubar o resgate.
- **Download via Blob**: export passa por `Api.get` (JSON parseado) e o Blob
  re-serializa com indentação — ok para conteúdo pequeno (lista de scripts);
  se um dia crescer, considerar `fetch` cru com `Content-Disposition`.
- **Replace destrutivo** só CLI: UI não expõe (E5); documentar no `--help`
  que seeds podem sumir se o arquivo não os tiver.
- Cards mudam o layout testado: rodar `test_ui_static.py` **antes** de tocar
  nos asserts existentes para garantir que nada foi reescrito por acidente.

## Fora de escopo (v1.1)

- Criptografar o export (conteúdo não sensível — E1).
- Backup/import dos `user.js` materializados (são cobertos pelo bundle
  `real-profiles/` e pelo backup manual do usuário).
- Auto-aplicação de scripts importados (aplicar continua sendo ação
  explícita na UI, decisão D4 da v1).
- Tabela declarativa script×site (v1 D4 — segue adiada).
- Renomear/editar seed specially (seed = script comum, apagável).
