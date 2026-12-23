# Módulo `ui/stores/dashboard.js` — `useDashboardStore`

Store Pinia (setup style) do dashboard: personas, sites, modos, atividade (apply/lock), toasts, log, aba Scripts e aba Add-ons. Toda chamada HTTP passa por `Api` (contratos em [../../api.md](../../api.md)).

## Estado exportado (refs)

### Núcleo

| Ref | Tipo | Valor inicial | Contrato |
|---|---|---|---|
| `personas` | `Ref<array>` | `[]` | Lista da `GET /personas`. |
| `sites` | `Ref<array>` | `[]` | Lista da `GET /sites`. |
| `activePersonaId` | `Ref<string\|null>` | `null` | Persona ativa; rebaixada ao primeiro id válido em `load()` se deixar de existir. |
| `lockOnLogout` | `Ref<boolean>` | `true` | Cifrar perfis ao encerrar sessão. |
| `loaded` | `Ref<boolean>` | `false` | `true` após o primeiro `load()` bem-sucedido. |
| `error` | `Ref<string>` | `""` | Erro do `load()`; o valor nunca é renderizado — a falha vai ao `log` em vermelho. |
| `pending` | `Ref<array>` | `[]` | Pendências de lock (de `GET /actions/pending` e payloads SSE). |

### Atividade e feedback

| Ref | Tipo | Valor inicial | Contrato |
|---|---|---|---|
| `activity` | `Ref<object>` | `{ running: false, phase: "", current: 0, total: 0, message: "" }` | Indicador de progresso; `phase ∈ {"", "apply", "lock", "externo", "scripts", "addons"}`. |
| `toasts` | `Ref<array>` | `[]` | Toasts; cada item `{ id, message, type }`, removido por `setTimeout` (`ttl`, default `6000`). |
| `reconcilePending` | `Ref<boolean>` | `false` | Espelho da bandeira do backend (`GET /status`). |
| `firefoxpwaOk` | `Ref<boolean>` | `true` | Binário firefoxpwa no PATH; `false` ⇒ banner. |
| `resultante` | `Ref<object\|null>` | `null` | Cache da `GET /effective/state`, atualizado a cada progresso SSE/complete. |
| `log` | `Ref<array>` | `[]` | Últimos 50 registros (novos entram no início via `unshift`); também recebe entradas via callback `onLog`; limpo só localmente por `clearLog()`. |

### Máquina de modos e navegação

| Ref | Tipo | Valor inicial | Contrato |
|---|---|---|---|
| `currentMode` | `Ref<string>` | `"runtime"` | `"runtime" \| "edit"`. |
| `editingPersonaId` | `Ref<string\|null>` | `null` | Persona em edição (modo `edit`). |
| `mainTab` | `Ref<string>` | `"personas"` | Seção ativa do menu lateral: personas, scripts, addons ou config (Configuração). |
| `configPage` | `Ref<string>` | `"geral"` | Página em Configuração: `"geral"` \| `"perfis"` \| `"dados"` \| `"senhas"`. |
| `personaPage` | `Ref<string>` | `"catalogo"` | Página dentro da seção Personas: `"catalogo"` \| `"estado"` \| `"lista"` (default = catálogo — `normalize-ui.md` D9). |

### Aba Scripts

| Ref | Tipo | Valor inicial | Contrato |
|---|---|---|---|
| `scripts` | `Ref<array>` | `[]` | Catálogo da `GET /scripts`. |
| `selectedScriptId` | `Ref<string\|null>` | `null` | Seleção compartilhada (card da grade e item do menu mudam a mesma ref). |
| `scriptStatus` | `Ref<object\|null>` | `null` | Resposta de `GET /scripts/{id}/status`: `{items, template}`. |
| `scriptRun` | `Ref<object\|null>` | `null` | Último lote: `{action, ...resposta}`. |

### Aba Add-ons

