# Fase 12 — Integração seamless de sites instalados fora do manager

> Origem: bug reportado pelo usuário (2026-09-25): sites instalados pelo
> runtime do **Firefox PWA** com o manager desligado aparecem como
> *"Site removido do Firefox PWA"* (`stale_site`) e chegam "errados, desativados
> e criptografados". Pedido explícito: ao iniciar, os novos perfis não mapeados
> devem ser **integrados seamless** ao `config.complete.json`, mostrar
> **sem persona vinculada** — e, se a `all` estiver desativada, cair numa
> **persona TEMP ativa**; se a `all` estiver ativa, entrar nela e pronto.

---

## 0. Causa-raiz e evidências (forense)

Reconstituído na própria máquina do usuário (2026-09-25):

| ID | Achado | Evidência |
| :-- | :--- | :--- |
| F12-1 | **O manager removeu as duas entradas** do `config.json` do firefoxpwa | `data/pwm.log:1512` — `2026-09-24T21:54:52 [INFO] pwm.catalog: Catálogo atualizado: 2 suspensos, 2 profiles removidos`. É a assinatura de `resolve_catalog_reapply()` (única chamadora de `apply_catalog` **sem** o log `apply_state:` correspondente): a UI mostrou `catalog_drift` e a resolução reaplicou a suspensão. |
| F12-2 | Os 2 sites somem **exatamente** do DB, não do catálogo | DB: 89 sites · `config.json`: 87 · `config.json.pwm.bak` (11/09): 87 · `db − native` = `01M360X9J1SDDC2G9NQR02Y3MG` (**Mercado Livre**) e `01M361157QYE953CSQD38NJ30A` (**hanime**) — os mesmos do print do usuário. |
| F12-3 | **Nenhuma persona** para os 2 sites | `persona_sites`: 87 sites têm persona real (87 também em `all`, 0 só em `all`), **2 órfãos** = os mesmos ids. |
| F12-4 | Fora do `config.complete.json` | `data/config.complete.json` (20/09) monta personas por `JOIN persona_sites` — órfão não entra em persona nenhuma. |
| F12-5 | `stale_site` é **falso positivo** do detector | `suspended_sites()` = `backup − atual` = ∅ (os 2 nunca estiveram no backup de 11/09). `stale = db(89) − fw(87) − ∅ = {2}` → rótulo *"Site removido do Firefox PWA"* (`ui/components/RecoveryView.js:14`). |
| F12-6 | Launcher e profile continuam intactos | `FFPWA-01M360X9J1SDDC2G9NQR02Y3MG.desktop` (22/09) e `FFPWA-01M361157QYE953CSQD38NJ30A.desktop` (22/09) visíveis; profile dirs com 66/64 arquivos; `data/real-profiles/` **vazio** (nunca cifrados — só a lista sumiu). |

**Cadeia causal:** import sem atribuição → site órfão → `compute_effective_state`
exclui a `all` do OU (Fase 6/D3) → **inativo** → `apply_catalog` retira a
entrada do `config.json` do firefoxpwa → o backup (frozen, F11-D6) não o
conhece → o sync reporta `stale_site`. O `firefoxpwa site launch <id>` do
`.desktop` passa a falhar (`Web app does not exist`).

---

## 1. Decisões de arquitetura (fechadas)

