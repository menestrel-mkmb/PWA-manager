# Aba Scripts — prefs do `user.js` em batch (v1)

> Status: **implementado** (branch `feat/scripts-tab`). Etapas 1–6 concluídas:
> core `pwm/userjs.py`, template `pwm/external.py::template_dir`, migração v2 +
> seeds, API + CLI (`pwm script …`), UI (`ScriptsView` + aba no Dashboard) e
> testes/gates verdes (ruff, mypy, pytest, parse ESM + smoke no navegador).
>
> **Executado em produção (2026-10-05, `75b0cc7`)**:
> - deploy via `scripts/install-service.sh --yes` → serviço ativo em `:8765`,
>   migration v2 + seeds no DB real (backup `persona_manager.db.bak-pre-scripts-*`);
> - gates: ruff ✓ · mypy ✓ · pytest ✓ · `validate_phase4.sh` ✓ · apply
>   end-to-end do installer ✓ — os dois precisaram de fix: o unlock do gate
>   mandava chave dummy e o `pwm/vault` a recusa com 401, e o apply do
>   installer não fazia unlock (`get_aes_key` → 403); agora os dois derivam a
>   chave real (PBKDF2) igual à UI;
> - seeds aplicados nos **90 sites reais** via API: 90/90 aplicados por
>   script, 0 pulados, 0 falhas; template intocado (opt-in na UI).

> **v1.1 — portabilidade (JSON) + UI em cards**: ver
> `docs/scripts-tab-enhanced.md` (export/import CLI+API+bundle rescue,
> grade de cards → detalhe).

## Contexto

Permissões (localização, microfone, webcam), limites de cache e outras prefs do
`about:config` hoje só mudam **1 a 1**, perfil por perfil — ou ficam perdidas
entre backups/restaurações. A aba **Scripts** resolve isso usando o `user.js`
como camada **declarativa**: as prefs são re-aplicadas pelo Firefox em todo
startup, sobrevivem ao pack do `.aes` (o pack inclui `user.js`) e podem ser
aplicadas/removidas em **lote** nos sites, com leitura do arquivo como fonte da
verdade (idempotência).

### Descobertas do codebase que moldam o plano

- O `user.js` lido pelo Firefox é
  `~/.local/share/firefoxpwa/profiles/<profile_id>/user.js` (**profiles reais**,
  65 dirs, todos com `user.js`). O `pwm/profiles.py` atual só mexe em
  `data/profiles/<persona_id>/user.js` — namespace de personas que **nunca**
  chega ao Firefox (ver `docs/poc-validation-final.md:146`).
- O firefoxpwa tem um **template real**: `~/.local/share/firefoxpwa/template/*.template`
  (`firefoxpwa profile create --template` copia todo o conteúdo para perfis
  novos). Hoje tem uBlock/langpacks e **sem** `user.js`.
- O pack do `.aes` inclui `user.js` ⇒ prefs aplicadas sobrevivem a
  lock/unlock/backups.

### Decisões (confirmadas com o usuário)

| # | Decisão |
|---|---|
| D1 | Alvo da escrita: **perfis reais dos sites**; o **template** entra como **linha fixa** na lista de sites (não participa do checkbox em lote). |
| D2 | Site com perfil **cifrado** (`.aes` sem dir) ou **ausente** → status "indisponível", **pulado** no batch, com motivo no resumo. Sem destravar/recifrar e sem tabela de intenção. **Perfil em uso não bloqueia** (revisado em `docs/refactor-async-life-cycles.md` §2.3): `user.js` só é lido na inicialização do Firefox, então a gravação é feita com o PWA aberto e o efeito chega no reinício — o status expõe `in_use` só para a UI avisar. |
| D3 | Modelo de script **v1 = só prefs** (`user.js`). O caso "dicionário/addOn" (cópia de XPI em `extensions/`) fica **fora** do escopo. |
| D4 | Fonte da verdade = **arquivo no disco** (leitura ⇒ status; escrita ⇒ idempotente). Sem tabela declarativa script×site no DB. Persistência: arquivo + template (D1). |

---

## Etapa 1 — Core: `pwm/userjs.py` + refactor de `pwm/profiles.py`

- Extrair o corpo de `edit_user_js` (`pwm/profiles.py:26`) para caminho absoluto:
  `_edit_at(user_js: Path, operations)`. `edit_user_js(profile_id, ops)` e
  `set_pref` viram wrappers (CLI `pwm profile edit` e testes existentes
  permanecem verdes).
