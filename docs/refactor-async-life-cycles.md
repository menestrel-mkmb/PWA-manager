# Plano: Ordenação A→Z + liberação de restrições pós-assíncrono

> Status: **implementado** (decisões confirmadas em 2026-10-08; código, testes
> e docs atualizados na mesma rodada).
> Branch de contexto: `refactor/async-normalization-life-cycles`.

## 0. Contexto

O sistema migrou de operações síncronas para um modelo assíncrono: mutações são
rápidas (DB + config derivado) e a aplicação pesada (cripto/descripto,
visibilidade, catálogo) acontece via reconciliação deferida
(`set_reconcile_pending(True)` → `bump_apply_generation()` → SSE
`converge_state()`, com flag persistente que sobrevive a crash — banner
"Sessão bloqueada … Reconciliar agora", `docs/fix-reconciliate-trigger.md`).

Com isso, três classes de restrição antiga perderam (ou podem ter perdido) a
justificativa, e algumas listas da UI ficaram com ordenação inconsistente.
Este plano registra a análise e as mudanças aprovadas.

---

## 1. Aspecto 1 — Ordenação A→Z por padrão

### 1.1 Diagnóstico

| Lista | Onde renderiza | Ordenação atual | Veredicto |
|---|---|---|---|
| Personas (sidebar) | `PersonaSidebar.js:70` | A→Z (`localeCompare`, `dashboard.js:95-97`; backend `ORDER BY sort_order, name` com `sort_order` sempre 0) | OK — manter |
| Sites (detalhe da persona) | `AppChecklist.js:103` | A→Z (`ORDER BY name`, `sites.py:36`) | OK — melhorar colação |
| Sites (modo edição, grupos selecionados→não selecionados) | `AppChecklist.js:89` | A→Z dentro de cada grupo (`dashboard.js:113-123`) | OK — manter |
| **Sites na página "Estado atual"** | `ResultanteView.js:119` | por `app_id` (hex, sem relação com o nome) — `effective.py:848` | **corrigir** |
| **Pendentes (grupos cripto/descripto)** | `ResultanteView.js:151,171` | por ULID de profile (`effective.py:278-286`, `851-868`) | **corrigir (dentro do grupo)** |
| **Painel/banner "Pendências"** | `PendingPanel.js:87` | cronológico por inserção (`effective.py:328-359,368-391`) | **corrigir → A→Z** (decisão explícita) |
| **Scripts (sidebar + grade)** | `ScriptsSidebar.js:33`, `ScriptsView.js:327` | ordem de criação — `ORDER BY sort_order, title` (`scripts.py:91`) com `sort_order = MAX+1` sempre distinto ⇒ o `title` nunca desempata | **corrigir → A→Z por título** |
| **Add-ons (cards)** | `AddonsSidebar.js:33`, `AddonsView.js:246` | por UUID da extensão (`addons.py:1090-1109`) | **corrigir → A→Z por nome** |
| **Add-on → linhas de perfil** | `AddonsView.js:336` | por ULID (`addons.py:1094`) | **corrigir → A→Z por nome do site** |
| Status por site dentro do detalhe de um script | `ScriptsView.js:439` | `ORDER BY name COLLATE NOCASE` (`scripts.py:336`) | OK — manter |

Regra geral aprovada: **A→Z por nome (case-insensitive) por padrão; agrupamentos
existentes são preservados, com a ordenação aplicada dentro de cada grupo.**

### 1.2 Mudanças (backend é a fonte única; UI só consome)

1. **Estado atual — sites** (`pwm/effective.py:835-849`):
   montar a lista e ordenar por `name.casefold()` (o `name` já cai para
   `app_id` quando ausente, então nunca é `None`). Substituir o
   `for app_id in sorted(state.site_profiles)` por iteração + `sort` final.

2. **Estado atual — pendentes** (`pwm/effective.py:851-868`): ordenar
   `pending_encrypt` e `pending_decrypt` por `label.casefold()` depois de
   construídos (`_profile_meta` já fornece `label` legível). Os dois arrays
   **continuam sendo grupos separados** (cripto / descripto) — a UI
   (`ResultanteView.js`) não muda. **Não mexer em `plan_actions()`**
   (`effective.py:271-299`): a ordem de execução do apply é indiferente.

3. **Painel/banner de pendências** (`pwm/effective.py get_pending():328-359`):
   ordenar o retorno enriquecido por `label.casefold()`. Cobre
   `GET /actions/pending` → `PendingPanel` e `store.pending` (ordem de
   reteste/retry não tem semântica — `_remove_pending` filtra por id).