| # | Decisão | Escolha |
| :-- | :--- | :--- |
| F12-D1 | Casa dos órfãos | `_import_sites_from_config` atribui a **todo** site sem `persona_sites` a balde `all` — a regra antiga era um tiro único ("só se a `all` estiver vazia") e nunca mais alcançava sites novos. O import também chama `publish_config()` (snapshot **e** config vivo) para o site já nascer no `config.complete.json`. |
| F12-D2 | `all` desabilitada | Cria (ou reaproveita) a persona **`temp-new` / "Novos sites"** com `enabled=1` e atribui os órfãos a ela. O balde OFF é master-switch dos não atribuídos; a TEMP garante que site novo nunca nasça oculto/cifrado. |
| F12-D3 | Semântica da `all` | `all` **continua fora do OU** quando o site tem outras personas (Fase 6/D3 intacta: *all é view, não membership*), mas vale como **balde de não atribuídos**: site cuja **única** persona é `all` é ativo enquanto a `all` estiver habilitada. |
| F12-D4a | Suspensão reversível | `_extend_backup()` grava no `.pwm.bak` **cada entrada que vai ser removida** antes de removê-la. Passa a valer para sites instalados depois do snapshot — e `suspended_sites()` passa a enxergá-los. |
| F12-D4b | Entrada perdida | Entrada de site **ativo** ausente do catálogo **e** do backup é reconstruída do DB (`rebuild_entry`): `manifest_url` = `data:application/manifest+json;base64` com manifest mínimo + `document_url` (exigência do próprio firefoxpwa: *"The document URL is required when the manifest URL is a data URL"*). Só quando o **launcher ainda existe** (§F12-D5). |
| F12-D5 | O que é `stale` | `stale = candidatos − restorable_sites(candidatos)`, onde `restorable` = tem `.desktop`/`.deskcrypt`. A suspensão mexe só no `config.json` e preserva launcher+profile; o `firefoxpwa site uninstall` apaga o launcher → ali continua sendo stale de verdade. |
| F12-D6 | Semântica de "sem persona" | `GET /api/sites` passa a contar **personas reais** (sem o `+1` artificial do balde `all`, que também duplicava o nome "All") e devolve `unassigned`. UI: badge **"sem persona"**. |

---

## 2. F1/F2 — Import com casa (F12-D1/D2)

`adapter/routes/system.py::_import_sites_from_config`:

- `orphans` = sites sem **nenhuma** linha em `persona_sites` (inclui os recém-importados).
- cada órfão → `INSERT OR IGNORE ... ('all', ?)` (contagem em `assigned`);
- se a `all` existir com `enabled = 0` → `temp-new` / "Novos sites"
  (`enabled=1`, `sort_order=9999`) recebe os mesmos órfãos (`temp_persona`);
- `imported or assigned` → `publish_config()` (grava `data/config.complete.json`
  + `LIVE_CONFIG_PATH`); o `_sync_live_config()` do boot vira no-op.

Retorno ganhou `assigned` e `temp_persona` (chaves antigas preservadas).

## 3. F3 — `all` como balde (F12-D3)

`pwm/effective.py::compute_effective_state` — a cláusula de ativos virou `UNION`:

```sql
SELECT DISTINCT ps.app_id FROM persona_sites ps
  JOIN personas p ON p.id = ps.persona_id
  WHERE p.enabled = 1 AND p.id != 'all'
UNION
SELECT ps.app_id FROM persona_sites ps
  WHERE ps.persona_id = 'all'
    AND NOT EXISTS (SELECT 1 FROM persona_sites o
                     WHERE o.app_id = ps.app_id AND o.persona_id != 'all')
    AND EXISTS (SELECT 1 FROM personas WHERE id = 'all' AND enabled = 1)
```

Site em `all` **+** persona desabilitada continua inativo (guarda
`test_all_persona_is_ignored_in_calculation` intacta). Na máquina real **0**
sites são `all`-only, então a regra só alcança os 2 órfãos.

## 4. F4 — Catálogo sempre reversível (F12-D4a/b)

`pwm/catalog.py`:

- `_extend_backup(path, current, inactive, bak)` — roda **antes** da remoção;
  adiciona ao backup as entradas (e metadados de profile) que vão sair do
  catálogo e devolve o backup já ampliado como fonte de reativação.
- `restorable_sites(candidate_ids)` — filtragem por launcher
  (`pwm.desktop.find_desktop`, que cobre `.desktop` **e** `.deskcrypt`).
- `rebuild_entry(app_id)` — `(site_entry, profile_entry)` a partir de
  `sites.{name,url,icon_url,profile_id}`; campos iguais aos que o firefoxpwa
  2.20.0 grava (`config` com 13 campos, `custom_protocol_handlers` como
  **lista**, `categories`/`keywords` como `null`, `manifest` com tipos JSON
  nativos).
- `apply_catalog` ganhou o bloco de restauração (best-effort, `try/except`)
  e devolve `restored` no retorno.