- Novo módulo `pwm/userjs.py` (funções puras por caminho, fáceis de testar):
  - `parse_prefs(path) -> dict[str, str]` — parse de `user_pref("key", literal);`
    (última ocorrência vence, como o Firefox).
  - `status_prefs(path, prefs) -> "applied" | "missing" | "divergent" | "no_file"`:
    - `applied` = todas as chaves presentes **com o valor esperado**;
    - `divergent` = todas as chaves presentes, alguma com valor diferente
      (ação "Adicionar" faz replace);
    - `missing` = alguma chave ausente (ou arquivo inexistente).
  - `set_prefs(path, prefs)` — **um** backup + **uma** escrita por arquivo para
    N prefs (batch de 65 perfis); reaproveita validação de parênteses + rollback
    já existentes.
  - `remove_prefs(path, keys)` — remover chave ausente = noop (idempotência).
- Toda mutação de lote envolta em `profile_ops()` (`pwm/oplock.py:47`) para não
  colidir com pack/unpack de lock/apply.
- Preservar bytes/ newline original (padrão `newline=""` + `splitlines(keepends=True)`
  já usado em `edit_user_js`).

## Etapa 2 — Alvo template: `pwm/external.py`

- `template_dir()` no padrão ES do módulo: env `PWM_TEMPLATE_DIR`, default
  `_data_home(external_home()) / "firefoxpwa" / "template"`, escolhendo o
  `*.template` mais recente por mtime. Sem dir ⇒ status "sem template" e ação
  desabilitada com dica na UI. `user.js` do template é criado se não existir.

## Etapa 3 — DB: migração + seeds (`pwm/db.py`)

- `MIGRATIONS` append-only → schema v2:

```sql
CREATE TABLE IF NOT EXISTS scripts (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT DEFAULT '',
    prefs TEXT NOT NULL,            -- JSON: [{"key": "...", "value": <bool|int|str>}]
    sort_order INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
```

- Seeds na própria migração (`INSERT OR IGNORE`, idempotente; apagar depois é
  permitido — não há "builtin" protegido):
  - **Cache 50 MB**: `browser.cache.disk.capacity=51200`
    (`browser.cache.disk.smart_size.*` **não existe** no build do runtime do
    firefoxpwa — confirmado no implementado; saiu do seed);
  - **Bloquear permissões**: `permissions.default.{geo,camera,microphone,desktop-notification,xr}=2`
    (DENY — confirmado no `Policies.sys.mjs` do build; `2 = DENY_ACTION`).
- Valores de `prefs` aceitam `bool | int | str` (literal JS, como `_parse_pref_value`
  em `pwm/profiles.py:15`).

## Etapa 4 — API: `adapter/routes/scripts.py` + CLI

Router `APIRouter(prefix="/api/scripts", tags=["scripts"])`, todos com
`Depends(get_aes_key)` (padrão `adapter/routes/actions.py`), registrando em
`adapter/main.py:132`.

| Endpoint | Body | Retorna |
|---|---|---|
| `GET /scripts` | — | `[{id,title,description,prefs,sort_order}]` (A→Z por título, case-insensitive; `sort_order` é legacy) |
| `POST /scripts` | `{title,description,prefs}` | script criado (400 em dados inválidos) |
| `PUT /scripts/{id}` | idem | script atualizado |
| `DELETE /scripts/{id}` | — | `{deleted:true}` |
| `GET /scripts/{id}/status` | — | `{items:[{app_id,name,profile_id,status,reason,in_use}], template:{status,reason}}` |
| `POST /scripts/{id}/apply` | `{targets:[app_id...], include_template:bool}` | `{applied:[], skipped:[{id,reason}], failed:[{id,error}]}` |
| `POST /scripts/{id}/remove` | idem | idem |

- `status` lê os `user.js` dos sites em `asyncio.to_thread` (65 arquivos).
- Motivos de `skipped`: `criptografado` (dir ausente + `.aes` presente),
  `perfil ausente`, `sem template`. Perfil **em uso** não é motivo de skip
  (D2 revisado); o item traz `in_use=true` para exibição.
- Paridade CLI (CLI-First): `pwm script list|show|create|delete|apply|remove`
  em `pwm/cli.py` (recomendado do plano + `show` p/ status resumido) — saída
  curta com resumo aplicados/pulados/falhos.