4. **Scripts** (`pwm/scripts.py:91`):
   `SELECT * FROM scripts ORDER BY title COLLATE NOCASE, sort_order`.
   - `sort_order` permanece no schema e no import/export de JSON
     (`scripts.py:203-277`, `docs/scripts-tab-enhanced.md`) como legacy;
     deixa de ordenar a lista. Não há UI de reordenação manual hoje.
   - Vale para sidebar, grade, API e CLI de uma vez.

5. **Add-ons** (`pwm/addons.py overview():1066-1110`):
   - `items` ordenados por `addon_name.casefold()`
     (o `addon_name` já cai para `aid` quando desconhecido);
   - dentro de cada item, `profiles` ordenados por `site_name.casefold()`
     com `site_name is None` por último (perfis sem site vinculado).

6. **Sites** (`adapter/routes/sites.py:36`): `ORDER BY name COLLATE NOCASE`
   (hoje colação binária: `Z < a`), para ser consistente com as demais listas.

7. **Mantidos como estão**: personas (`localeCompare`), sites no modo edição
   (grupos selecionados→não selecionados), linhas de status do detalhe de
   script (`NOCASE`).

### 1.3 Testes novos

- `tests/test_effective_state_view.py`: sites de `GET /effective/state` em
  A→Z por nome; `pending_encrypt`/`pending_decrypt` em A→Z por `label`
  (grupos separados).
- `tests/test_scripts_api.py`: `GET /api/scripts` em A→Z por título
  (criar scripts fora de ordem alfabética e conferir).
- `tests/test_addons_api.py`: `items` em A→Z por `addon_name`; `profiles`
  em A→Z por `site_name`.
- Sites: asserção de ordem case-insensitive (ex.: `apple` antes de `Zebra`).
- Ordem de `get_pending()` em A→Z por `label`.

---

## 2. Aspecto 2 — Restrições que talvez não sejam mais necessárias

### 2.1 R1 — Editar persona com ela ativa: **RETIRAR**

**Hoje:**
- Frontend-only: `ui/stores/dashboard.js:290-304` —
  `if (p.enabled) { addLog("Desative a persona '<nome>' antes de editar."); return; }`
  e o botão "Editar apps" só aparece para personas inativas
  (`ui/components/PersonaSidebar.js:97`, `v-if="… && !p.enabled"`).
- Backend **nunca** checou `enabled`
  (`adapter/routes/personas.py:131-150`): `POST /personas/{id}/sites` em
  persona ativa já funciona.

**Por que é seguro retirar:**
- O save já é assíncrono: DB (`persona_sites` DELETE+INSERT) +
  `publish_config()` inline (rápido) + `_request_reconcile()` → flag
  `reconcile_pending` + bump de geração. O apply (cripto/visibilidade) é
  adiado e retomável: se a UI morrer entre POST e SSE, o banner/polling de
  `/status` reaplica depois.
- Perfis em uso não são force-lockados: a criptografia de perfil aberto vira
  `pending_lock` (`effective.py:526-531`) e entra no `PendingPanel`.
- Backend não tem perda de estado: membership antiga não é otimista/embrulhada
  — é relida do DB.

**Mudanças:**
1. `ui/stores/dashboard.js:294-297`: remover o bloco `if (p.enabled)`;
   **manter** a proibição da persona `'all'` (linha 293).
2. `ui/components/PersonaSidebar.js:97`: remover `&& !p.enabled` do `v-if`
   do botão de edição.
3. Nada mais bloqueia: `togglePersona`/toolbar continuam inacessíveis durante
   edição (mutual exclusion edit↔runtime é UX, não restrição de dados).

**Testes/docs:** não existe teste que publique a restrição; adicionar asserção
estática de que a string `"Desative a persona"` sumiu de `ui/` (guarda contra
regressão). Atualizar `docs/sidebar-reimagined.md` se mencionar a regra.

---

### 2.2 R2 — Modo de instalação: **RETIRAR SÓ O GUARD DE EDIÇÃO (a); MANTER (b)**

**Análise — a justificativa "perda de sites da lista" está obsoleta:**

1. **O modo não toca o DB.** `install_mode` é só uma chave em `runtime_state`
   (`pwm/db.py:40-44`). `sites` (PK `app_id`) e `persona_sites`
   (PK composta, `ON DELETE CASCADE`) não têm nenhum caminho de delete no
   switch; `_import_sites_from_config` é UPSERT aditivo
   (`adapter/routes/system.py:268-275`).
