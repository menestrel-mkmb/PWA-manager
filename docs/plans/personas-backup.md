# Backup portátil de personas — import/export `pwm-personas` v1

> **Status: PROPOSTO (2026-10-15)** — supersedes
> `docs/plans/normalize-ui.md` D4/§7 ("Import/export de personas depende de
> endpoints novos") e o assert negativo `tests/test_ui_static.py:865-867`
> (`"personas não têm export/import (D4)"`). Objetivo: criar o
> import/export de personas em backend, CLI e UI, com envelope lossless e
> vínculo opcional site→perfil para restore "recuperável".

## 0 · Contexto e semântica

- **Manifesto (export default)** = CRUD de personas (id/nome/enabled/
  sort_order) + os sites de cada persona (`app_id`, `name`, `url`,
  `icon_url`) — exatamente o necessário para reconstruir as linhas do DB e
  regenerar `config.complete.json`. Restore em máquina nova: personas/sites
  recriados, config republicado; a **instalação dos PWAs segue externa**
  (o app nunca executa o binário firefoxpwa — FG-2,
  `docs/plans/firefoxpwa-guard-and-fresh-start.md`).
- **Backup completo (opcional, `profiles[]`)** = vínculo site→perfil
  (`sites.profile_id`). No import, se o dado local existe —
  `profile_path(pid)` (dir) → religa direto;
  `archive_path(pid)` (`.aes` em `data/real-profiles/`) → religa após
  `decrypt_check` com a chave da sessão/gate (**exige unlock**, por
  construção) — o perfil existente é reutilizado → histórico, cookies etc.
  Dado ausente ou chave divergente → o site é importado **sem** vínculo
  (fallback + report); nunca sobrescreve vínculo local existente sem
  comprovação.
- **Namespace de perfis**: só o real importa aqui
  (`sites.profile_id` → `data/real-profiles/<pid>.aes` +
  `~/.local/share/firefoxpwa/profiles/<pid>/`); o namespace do manager
  (`data/profiles/<persona>.aes`) fica de fora (`docs/reference/data-model.md`).
- **`all` é sintética**: nunca sai/entra no envelope como persona (é
  recriada por `_import_sites_from_config`); o `enabled` dela viaja como
  campo opcional de topo `all_enabled`. Sites órfãos (só em `all`) não são
  conteúdo de backup de persona (vivem em `sites`, intocados;
  `pwm vault export` cobre backup de máquina inteira).
- Padrão-alvo a copiar: envelope de scripts
  (`pwm/scripts.py:171-305`, `adapter/routes/scripts.py:65-83`,
  CLI `pwm/cli.py:716-777`, UI `ScriptsView.js`).

## 1 · Decisões (combinadas)

| # | Decisão |
|---|---|
| D1 | Import/export **só no catálogo** (`PersonasView` slot `actions`) — sem botões por persona na página interna (paridade com Scripts). |
| D2 | Envelope lossless `pwm-personas` v1: personas CRUD + sites + `profiles?` opcional — **não** config-shaped (config-shaped perde enabled/sort_order/multi-persona via dedup). |
| D3 | `all` excluída do envelope (o `enabled` viaja como `all_enabled` opcional de topo); sites órfãos (só em `all`) excluídos; no `replace`, `all` é protegida e sites nunca são removidos. |
| D4 | `profiles[]` opcional: no export vem do **cálculo em FS** (`decrypted|locked|missing`); no import o `state` do arquivo **não é confiado** (recomputado). |
| D5 | Import default **merge por id**; `--replace` só na CLI; UI **nunca** envia `replace: true` (mesma E5 de scripts). |
| D6 | Vínculo de perfil: dir → link; `.aes` + chave → `decrypt_check` → link senão skip; sem chave/dados/chave divergente → skip + report; vínculo verificado ganha de link divergente local. |
| D7 | Após import (rota e CLI): `publish_config()` + `set_reconcile_pending(True)`; UI: `load()` + `runApply`. |
| D8 | CLI novo grupo `pwm persona export/import` (paridade com `pwm script`), gate `_ensure_db_key()`, vault key via `_gate_vault_key`. |
| D9 | Dropdown "Exportar ▾" implementado com estado Vue local (`exportOpen` + `:class="{show}"` + `@focusout`) — **sem** `data-bs-toggle`: o `bootstrap.bundle` JS não é carregado hoje (só CSS, `ui/index.html:19-20`). |

## 2 · Formato do envelope `pwm-personas` v1

```json
{
  "format": "pwm-personas",
  "version": 1,
  "exported_at": "2026-10-15T18:00:00+00:00",
  "all_enabled": true,
  "personas": [
    {
      "id": "3f9a2c1b",
      "name": "Trabalho",
      "enabled": true,
      "sort_order": 2,
      "site_ids": ["01KV…"]
    }
  ],
  "sites": [
    {
      "app_id": "01KV…",
      "name": "DeepSeek",
      "url": "https://www.deepseek.com/",
      "icon_url": "https://www.deepseek.com/favicon.ico"
    }
  ],
  "profiles": [
    {"app_id": "01KV…", "profile_id": "01KV…", "state": "locked"}
  ]
}
```

| Campo | Presença | Regra |
|---|---|---|
| `format` / `version` | sempre | `"pwm-personas"` / `1` (erros: `Formato desconhecido` / `Versão não suportada`, como scripts) |
| `exported_at` | sempre | ISO-8601 UTC com segundos |
| `all_enabled` | export sempre; import opcional | ausente no import = não mexer na `all` |
| `personas[]` | sempre | lista obrigatória; id opcional (vazio → gerado `uuid4().hex[:8]` colisão-safe); `name` obrigatório não-vazio; `enabled` default `false`; `sort_order` opcional (ausente → max+1 na ordem do arquivo); `site_ids` opcional; **`id == "all"` rejeitado**; id duplicado no arquivo → erro |
| `sites[]` | sempre | lista obrigatória; `app_id` obrigatório não-vazio; `name`/`url`/`icon_url` opcionais; `app_id` duplicado no arquivo → erro |
| `site_ids` → refs | import | app_id precisa existir no `sites` do arquivo **ou** no DB local; senão erro |
| `profiles[]` | só backup completo | `app_id` (precisa existir em `sites` ou DB) + `profile_id` não-vazio; `state` informativo, ignorado no import |

Arquivo editado à mão nasce inativo (`enabled: false`), igual a
`rebuild_db_from_snapshot` (`pwm/sync.py:422-456`); o export sempre traz o
campo.

## 3 · Fases de implementação

### Fase 1 — Core: `pwm/personas.py` (novo)

1. Constantes e erro: `EXPORT_FORMAT = "pwm-personas"`,
   `EXPORT_VERSION = 1`, `class PersonaError(ValueError)`.
2. `export_personas(*, include_profiles: bool = False) -> dict`:
   - personas: `SELECT id, name, enabled, sort_order FROM personas WHERE
     id != 'all' ORDER BY sort_order, name` + `site_ids` por persona
     (`persona_sites`);
   - `sites` = união deduplicada dos `site_ids` (com `name/url/icon_url`);
   - `all_enabled` = `enabled` da `all` quando a linha existe;
   - `include_profiles`: para cada site com `profile_id` não-vazio, estado
     via `profiles_io.profile_path(pid).is_dir()` → `decrypted` (dir+`.aes`
     coexistindo conta como `decrypted`), senão
     `profiles_io.archive_path(pid).exists()` → `locked`, senão `missing`.
3. `import_personas(payload, *, replace: bool = False, key: bytes | None
   = None) -> dict` — duas passagens (tudo validado antes de qualquer
   escrita, como `import_scripts`, `pwm/scripts.py:251-271`):
   - **Passo 1 (validação)**: dict/format/version; listas `personas` e
     `sites`; `_validate_persona_entry` / `_validate_site_entry` /
     `_validate_profile_entry` (mensagens `Entrada #N: …`);
   - **Passo 2 (escrita)**:
     1. upsert `sites`: novo → `source='imported'`, `profile_id=''`;
        conflito → atualiza só `name`/`url`/`icon_url` (nunca
        `profile_id`, nunca `source`);
     2. upsert `personas` (`name`, `enabled`, `sort_order`) +
        `persona_sites` (DELETE + INSERT por persona);
     3. `all_enabled` presente + linha `all` existe → UPDATE;
     4. `replace=True` → `DELETE FROM personas WHERE id NOT IN
        (importados ∪ {'all'})` (cascade `persona_sites`); sites intactos;
     5. links (`profiles` presente): por entrada, estado recomputado no FS
        — dir → UPDATE `sites.profile_id`; `.aes` → se `key` é None skip
        (`sem chave`), senão `crypto.decrypt_check(aes, key)` → link ou
        skip (`chave divergente`); nenhum dos dois → skip (`sem dados
        locais`). Só escreve quando o link é verificado; skip nunca toca o
        `profile_id` existente.
4. Retorno: `{"created", "updated", "removed", "sites_created",
   "sites_updated", "linked", "unlinked"}`.

### Fase 2 — API: `adapter/routes/personas.py`

5. `PersonasImportIn(BaseModel)`:
   `{personas: list[dict], sites: list[dict], profiles: list[dict] | None
   = None, replace: bool = False}`.
6. `GET /api/personas/export?profiles=false` —
   `JSONResponse(export_personas(include_profiles=profiles), headers=
   {"Content-Disposition": 'attachment; filename="pwm-personas.json"'})`;
   `Depends(get_aes_key)` (auth igual ao resto do router).
7. `POST /api/personas/import` — monta o envelope
   `{format, version, personas, sites, profiles?}`, chama
   `import_personas(payload, replace=body.replace, key=aes_key)`;
   `PersonaError` → 400; em sucesso `publish_config()` +
   `_request_reconcile()` →
   `{status: "imported", ...counts, reconcile_pending: true}`.
   Rotas estáticas `/export` e `/import` não colidem com
   `/{persona_id}/…` (declarar perto de `list_personas`/`create_persona`
   por clareza).

### Fase 3 — CLI: `pwm/cli.py`

8. `persona_app = typer.Typer(...)` + `app.add_typer(persona_app,
   name="persona")` (junto aos grupos das linhas 405-414).
9. `pwm persona export [DEST=personas.json] [--with-profiles]`
   (padrão `scripts.py` CLI): `-` = stdout; `_ensure_db_key()`;
   `json.dumps(..., ensure_ascii=False, indent=2)` + `\n`.
10. `pwm persona import SRC [--replace/--merge]`: `-` = stdin; vault key
    via `_gate_vault_key` (None em FS-mode/DB plaintext → vínculos
    `.aes` pulados com aviso honesto); após import:
    `publish_config()` + `set_reconcile_pending(True)`; imprime
    `criados= atualizados= removidos= sites= vinculados= ignorados=`;
    `PersonaError`/JSON inválido/arquivo ausente → exit 1.

### Fase 4 — UI

**Store (`ui/stores/dashboard.js`)**

11. `exportPersonas(includeProfiles = false)`:
    `Api.get("/personas/export" + (includeProfiles ? "?profiles=true" : ""))`,
    reutiliza `_downloadJson` (`:847`) →
    `pwm-personas-YYYYMMDD.json` / `pwm-personas-full-YYYYMMDD.json`
    (stamp como `exportScripts`, `:678-683`); log + toast de contagem
    (personas + sites).
12. `importPersonas(payload)`: guarda de reentrada
    (`activity.value.running`), `setActivity({phase: "personas", message:
    "Importando personas..."})`,
    `Api.post("/personas/import", {personas: payload.personas,
    sites: payload.sites, profiles: payload.profiles || [],
    replace: false})`; resumo do retorno em log/toast; `await load()`;
    se `r.reconcile_pending` →
    `await runApply({title: "Aplicando personas importadas..."})`;
    `finally` zera activity. Expor no `return`.

**`ui/components/PersonasView.js`**

13. Setup: `running` (`computed(() => store.activity.running)`),
    `exportOpen = ref(false)`, `importInput = ref(null)`,
    `pickImport()` / `onImportFile(ev)` (FileReader como
    `ScriptsView.js:205-234`: `JSON.parse` com catch →
    `dialog.alert("Arquivo JSON inválido.")`; valida
    `data.format === "pwm-personas"` e listas → senão
    `dialog.alert("Arquivo não parece um export de personas (formato
    'pwm-personas' com listas 'personas' e 'sites').")`;
    `dialog.confirm` com contagens + "Mesclando por ID — personas
    existentes com o mesmo ID serão sobrescritas; vínculos de perfil
    serão religados aos dados locais quando existirem. A configuração
    será republicada e o estado aplicado em seguida." →
    `store.importPersonas(data)`).
14. Slot `actions` (ordem Exportar → Importar → Novo):
    - dropdown `position-relative` wrapper com `@focusout="exportOpen
      = false"`; botão `btn btn-sm btn-outline-success dropdown-toggle`
      (`bi-download`, `:disabled="running"`, `@click="exportOpen =
      !exportOpen"`); `<ul class="dropdown-menu dropdown-menu-end"
      :class="{ show: exportOpen }">` com 2 `dropdown-item`:
      "Manifesto (personas + sites)" → `exportPersonas(false)`,
      "Backup completo (com perfis)" → `exportPersonas(true)` (fecha o
      menu; menu permanece no DOM — só classe — então o click do item
      sempre dispara);
    - `Importar`: `btn btn-sm btn-outline-primary` (`bi-upload`,
      `@click="pickImport"`, `:disabled="running"`).
15. Hidden `<input ref="importInput" type="file"
    accept=".json,application/json" class="d-none"
    @change="onImportFile" />` **fora** dos `v-if` (mesma lição de
    `ScriptsView.js:279-281`). CSS novo nenhum (classes `.dropdown-*`
    do Bootstrap CSS).

### Fase 5 — Testes

16. **`tests/test_personas_io.py` (novo)**:
    - export: shape do envelope, exclusão de `all`/órfãos, `profiles`
      com estados dir/`.aes`/ausente;
    - import: round-trip merge idempotente; `replace` remove personas não
      listadas e preserva `all` e sites; matriz de validação (format,
      version, listas faltando, ids duplicados, ref inexistente,
      `id == "all"`);
    - vínculos: dir → linked; `.aes` chave correta → linked; chave
      divergente → skip; sem dados → skip; skip não sobrescreve
      `profile_id` existente; `key=None` → skip com `unlinked`.
17. **`tests/test_personas_api.py` (novo)**: auth 401 export/import;
    export payload + `Content-Disposition`; import merge/replace;
    `reconcile_pending` na resposta e `data/config.complete.json`
    republicado; 400 de validação. Padrão de fixtures igual a
    `tests/test_scripts_api.py` (`_auth`, `api_env`).
18. **`tests/test_cli.py`**: `pwm persona export -` (JSON stdout),
    round-trip import `--merge`/`--replace`, arquivo ausente/JSON inválido
    → exit 1, `--with-profiles`.
19. **`tests/test_ui_static.py`**: remover assert negativo 865-867 de
    `test_personas_catalog_view`; novos asserts: `"Exportar" in src`,
    `"Importar" in src`, `type="file"`, `pwm-personas` (validação),
    `dropdown-toggle`/`dropdown-menu`; store: `function exportPersonas`,
    `function importPersonas`, `Api.get("/personas/export`,
    `Api.post("/personas/import"`, `replace: false`, `pwm-personas-`.

### Fase 6 — Docs (delta)

20. **`docs/plans/personas-backup.md`** — este plano (status trocado para
    EXECUTADO na entrega).
21. **`docs/plans/normalize-ui.md`** — delta no cabeçalho: D4/§7
    superseded por este plano.
22. **`docs/reference/modules/personas.md` (novo)** — contratos
    `export_personas`/`import_personas`/`PersonaError` no formato
    `@purpose/@contract/@constraints` + linha no índice
    `docs/reference/modules/README.md`.
23. **`docs/reference/api.md`** — Personas: linhas `GET /export?profiles=`
    e `POST /import` na tabela (resposta com counts +
    `reconcile_pending`).
24. **`docs/reference/cli.md`** — novo grupo `## pwm persona` (export
    `[DEST] [--with-profiles]`, import `SRC [--replace/--merge]`).
25. **`docs/reference/ui.md`** — PersonasView: dropdown Exportar (2
    itens) + Importar em `actions`; store: `exportPersonas`,
    `importPersonas` na lista de ações.
26. **`docs/reference/modules/ui-dashboard.md`** — contratos
    `exportPersonas(includeProfiles)` / `importPersonas(payload)`.
27. **`docs/reference/workflows.md`** — seção curta "Backup de personas":
    ordem de restore = `pwm vault import` (bundle com `.aes`) →
    `pwm persona import --with-profiles`/UI completo (religa aos `.aes`
    restaurados); manifesto-only reconstrói a estrutura e a instalação
    dos PWAs é externa (firefoxpwa) seguida de `/sites/sync`.

### Fase 7 — Verificação

28. Gates: `ruff check`, `pytest` completo, `node --check
    ui/components/PersonasView.js ui/stores/dashboard.js`.
29. Smoke manual (uvicorn + navegador): exportar manifesto → apagar/alterar
    → importar (merge) → conferir catálogo e página interna → toggle;
    exportar completo → conferir `profiles` → importar em estado com
    `.aes` e ver toast de vínculos; CLI round-trip.

## 4 · Riscos

| Risco | Mitigação |
|---|---|
| `decrypt_check` faz stream do `.aes` inteiro (salt por arquivo, sem probe barato) | Só para entradas linkadas no import; sem chave → skip com report |
| Sites importados não instalados no firefoxpwa → `stale_site` no próximo manifesto de recovery | Mesmo comportamento de `rebuild-from-snapshot` hoje; resolução pelas ações existentes; sem auto-forget e sem auto-install (fora de escopo) |
| `tests/test_ui_static.py` string-based quebra | Asserts atualizados na mesma entrega (Fase 6/19); rodar `pytest tests/test_ui_static.py` a cada fase da UI |
| `--replace` destrutivo | Só CLI (`D5`); nunca remove `sites`; `all` protegida |
| Ambiguidade de vínculo (perfil local divergente) | D6: vínculo verificado no import ganha; skip nunca sobrescreve |
| Dropdown sem JS do Bootstrap | D9: estado Vue local, sem dependência nova |
| Bundle `pwm vault` não carrega `personas.json` | Fora de escopo; ordem de restore documentada (Fase 6/27): restaurar bundle primeiro, importar personas depois |

## 5 · Fora de escopo

- Export/import por persona (página interna) — D1; candidata futura.
- Instalação de PWAs pelo app (FG-2: o app não executa firefoxpwa) — o
  import reconstrói DB/config; instalação é externa + `/sites/sync`.
- `personas.json` dentro do bundle `pwm vault export/import` — a
  recuperação completa usa os dois artefatos na ordem (bundle → persona
  import).
- Sites órfãos (só em `all`) e estado `enabled` da `all` como conteúdo de
  persona — cobertos por vault/sync (D3).
- Mudanças de schema de DB.

## 6 · Pontos escolhidos como default (fáceis de reverter)

- Export default é **manifesto** (sem `profiles`); completo é escolha
  explícita no dropdown/`--with-profiles` (D4).
- `enabled` default `false` em arquivos editados à mão (export sempre
  traz o campo).
- Vínculo verificado sobrescreve `profile_id` divergente no import (D6) —
  reverter para "skip quando divergente" é uma linha.
- Dropdown custom em vez de dois botões (D9) — dois botões é um diff
  pequeno no slot `actions`.
- `all_enabled` incluído no export — remover a linha é trivial se o campo
  confundir.