| Ref | Tipo | Valor inicial | Contrato |
|---|---|---|---|
| `addonsList` | `Ref<array>` | `[]` | `r.items` da `GET /addons` — `[{addon_id, addon_name, profiles:[...]}]`. |
| `addonCapture` | `Ref<object\|null>` | `null` | Último envelope capturado. |
| `selectedAddonId` | `Ref<string\|null>` | `null` | Seleção (espelho de `selectedScriptId`); trocar zera `addonCapture`. |
| `addonInstallMode` | `Ref<string>` | `"dialog"` | Modo de instalação; espelha `GET/POST /settings/addon-install` (backend). |
| `silentConsent` | `Ref<boolean>` | `false` | Consentimento da instalação silenciosa; backend `runtime_state.addon_install`. |

## Computed

### `sortedPersonas`
- **@contract** Cópia de `personas` ordenada por `name` com `localeCompare`.

### `realPersonas` / `allPersona` / `unassignedPersona`
- **@contract** `realPersonas` = `sortedPersonas` sem as visões derivadas `all`/`unassigned`; `allPersona`/`unassignedPersona` = objeto virtual correspondente (ou `null`). `isVirtualPersona(id)` é o guard compartilhado para ações CRUD e contagens de personas.

### `activePersona`
- **@contract** `personas.find(p => p.id === activePersonaId)` \| `undefined`.

### `editingPersona`
- **@contract** `personas.find(p => p.id === editingPersonaId)` \| `undefined`.

### `sitesForActivePersona`
- **@contract** Sem persona ativa: todos os `sites`. Com persona: apenas os sites cujo `app_id` está em `activePersona.site_ids`.

### `sortedScripts`
- **@contract** Cópia de `scripts` ordenada por `title` com `localeCompare` (dinâmico sempre A→z — `normalize-ui.md` D5).

### `sortedAddons`
- **@contract** Cópia de `addonsList` ordenada por `addon_name` com `localeCompare` (dinâmico sempre A→z — `normalize-ui.md` D5).

## Actions — carga e convergência

### `load()`
- **@purpose** Recarrega todo o estado do dashboard em paralelo.
- **@contract**
  - **requisições** `Promise.all` de: `GET /personas`, `GET /sites`, `GET /settings/lock-on-logout` (`catch → {enabled:true}`), `GET /actions/pending` (`catch → {items:[]}`), `GET /status` (`catch → {reconcile_pending:false, firefoxpwa_ok:true}`), `GET /settings/addon-install` (`catch → null`).
  - **sideEffects** Aplica `GET /settings/addon-install` (modo/consentimento/policies) quando disponível (backend é a fonte da verdade; `silent` sem consentimento já vem como `dialog`). Ajusta refs conforme respostas; `currentMode` é apenas `runtime | edit` (não há mais modo instalação). Se `st.apply.running` e não há apply local → `startExternalPolling(st.apply)`; se não há apply e `activity.phase === "externo"` → `stopExternalPolling()`. Define `activePersonaId` se inválido; `loaded = true`; `addLog("Dados carregados com sucesso.")`.
  - **errors** Em qualquer falha: `error = e.message` e `addLog("Falha ao carregar dados: ...", false)`.

### `loadResultante()`
- **@purpose** Fonte única da aba Resultante.
- **@contract** `GET /effective/state` → `resultante.value`; em falha, `addLog("Falha ao carregar a resultante: ...", false)`. Nunca lança.

### `startExternalPolling(initial)`
- **@purpose** Acompanha apply em andamento no backend (F5/restart/outro cliente) via polling de `GET /status` a cada 2500 ms.
- **@contract**
  - **inputs** snapshot inicial `{current?, total?, message?}`.
  - **sideEffects** Guarda de reentrada (`if (pollTimer) return`); `activity ← running:true, phase:"externo"`; intervalo de 2,5 s que atualiza `reconcilePending` e o progresso enquanto `st.apply.running`; com rede fora o polling persiste (catch silencioso). Quando `running` cessa: `stopExternalPolling()`, log "Reconciliação concluída." e `load()`.

### `stopExternalPolling()`
- **@purpose** Encerra o polling externo.
- **@contract** Limpa o intervalo (`clearInterval` + `pollTimer = null`); se `activity.phase === "externo"`, zera a activity (`running:false, phase:"", current:0, total:0, message:""`). Comportamento sem polling ativo: apenas o reset condicional da activity.