2. **Listas por-persona não se movem.** O modo só altera o config derivado
   (`merge.py:31-32`: modo ON → todas as personas; OFF → `WHERE enabled = 1`)
   e o estado efetivo (`effective.py:221-248`).
3. **Suspensão do catálogo é reversível** por design: backup único
   `config.json.pwm.bak` antes da primeira escrita + `restore_catalog()`
   byte-a-byte (`pwm/catalog.py:1-20`).
4. **A troca já é uma reconciliação deferida**: o POST
   (`system.py:143-166`) grava o flag, sobe/desce o watcher, reescreve o
   config ao vivo e chama `set_reconcile_pending(True)`; a UI dispara
   `runApply` e, se a UI morrer, o banner converge depois.
5. **O "invariante antigo"** ("em modo sync todas as personas/sites precisam
   estar ativos para não perder") hoje é garantido *estruturalmente* pelo modo
   ON (`merge.py:32`, `effective.py:221-222`) — não por ativação manual.

Ou seja: o único "sumiço" possível é do config derivado/launchers/catálogo
(reversível por re-ativar persona, ligar o modo ou `restore_catalog()`), nunca
de linhas do DB. **Não há mais risco de perda de sites da lista.**

**Os dois guards restantes (frontend-only; backend `system.py:143-166` não
tem guarda nenhuma):**

| | Guard | Origem real | Decisão |
|---|---|---|---|
| (a) | `:disabled="store.currentMode === 'edit' || …"` (`InstallModeToggle.js:24`) + check em `setInstallMode` (`dashboard.js:328-331`) + toolbar oculta em edição (`Dashboard.js:162`) | coerência de UI herdada da v1 (`b097050`), sem lastro de perda | **RETIRAR** |
| (b) | `… || store.activity.running` + spinner (`InstallModeToggle.js:24`) | incidente OOM por duplo-clique durante apply (`docs/fix-oom-crypt.md`, commit `cb2ed9a`) — reentrância, não perda | **MANTER** |

**Mudanças:**
1. `ui/components/InstallModeToggle.js:24`:
   `:disabled="store.activity.running"`.
2. `ui/stores/dashboard.js:327-331`: remover o check de `currentMode === "edit"`
   e a mensagem "Saia do modo de edição antes de entrar no modo instalação.";
   **manter** `if (activity.value.running) return;` (reentrada) e o resto.
3. `ui/components/Dashboard.js:162`: exibir a toolbar da seção Personas
   também em modo edição (sem isso a remoção de (a) não tem efeito visível):
   `v-if="store.mainTab === 'personas'"`.
4. `ui/stores/dashboard.js:144-148` (`load()`): hoje
   `if (im.enabled) currentMode.value = "install"` sobrescreveria o modo edit
   se o usuário alternar o modo durante a edição. Proteger: não sobrescrever
   `currentMode` quando `editingPersonaId` estiver setado (ou reafirmar
   `"edit"` após o `load()` no `finally` do `setInstallMode`).

**Testes/docs:** `tests/test_ui_static.py:147-154` — atualizar a asserção
exata da string `:disabled` para `"store.activity.running"` (spinner, ausência
de `alert(` e `pushToast` permanecem). Registrar em `docs/fix-oom-crypt.md` /
neste doc que (b) é guarda de reentrância/OOM, não de perda.

---

### 2.3 R3 — Perfil "em uso" na aba Scripts: **RETIRAR O SKIP (add-ons: manter)**

**Hoje:**
- `pwm/scripts.py site_status():316-317` → `("unavailable", "em uso")` via
  `profiles_io.is_profile_in_use()` (`/proc --profile` + flock em
  `.parentlock` — `profiles_io.py:137-159`).
- `_mutate():392-395` pula o alvo (`skipped` com reason), e a UI nem deixa
  selecionar (`ScriptsView.js:48-50` `selectable`, checkbox `:disabled` em
  `:440`), alerta "… serão pulados … Feche e reabra o PWA" (`:429-434`).
- Consequência prática: o alvo **não é escrito**; depois de fechar o PWA o
  usuário precisa rodar o batch de novo — o aviso de restart só se aplica aos
  alvos que de fato foram gravados.

**Por que é seguro retirar:**
- `user.js` é lido pelo Firefox **apenas na inicialização** e **nunca é
  escrito** por ele (ele grava `prefs.js`); gravar com o PWA aberto não
  corrompe nada e não é desfeito.
- A escrita já é protegida: `with profile_ops():` (serializa com
  pack/unpack), backup em `<profile>/.backups/user.js.<ts>` + rollback em
  erro (`profiles.py _edit_at`).
- Efeito é exatamente o que a UI já promete: "reinicie o app para as prefs
  terem efeito" — agora com a prefs de fato presente.
- Perfil **cifrado** (`dir` inexistente, `.aes` presente) e **ausente** não
  mudam: continuam indisponíveis/pulados.

**Mudanças:**
1. `pwm/scripts.py site_status()`: remover o check `is_profile_in_use`
   (linhas 316-317). Motivos remanescentes de `unavailable`:
   `sem profile` / `criptografado` / `perfil ausente`.
2. `pwm/scripts.py script_status()`: expor `in_use: bool` por item
   (somente display; calculado com `is_profile_in_use`, que tem cache de 2s).
3. `pwm/scripts.py _mutate()`: nada a mudar no fluxo — com o check removido o
   alvo em uso cai no caminho normal de escrita. Docstrings do módulo (linha 8)
   e de `_mutate` (linha 364) atualizados.
4. `ui/components/ScriptsView.js`:
   - `inUseItems` (`:59-61`) passa a filtrar por `i.in_use`;
   - alerta com novo texto, ex.:
     "`N` site(s) estão com o PWA aberto — as prefs serão gravadas e terão
     efeito ao reiniciar o app." (sem "serão pulados");
   - badge informativo por linha quando `it.in_use` (ex. `bg-info`,
     título "Perfil em uso: efeito ao reiniciar") sem esconder o status
     `aplicado/ausente/conflito`;
   - `UNAVAILABLE_LABEL` perde a entrada `"em uso"`.
5. **Mantido**: guard de add-ons
   (`pwm/addons.py guard_profile():674-684` → "Perfil '<id>' está em uso —
   feche o PWA e tente novamente"): add-ons gravam
   `extensions.json`/`.xpi` que o Firefox pode reescrever ao fechar — risco
   real de perda da mudança. Também mantidos: `resolve_real_pending_discard`
   (F9-D4, sync) e o modelo de `pending_lock` para criptografia.

**Testes/docs:**
- `tests/test_scripts_api.py:153` (`by_id["inuse"]["reason"] == "em uso"`)
  e `:203` (`"inuse": "em uso"` em `skipped`) → reescrever: com perfil em uso
  o alvo agora é **aplicado**; `in_use` aparece no status.
- `tests/test_ui_static.py:367-374` (`test_scripts_view_orients_unavailable_targets`)
  → atualizar para o novo copy (manter asserção de `em uso` e
  `:disabled="running`).
- Docs: `docs/scripts-tab.md` — D2 (linha 51), 131, 156, 161-163, 181, 196;
  `docs/scripts-tab-enhanced-v2.md:111-112` → deixar claro que o guard
  "em uso" segue valendo **para add-ons**, não mais para scripts.

---

## 3. Sequência de execução

1. `docs(refactor): plano` — este arquivo (`docs/refactor-async-life-cycles.md`).
2. Ordenação A→Z (seção 1.2, itens 1-7) + testes (1.3).
3. R1 — edição de persona ativa (2.1).
4. R2 — guard de edição do modo instalação (2.2).
5. R3 — "em uso" na aba Scripts (2.3) + docs de D2.
6. Verificação: `.venv/bin/pytest`, `ruff check .`, `mypy pwm/`.

## 4. Checklist de completude

- [x] Sites do "Estado atual" em A→Z por nome
- [x] Pendentes (cripto/descripto) em A→Z por label dentro de cada grupo
- [x] Painel/banner de pendências em A→Z por label
- [x] Scripts em A→Z por título (`COLLATE NOCASE`); `sort_order` legacy
- [x] Add-ons em A→Z por nome; linhas de perfil em A→Z por site
- [x] `/api/sites` com colação case-insensitive
- [x] Persona ativa editável (botão visível + store sem check; `'all'` proibida)
- [x] Toggle de modo instalação desbloqueado durante edição; guard
      `activity.running` mantido; `load()` não derruba modo edit
- [x] Perfis em uso graváveis na aba Scripts com aviso "efeito ao reiniciar";
      skips de cifrado/ausente mantidos; guard de add-ons mantido
- [x] Testes novos de ordenação + testes atualizados (static/API)
- [x] Docs atualizados (scripts-tab D2, sidebar-reimagined, este arquivo)
- [x] `pytest` + `ruff` + `mypy` verdes