## Etapa 5 — UI

### `ui/stores/dashboard.js`

- Refs: `scripts`, `selectedScriptId`, `scriptStatus`.
- `loadScripts()`, `loadScriptStatus(id)`, `applyScript(targets, includeTemplate)`,
  `removeScript(...)`, `createScript/updateScript/deleteScript`.
- Sempre `addLog` com resumo (aplicados/pulados/falhos) + `pushToast`; falhas com
  `addLog(msg, false)`. Exportar no bloco `return {}` final.

### `ui/components/ScriptsView.js` (novo, espelha `ResultanteView.js`)

- **Lista/pills de scripts**: título, descrição, preview das prefs; botões
  **Novo / Editar / Excluir** (exclusão via `useDialogStore().confirm`).
- **Modal próprio** (classes `.pwm-modal*` de `ui/index.html:73-88`) para CRUD:
  título, descrição e linhas chave-valor (adicionar/remover linha, valor
  bool/int/str). **Nada de `alert/confirm/prompt` nativos** (banidos por
  `tests/test_ui_static.py`).
- **Status dos sites**: checkbox por linha, badge de estado
  (`aplicado` · `ausente` · `divergente` · `cifrado` · `sem perfil`),
  badge informativo `em uso` (efeito no reinício) quando `in_use`,
  "selecionar todos", contagem por ação no rótulo do botão
  (`Adicionar aos selecionados (n)`).
- **Linha fixa "Template — perfis novos"** acima da lista, com botões próprios
  Adicionar/Remover (fora do lote; D1).
- Botões desabilitados quando `store.activity.running` (guarda anti reentrada).
- Aviso "as prefs serão gravadas e terão efeito ao reiniciar o app" quando
  houver alvo `em uso` (D2 revisado: nada é pulado por estar em uso).
- Estados vazios: sem scripts / nenhum site disponível.

### `ui/components/Dashboard.js`

- 3ª aba no `nav-tabs` (`:123-142`): `selectTab('scripts')` → `store.loadScripts()`.
- Reordenar a cadeia `v-if/v-else` do corpo (`:143-147`) para montar
  `<ScriptsView />`.
- Guarda de modo edição (`v-if="store.currentMode !== 'edit'"` e watch em
  `:37-39`) mantida intacta.

## Etapa 6 — Testes e gates

- `tests/test_userjs.py`: parse; idempotência (aplicar 2× = mesmos bytes);
  divergent; remove de chave ausente = noop; CRLF; rollback em erro.
- `tests/test_scripts_api.py` (padrão `tests/test_phase4_api.py::_auth` +
  fixtures `conftest.py` que já monkeypatcham `profiles_io.REAL_PROFILES_DIR`):
  CRUD + validação 400; status a partir de dirs temporários; apply escreve o
  `user.js`; skip de cifrado/ausente com reason; alvo template; 401 sem
  sessão.
- `tests/test_ui_static.py`: novo teste afirmando `selectTab('scripts')`,
  `ScriptsView` montada, `store.loadScripts()`, ausência de modais nativos.
  Preservar asserts existentes (ex.: `">Personas</button>"` em `:191`).
- Gates: `ruff check .` → `mypy pwm adapter` → `pytest` →
  `./scripts/validate_phase4.sh` (parse ESM + importmap).
  Observação: o validador **reutiliza** um servidor vivo na `:8765` — com o
  serviço instalado rodando, passe `PWM_TEST_PASSWORD='<admin>'` ou rode o
  fluxo de API numa instância isolada (porta/env próprios).

## Riscos / verificações

- **Nomes de prefs de permissão** precisam de confirmação no Firefox antes do
  seed (Etapa 3); prefs não confirmadas não entram.
- Perfis **em uso** são gravados normalmente (D2 revisado em
  `docs/refactor-async-life-cycles.md` §2.3) — a UI orienta a reiniciar o PWA
  para o efeito valer.
- Batch não usa SSE (65 arquivos × 1 escrita é rápido); se virar gargalo, migrar
  para o padrão POST-fast + `Api.streamSSE` já existente.

## Fora de escopo (v1)

- Cópia de XPI/addons (dicionário) e qualquer ação que não seja pref.
- Tabela de intenção declarativa script×site / auto-aplicação em sites importados.
- Edição do namespace legado `data/profiles/` (personas).
- Descriptografar→editar→recifrar automaticamente.