**Validação do formato** (fora do suite): cópia do `config.json` real em
sandbox (`XDG_DATA_HOME`) com as duas entradas reconstruídas →
`firefoxpwa profile list` lista os perfis com URL correta e
`firefoxpwa site update 01M360X9J1SDDC2G9NQR02Y3MG` responde **"Web app
updated!"** (parse do data URL aceito). Erros de forma encontrados no caminho
e corrigidos: `custom_protocol_handlers` como mapa → *invalid type: map,
expected a sequence*; `categories`/`keywords` como lista em `config`.

## 5. F5 — Detector de `stale` (F12-D5)

`pwm/sync.py::run_sync`:

```python
suspended = catalog.suspended_sites()
candidates = db_sites - fw_site_ids - suspended
stale = candidates - catalog.restorable_sites(candidates)
```

`resolve_stale_forget` ("Remover do DB") continua a ação para o caso real.

## 6. F6 — "sem persona vinculada" na UI (F12-D6)

- `adapter/routes/sites.py`: `persona_count` = contagem de personas **reais**
  (subquery com `ps.persona_id != 'all'`), `persona_names` só das reais
  (acabou o `+1`/`["All"] + ...` que inflava a contagem e duplicava o nome) e
  `unassigned` booleano.
- `ui/components/AppChecklist.js`: badge `bg-warning` **"sem persona"**
  (com tooltip *"Ainda não vinculado a nenhuma persona (só no balde All)"*);
  o badge "N personas" passou a ser `v-else-if`.
- Os órfãos aparecem na sidebar em **All** (o `site_ids` da `all` é a lista
  completa de sites em `adapter/routes/personas.py`).
- ⚠️ A condição `persona_count > 1` escondia a tag dos sites de **uma** única
  persona real (69 dos 89) — sintoma reportado como "o count sumiu". Corrigido
  na §12 (F12-D6.1), junto com a contagem reativa (F12-D6.2).

---

## 7. Docs atualizadas nesta fase

| Doc | Mudança |
| :-- | :--- |
| `docs/Fase12.md` | novo (este arquivo). |
| `docs/Fase11.md` | §5 (F11-D6) ganhou remissão ao `_extend_backup` da F12-D4a. |

## 8. Estratégia de testes (guardas)

| Teste | O que trava |
| :-- | :-- |
| `tests/test_seamless_integration.py::test_new_external_sites_are_integrated_not_stale` | Repro do incidente: órfãos → `all`, presente no `config.complete.json`, ativos, `plan.encrypt_profiles == []`, catálogo intacto, **zero** `stale_site`. |
| `...::test_new_sites_go_to_temp_persona_when_all_disabled` | `all` off → `temp_persona == "temp-new"`, persona ativa, órfãos em `all` + TEMP, ativos e no complete JSON. |
| `...::test_new_site_suspension_is_visible_and_reversible` | Site pós-backup suspenso **entra no backup** (`suspended_sites()` o conhece → não é stale) e volta na reativação. |
| `...::test_lost_entry_is_restored_when_launcher_remains` | Caso do 24/09: entrada perdida + launcher presente → reconstruída (manifest data URL decodificável, profile recriado) e não é stale. |
| `...::test_site_removed_from_firefoxpwa_is_stale` | Falso-negativo proibido: sumiu sem launcher continua `stale_site`. |
| `...::test_api_sites_flags_site_without_persona` | `unassigned`/`persona_count`/`persona_names` honestos. |
| `tests/test_effective.py::test_all_only_site_is_active_while_all_enabled` | F12-D3 (positivo). |
| `tests/test_effective.py::test_all_only_site_is_inactive_when_all_disabled` | `all` off = master-switch do balde. |
| `tests/test_phase4_api.py::test_resolve_missing_forget_removes_persona` | "Esquecer persona" limpa `persona_sites` (F12-D7). |
| `...::test_delete_persona_cleans_assignments` | `DELETE` de persona não deixa associação órfã; o site segue vivo (F12-D7). |

## 9. Critérios de aceite

- [x] Site instalado pelo runtime com o manager desligado → importado, com casa
      (`all` ou TEMP), no `config.complete.json`, **ativo** e sem `stale_site`.