### `runApply(opts)`
- **@purpose** Reconcilia o estado efetivo via SSE `POST /actions/apply`.
- **@contract**
  - **inputs** `opts {title, phase}` (default do título: `"Reconciliando estado..."`; phase default `"apply"`).
  - **outputs** Nenhum (internaliza os eventos).
  - **errors** Guarda anti-duplo-clique: retorno imediato se `activity.running`.
  - **sideEffects** Início: activity com `running:true` + log "Reconciliação iniciada...". Callbacks SSE: `progress` → `handleProgress` e recarrega `resultante` se já carregado; `complete` → log de cada item em `failed`, resumo `applySummary(data, "Reconciliação")`, toast (`warning` se falhas, senão `success`), `pending` atualizado e `loadResultante()`; `error` → `ok = false`, log + toast `danger`. `finally`: zera indicator e, se `ok`, `reconcilePending=false`; sempre `await load()`.
  - **events** Recuperados do backend: `progress`, `complete`, `error` — detalhados em [../../api.md](../../api.md#actions--apiactions).

### `runLock()`
- **@purpose** Encerra a sessão via SSE `POST /actions/lock`.
- **@contract**
  - Guarda: retorno `null` se `activity.running`.
  - Início: activity com `phase:"lock"` e mensagem conforme `lockOnLogout` ("Iniciando criptografia..." \| "Encerrando sessão...").
  - Callbacks: `progress` → `handleProgress`; `complete` → mensagem "Sessão encerrada sem cifrar perfis (lock no logout desligado)." se `data.disabled`, senão `applySummary(data, "Sessão encerrada")` + toast; `error` → log + toast `danger`; `wiped` → log "Chave removida da RAM.".
  - Falha do stream: se runtime error, log + toast `danger`.
  - `finally`: zera activity. Retorna o payload do evento `complete` ou `null`.

### `syncSites()`
- **@purpose** Importa sites do firefoxpwa e reconcilia.
- **@contract** `POST /sites/sync?reconcile=false` (com log de contagem `imported/updated/total_in_config`), seguido de `runApply()` padrão; em falha no sync, encerra com log + toast `danger`.

### `retryPending()`
- **@purpose** Reaplica locks adiados.
- **@contract** `POST /actions/retry`; log com contagem (`locked` + `hidden`) ou "nada a fazer (ainda em uso?)"; ao final `load()` + `loadResultante()`.
- **@example**
  ```js
  const store = useDashboardStore();
  await store.retryPending();
  ```

### `closePending(item, force)`
- **@purpose** Encerra o PWA pendente (default `force=false`) e reaplica o lock.
- **@contract**
  - **inputs** `item` com shape de `GET /actions/pending` (`{id, app_id?, profile_id?, label?}`); default de `force`: `false`.
  - **requisição** `POST /actions/close` com `{app_id: item.app_id || undefined, profile_id: item.profile_id || item.id, force}`.
  - **outputs** A resposta do backend (`{profile_id, pids, closed, forced, locked, hidden, pending, failed}`) ou `null` na falha.
  - **sideEffects** Log com estado ("encerrado" \| "ainda aberto", com contagem de ações); `pending.value = r.pending || []`; `loadResultante()` dispara sem await.

## Helpers internos (contrato referencial)

### `clearLog()`
- **@purpose** Limpa o log de atividade da UI.
- **@contract** `log.value = []`; não faz requisição nem altera o log do backend; exportado no retorno da store e usado pelo botão `Limpar` do painel de Configuração → Trocar senhas.

### `setActivity(patch)`
- **@contract** Mescla `patch` em `activity` (spread sem mutação de keys, versão íntegra substitui a anterior).

### `pushToast(message, type, ttl)`
- **@contract** Adiciona `{id: "${Date.now()}-${Math.random()}", message, type}` em `toasts`; `setTimeout` remove após `ttl` (default `6000`) filtrando pelo id.

### `handleProgress(data)`
- **@contract** `activity ← {current, total, message}` de `data`; log do progresso com throttle de 1000 ms (`lastProgressAt`), no formato `` `${message} (${n}/${total})` `` com `n = min(current+1, total)` (o `+1` converte índice para contagem humana); sem `total` loga só a mensagem.

### `applySummary(data, prefix)`
- **@contract** Monta string no formato `` `${prefix}: <itens>` ``. Bits reconhecidos: `data.encrypted || data.locked` → "N criptografado(s)"; `data.unlocked` → "N restaurado(s)"; `data.hidden` → "N oculto(s) do menu"; `data.shown` → "N exibido(s)"; `data.pending || data.skipped` → "N pendente(s)"; `data.failed` → "N falha(s)". Sem bits: `prefix: nada a fazer`.

## Actions — Personas

### `togglePersona(personaId)`
- **@purpose** Alterna `enabled` da persona e reaplica o estado.
- **@contract**
  - Guarda: só no modo `runtime` — caso contrário `addLog("Saia do modo de edição antes de alternar personas.")` e retorno.
  - `POST /personas/{id}/toggle`; em sucesso: `p.enabled = !prev` (o valor `prev` foi capturado antes da chamada), log "ATIVADA"/"DESATIVADA", `reconcilePending = true` quando a resposta traz `reconcile_pending`, e `runApply({title: "Aplicando persona '<nome>'..."})`.
  - **errors** Log "Falha ao alternar persona" e rollback `p.enabled = prev`.

### `createPersona(name)`
- **@purpose** Cria uma persona.
- **@contract** Retorno imediato se `name` sem conteúdo após `trim()`. `POST /personas` (nome trimado); em sucesso: push da resposta em `personas`, `activePersonaId = newP.id`, **`personaPage = "lista"`** (criar no catálogo navega para a página interna — `normalize-ui.md`), log de criação; em falha: log.

### `renamePersona(id, newName)`
- **@contract** Guarda de `name` vazio e de `isVirtualPersona(id)` (`all`/`unassigned`, log embutido). `POST /personas/{id}/rename`; atualiza `p.name` no estado local + log de renomeado; senão log de falha.

### `deletePersona(id)`
- **@contract** Confirmação via `useDialogStore().confirm(... {danger:true, label:"Excluir"})`; sem confirmação, retorno. `isVirtualPersona(id)` (`all`/`unassigned`) → log e retorno. `POST /personas/{id}/delete`; remonta `personas` sem a persona; `activePersonaId` rebaixado se apontava para ela; `exitEditMode()` se estava em edição; **`personaPage = "catalogo"`** (exclusão parte da página interna ⇒ volta ao catálogo); log de exclusão.

### `exportPersonas(includeProfiles)`
- **@purpose** Backup portátil de personas (docs/plans/personas-backup.md): baixa o envelope JSON da API.
- **@contract** `GET /personas/export` (`?profiles=true` quando `includeProfiles`); sucesso → `_downloadJson` com nome `pwm-personas[-completo]-<aaaammdd>.json` + log com contagem de personas; **errors** log + toast "Falha ao exportar personas".

### `importPersonas(payload)`
- **@purpose** Importa um backup baixado (merge por id — a UI nunca envia `replace`).
- **@contract** `POST /personas/import` com o payload lido do arquivo; sucesso → `load()` (recarrega personas/sites do servidor), `reconcilePending` quando a resposta traz `reconcile_pending`, log com contagens `{created, updated, removed}` e `runApply({title: "Aplicando personas importadas..."})`; **errors** log + toast "Falha ao importar personas" (JSON malformado é barrado na view antes de chamar a action).

### `selectPersona(id)`
- **@contract** `activePersonaId = id` e `personaPage = "lista"`.

### `selectEstadoAtual()`
- **@contract** Entrada fixa "<estado atual>" do menu lateral — `personaPage = "estado"`.

### `selectPersonaCatalog()`
- **@contract** Entrada fixa "Catálogo" do menu lateral — `personaPage = "catalogo"` (home da seção Personas).

## Actions — Modo de edição

### `enterEditMode(personaId)`
- **@contract** Bloqueado para as visões derivadas `all`/`unassigned` (`isVirtualPersona`, log embutido) e para persona inexistente. Defino `currentMode = "edit"`, `editingPersonaId`, `activePersonaId`, `mainTab = "personas"`, `personaPage = "lista"`; log "Editando persona '...'...".

### `exitEditMode()`
- **@contract** `currentMode = "runtime"`, `editingPersonaId = null`, log "Modo de edição encerrado."; `await load()`.

### `savePersonaSites(personaId, siteIds)`
- **@contract** `POST /personas/{id}/sites` (`{site_ids}`); atualiza `p.site_ids` local; `reconcilePending = true` quando a resposta traz `reconcile_pending`; log de contagem; `exitEditMode()` em sequência; `runApply({title: "Aplicando sites de '<nome>'..."})`.

## Actions — Configurações

### `setLockOnLogout(enabled)`
- **@contract** `POST /settings/lock-on-logout`; `lockOnLogout = resp.enabled`; log conforme o valor. Não utiliza guarda de atividade nem toasts.

## Actions — Scripts

### `loadScripts()`
- **@contract** `GET /scripts` → `scripts`; se `selectedScriptId` deixar de existir: `selectedScriptId=null` e `scriptStatus=null`; também chama `loadScriptStatus(selectedScriptId)`. Falha → log.

### `loadScriptStatus(id)`
- **@contract** Sem `id`: `scriptStatus = null`. Com `id`: `GET /scripts/{id}/status` → `scriptStatus`; falha → log.

### `selectScript(id)`
- **@contract** `selectedScriptId = id` e dispara `loadScriptStatus(id)` (fire-and-forget).

### `closeScriptDetail()`
- **@contract** `selectedScriptId = null`; `scriptStatus = null`.

### `runScriptBatch(action, targets, includeTemplate)` *(interna)*
- **@contract** Guarda: `null` se `!selectedScriptId` ou `activity.running`. Activity com `phase:"scripts"`, `total = targets.length`. `POST /scripts/{id}/{action}` com corpo `{targets, include_template}`; resultado gravado em `scriptRun` com `{action, ...r}`; log e toast do resumo (`applied/skipped/failed`); falhas individuais logadas; `loadScriptStatus(id)`; retorna `r` ou `null`; `finally` zera activity.

### `applyScript(targets, includeTemplate)`
- **@contract** Delega a `runScriptBatch("apply", targets, includeTemplate)`; default de `includeTemplate`: `false`.

### `removeScript(targets, includeTemplate)`
- **@contract** Delega a `runScriptBatch("remove", targets, includeTemplate)`; default de `includeTemplate`: `false`.

### `createScript(payload)`
- **@contract** `POST /scripts` → push em `scripts`, seleciona o id (`selectedScriptId`), `loadScriptStatus(s.id)`, log de criação, retorna o script. Falha → log + toast, retorno `null`.

### `updateScript(id, payload)`
- **@contract** `PUT /scripts/{id}`; substitui no array pelo índice; `loadScriptStatus(id)`; retorna o script ou `null` (falha → log + toast).

### `deleteScript(id)`
- **@contract** Confirmação via `useDialogStore().confirm(...)` (danger, label "Excluir"); sem confirmação → `false`. `DELETE /scripts/{id}`; remove do array e fecha o detalhe (`closeScriptDetail()`) se era o selecionado; retorna `true`. Falha → log + toast, retorno `false`.

### `exportScripts()`
- **@contract** `GET /scripts/export` → download de `pwm-scripts-{stamp}.json` (stamp `YYYYMMDD` via Blob + link temporário); log com contagem de `scripts` do payload (0 se não-array) + toast `success`; retorno `true`. Falha → log + toast, retorno `false`.

### `importScripts(payload)`
- **@contract** Retorno `null` se `activity.running`; activity `phase:"scripts"`. `POST /scripts/import` com `{scripts: payload.scripts, replace: false}` (`replace` nunca `true` pela UI; destrutivo só na CLI). Log/toast do resumo (`created/updated`); `await loadScripts()`; retorna `r` ou `null`; `finally` zera activity.

## Actions — Add-ons

### `syncAddonInstallMode()`
- **@purpose** Relê `GET /settings/addon-install` antes das decisões (fonte da verdade no backend).
- **@contract**
  - **inputs** nenhum (lê `GET /settings/addon-install`).
  - **outputs** `{mode, consent, corrected}`.
  - **sideEffects** Divergência "silent" sem consentimento vinda do backend já chega como `"dialog"`; sincroniza as refs `addonInstallMode`, `silentConsent` e `addonManagedPolicies`.
  - **observação** Invariante: instalação silenciosa exige consentimento registrado no backend.

### `setAddonInstallMode(mode)`
- **@contract** `POST /settings/addon-install {mode}`; atualiza as refs a partir da resposta.

### `setSilentConsent(ok)`
- **@contract** `POST /settings/addon-install {consent: !!ok}`; atualiza as refs a partir da resposta.

### `loadAddons()`
- **@contract** `GET /addons` → `addonsList = r.items || []`; se `selectedAddonId` deixar de existir: `selectedAddonId = null`. Falha → log.

### `selectAddon(id)`
- **@contract** `selectedAddonId = id`; `addonCapture = null` (slot de config é POR add-on: trocar zera a captura).

### `closeAddonDetail()`
- **@contract** `selectedAddonId = null`.

### `captureAddon(addonId, profileId)`
- **@contract**
  - Guarda: `null` se `activity.running`.
  - Activity `phase:"addons"`; `POST /addons/capture` com `{addon_id, profile_id: profileId || null}` → `addonCapture = r`; log + toast com sumário (**n** = nº de chaves em `r.keys`; **skipped** = `r.skipped.length`, chamado "de cache ignorada(s)"); `await loadAddons()`; retorna `r` ou `null`.

### `downloadAddonEnvelope(payload)`
- **@contract** Payload = envelope a baixar (`payload || addonCapture`); sem payload e sem captura: toast `warning` ("Nenhuma config para baixar: capture ou carregue um envelope.") e retorno. Com payload: download de `pwm-addon-{stamp}.json` e log do envelope baixado.

### `applyAddons(addonId, targets, options)`
- **@contract**
  - **inputs** `target: addonId, targets` + `options {sourceProfile, envelope, install}` (default `{}`).
  - Guarda: `null` se `!targets.length` ou `activity.running`.
  - Activity `phase:"addons"` com mensagem "Injetando add-on com config nos alvos..." (com `install`) ou "Importando config do addon nos alvos...".
  - `POST /addons/apply` com `{addon_id, source_profile: sourceProfile || null, envelope: envelope || null, install: !!install, targets}`.
  - `r.applied` / `r.skipped` / `r.failed` contados no log + toast; falhas individuais logadas como "Falha em '{profile_id}'".
  - `await loadAddons()`; retorna `r` ou `null` (falha → log + toast `danger`); `finally` zera activity.
  - **sideEffects do backend** Lote com guard_profile, seed opcional (quando `install` e UUID ausente), backup raw e verify: contratos em [../../api.md](../../api.md#add-ons--apiaddons).

### `installAddons(addonId, targets)`
- **@contract** Guarda idêntica ao apply (`!targets.length` \| `activity.running`); activity "Instalando add-on nos alvos..."; `POST /addons/install` com `{addon_id, targets}` (sem `mode` — backend usa o default `"seed"`); log + toast ("N instalado(s)/pulado(s)/falha(s)"); `loadAddons`; retorna `r` ou `null`.

### `runDialogInstall(addonId, profileIds)`
- **@purpose** Fila guiada 1-a-1 no modo diálogo — instala um PWA por vez, aguarda a detecção e só então abre o próximo.
- **@contract**
  - Guarda: `null` se `!profileIds?.length` ou `activity.running`.
  - Para cada pid em sequência: activity (`current = i`, `total`, mensagem com iteração atual); `POST /addons/install` `{addon_id, targets: [pid], mode: "dialog"}`; falha HTTP loga, soma `failures` e continua; resposta com `via` contendo `"start-url"` gera log/toast específicos (`via === "start-url"` = PWA não abriu, orientação manual via atalho).
  - Detecção: `await pollInstallStatus(addonId, [pid])`. Sem resolução: `POST /addons/install-cancel` ({addon_id, profile_id: pid}) — log "Timeout aguardando confirmação..." + toast; `failures++`.
  - Resolvido ≠ sucesso: perfil com `state === "cancelled"` (fecha sem confirmar) gera log + toast e `failures++`.
  - `await loadAddons()` entre giros.
  - **outputs** `boolean` — `failures === 0`. Toast final informativo (`warning` com falhas, `success` sem). `setActivity` zera antes do retorno final; `loadAddons()` no fim.

### `installAddonsSilent(addonId, targets)`
- **@contract** `POST /addons/install` com `{addon_id, targets, mode: "silent"}`; log "Policy: {word}" com `word` mapeado de `r.policy`: `added` → "entrada criada", `already-foreign` → "entrada já existia (policy)", `already-managed` → "registro atualizado"; toast de instrução para abrir os PWA; `loadAddons`; retorna `r` ou `null`.

### `pollInstallStatus(addonId, profileIds, timeoutMs)`
- **@purpose** Fila de detecção: consulta o backend a cada 2 s até prova em disco (uuid nos prefs) ou timeout.
- **@contract**
  - **inputs** addon id + lista de profile ids; default de `timeoutMs`: `300000` (5 min).
  - **outputs** A resposta de `/addons/install-status` que fecha a fila, ou `null` (falha de rede ou timeout).
  - **sideEffects** Entre giros `await loadAddons()` (grupos e badges ao vivo). Falha de rede (`_postTolerant` retorna `null`): log 'Falha ao consultar status' + retorno imediato `null`.

### `refreshInstallStatus(addonId)`
- **@contract** `_postTolerant("/addons/install-status", {addon_id})`; com resposta: `await loadAddons()` e, se `r.policy_removed`, toast `success` "Entrada da policy removida — instalação silenciosa concluída.". Retorna a resposta ou `null`. Não possui guarda de activity (uso async tolerante).

### `cancelPendingInstall(addonId, profileId)`
- **@contract** `_postTolerant("/addons/install-cancel", {addon_id, profile_id: profileId || null})`; com resposta: log de contagens (`r.cancelled.length` cancelado(s), `r.done.length` já instalado(s)) + toast `warning` + `loadAddons`; sem resposta: toast `danger`. Retorna `r` ou `null`.

### `removeAddonPolicy(addonId)`
- **@contract** `POST /addons/policy-remove` com `{addon_id}`; log de resultado (`policy_removed` = "entrada retirada" \| "não era nossa (preservada)") + contagens de `cancelled/done`; toast `success` quando `policy_removed`, senão toast `info`; `await loadAddons()`; retorna `r` ou `null`.

### `uninstallAddons(addonId, targets)`
- **@contract** Guarda padrão (`!targets.length` \| `activity.running` → `null`); activity "Desfazendo instalação do add-on..." (`phase:"addons"`); `POST /addons/uninstall`; log `Uninstall do addon: N restaurado(s).` + falhas individuais; toast `warning`/`success`; `loadAddons`; retorna `r` ou `null`; `finally` zera activity.

### `verifyAddon(addonId, profileId)`
- **@contract** `POST /addons/verify`; log conforme a resposta `r.state` e `r.keys`; toast `success` "Verify: {state}."; `await loadAddons()` nos dois caminhos (sucesso e falha); retorna `r` ou `null`.

### `rollbackAddon(addonId, profileId, ts)`
- **@contract** `POST /addons/rollback` com `{addon_id, profile_id, ts: ts || null}`; log `Rollback do addon em '{profileId}': {r.restored_files} arquivo(s).`; toast `success`; `loadAddons` no sucesso E na falha; retorna `r` ou `null`.

## Helpers internos de add-on (contrato referencial)

### `_resolvedInstall(pid, r)`
- **@contract** Verificação em ordem: `r.dialog` contém `pid` com `installed:true`, ou `r.silent` contém `pid` com `installed:true`, ou `pid` não está em `r.pending.dialog` nem listado em `r.pending.silent`.

### `_postTolerant(url, body)`
- **@contract** `Api.post` com catch → retorno `null` (falha de rede jamais lança).

### `_addonSummary(r)`
- **@contract** `` `${n} chave(s), ${skipped} de cache ignorada(s)` `` — com `n = Object.keys(r.keys || {}).length`.

### `_downloadJson(payload, filename)`
- **@contract** Baixa via `Blob` + link temporário + `URL.revokeObjectURL`.

Máquina de modos e navegação completa: [../state-machines.md](../state-machines.md#modo-e-navegação-ui-uistoresdashboardjs). Máquina de instalação de add-on: [../state-machines.md](../state-machines.md#instalação-de-add-on-ui--polling).