- [x] `all` desabilitada nunca deixa site novo oculto/cifrado/suspenso.
- [x] Suspensão é sempre reversível (backup ampliado) e visível ao detector.
- [x] Entrada perdida com launcher é reconstruída e aceita pelo firefoxpwa.
- [x] Remoção real no firefoxpwa continua sendo reportada.
- [x] Tag de contagem sempre visível e reativa (`1 persona` / `N personas` /
      `sem persona`) — F12-D6.1/D6.2.
- [x] `ruff` limpo · `mypy pwm adapter` limpo · **311 testes** · cobertura `pwm` **87%**.

## 10. Riscos e mitigações

| Risco | Mitigação |
| :-- | :--- |
| Reconstrução aproxima o manifest (ícone/descrição vêm só do DB). | `firefoxpwa site update` completa metadados a partir do data URL; validar com `profile list`/`site update` em sandbox antes de aplicar. |
| Launcher ausente → entrada não restaurada (fica "perdida" mas não stale). | `_extend_backup` cobre todo caso novo; o cenário residual é antigo/raro. |
| `all` off esconde órfãos antigos (master-switch). | Intencional (F12-D2) + TEMP cobre os **novos**. |
| Restaurar o que o usuário desinstalou à mão. | Critério do launcher: `firefoxpwa site uninstall` apaga `.desktop` → não restaura e segue stale. |

## 11. Status de implementação

**Concluída e implantada.** Commit `549dcb1`; adapter reiniciado com o código
novo e cura aplicada na máquina real: órfãos para `all`, `config.complete.json`
republicado (17 personas), `config.json` e `.pwm.bak` com 89 sites (Mercado
Livre e hanime restaurados) e `run_sync()` sem anomalias.

**Pós-implantação:** a tag de contagem e a limpeza de associações foram
corrigidas na §12 — 311 testes, `ruff`/`mypy` limpos, cobertura `pwm` 87%.

---

## 12. Correções pós-implantação (tag de contagem e associações)

Sintomas reportados após a Fase 12: *"a tag de quantidade de personas não está
atualizando — o hook dela sumiu"* e *"criptografei, perdi as informações de
personas: os sites continuam na lista, mas o count sumiu"*.

### F12-D6.1 — A tag passou a ser sempre visível

`persona_count` deixou de contar o balde `all` (F12-D6), mas a condição do badge
continuou `> 1` → todo site de **uma** única persona real ficou sem tag (69 dos
89 sites). O tooltip (nomes das personas) sumiu junto, o que parecia perda de
dados. Agora:

| Contagem | Tag |
| :--- | :--- |
| `0` | `sem persona` (amarela, tooltip do balde All) |
| `1` | `1 persona` |
| `N>1` | `N personas` |

### F12-D6.2 — Contagem reativa (o "hook" que faltava)

A tag lia `site.persona_count` do snapshot de `GET /api/sites`, recarregado só
por `load()` — criar/excluir persona não mexia nele, então a contagem ficava
defasada. `AppChecklist` agora deriva `{count, names}` num `computed` a partir
de `store.personas` (excluindo `all`), que **todos** os mutations já atualizam:
`createPersona`, `deletePersona`, `savePersonaSites` (`p.site_ids = ...`) e
`load()`. Sem refetch extra: a tag reage na mesma renderização.

### F12-D7 — Associações órfãs de persona

Dois caminhos apagavam a `personas` e deixavam as `persona_sites` para trás:
`POST /personas/{id}/delete` e a resolução `missing_profile → forget`
(`resolve_missing_forget`). A `persona` fantasma inflava `persona_count`
(enquanto `persona_names`, que faz `JOIN personas`, vinha vazio → `unassigned`
mentiroso). Ambos removem as associações no mesmo `with get_connection()`.

### Guards

- `tests/test_phase4_api.py::test_resolve_missing_forget_removes_persona`
- `tests/test_phase4_api.py::test_delete_persona_cleans_assignments`
- UI sem build: a correção vale no próximo reload da página; a alteração de
  backend (`personas.py`/`sync.py`) exige reinício do adapter.
