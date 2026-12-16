# Módulo `ui/stores/auth.js` — `useAuthStore`

Store Pinia (setup style) da máquina de estados de autenticação. Estados de `state`: `bootstrap` | `setup` | `login` | `unlock` | `recovery` | `locking` | `dashboard` | `expired`.

## Estado exportado (refs)

| Ref | Tipo | Valor inicial | Contrato |
|---|---|---|---|
| `state` | `Ref<string>` | `"login"` | Estado da máquina de autenticação. |
| `errorMessage` | `Ref<string>` | `""` | Mensagem da última falha; limpo antes de cada tentativa e nos retornos para `login`. |
| `errorTone` | `Ref<string>` | `"danger"` | Tom do alerta (`"danger"` \| `"warning"`); fica `"warning"` no login quando a senha admin está correta e a mestra difere (`e.status === 401`), e é resetado para `"danger"` em bootstrap/login/unlock/backToLogin/ackSessionExpired/onLockComplete/hardExpire. |
| `sessionExpired` | `Ref<boolean>` | `false` | Modal "Sua sessão expirou"; só vira `true` fora dos estados de senha/lock (idempotente em N pedidos paralelos). |
| `expiresAt` | `Ref<number>` | `0` | Prazo absoluto da sessão em ms local (`Date.now() + expires_in*1000`), usado pelo timer e pela checagem ao voltar para a aba. |

### `currentView`

- **@purpose** Nome do componente de view correspondente ao estado — mantém o Dashboard montado durante `locking` (o SecureLockBtn conduz o fluxo a partir do Dashboard montado).
- **@contract**
  - `"bootstrap"` → `null`
  - `"login"` → `"LoginView"`
  - `"unlock"` → `"UnlockView"`
  - `"recovery"` → `"RecoveryView"`
  - `"expired"` → `null` — Dashboard desmontado: nenhum dado da aba fica no DOM.
  - default (`locking` e `dashboard` incluídos) → `"Dashboard"`

## Actions

### `login(password)`

- **@purpose** Autentica com a senha admin e executa o auto-unlock com a MESMA senha (senha única).
- **@contract**
  - **inputs** senha admin em texto.
  - **sideEffects** `Api.post("/auth/login", { password })`; limpa `errorMessage` e zera `errorTone="danger"` no início. Em caso de sucesso no auto-unlock, segue `finishUnlock()`. Em falha do auto-unlock (`409` sem sentinel ou `401` divergente): `state.value = "unlock"`; `401` → mensagem honesta `t("login.masterDifferent")` com `errorTone="warning"`; outros erros → `e.message` com `errorTone="danger"` — cai na tela de unlock dedicada (`UnlockView` usa `alert-warning` no tom warning e `alert-danger` nos demais).
  - **errors** Lança (rethrow) se o próprio `/auth/login` falha; `errorMessage = e.message`.
- **@constraints** Só os 32 bytes derivados saem do navegador no unlock; a senha em texto só vai para `/auth/login`.

### `unlock(masterPassword)`

- **@purpose** Confirmação explícita na tela de unlock (única capaz de criar o sentinel).
- **@contract**
  - **inputs** senha mestre (vive apenas neste escopo funcional).
  - **sideEffects** `postDerivedKey(masterPassword, true)`; em sucesso `finishUnlock()`; limpa `errorMessage` no início.
  - **errors** Rethrow após registrar `errorMessage = e.message`.

### `enterLockingMode()`

- **@purpose** Transiciona para o estado `locking` sem desmontar o Dashboard.
- **@contract** `state.value = "locking"`; sem retorno, sem erros.

### `onLockComplete()`

- **@purpose** Finaliza o fluxo de lock e volta à tela de senha.
- **@contract** `state.value = "login"`; `errorMessage.value = ""`.

### `backToLogin()`

- **@purpose** Volta da tela de unlock (ação "Voltar"), limpando a mensagem residual da tentativa anterior.
- **@contract** `state.value = "login"`; `errorMessage.value = ""`.

### `checkSession()`

- **@purpose** Confirma o prazo com o servidor no instante do vencimento e reagenda; é o callback do timer e da volta à aba.
- **@contract** `Api.get("/auth/session")`; `200` → `scheduleExpiry(body.expires_in)` (cobre sessão renovada em outra aba); `401`/`403`/falha de rede → `hardExpire()` (fail-closed); se `sessionExpired` já é `true`, não reagenda.

### `ackSessionExpired()`

- **@purpose** Confirma o modal de sessão expirada e volta à tela de senha.
- **@contract** limpa o timer e `expiresAt`; `sessionExpired.value = false`; `errorMessage.value = ""`; `state.value = "login"`.

### `handleSessionExpired()` *(interno — registrado via `onSessionExpired`)*

- **@purpose** Trata 401/403 em qualquer chamada (exceto as de senha) como sessão morta, delegando a `hardExpire()`.
- **@contract** idempotente via `sessionExpired`; o estado vira `login` somente quando o usuário clica em OK (`ackSessionExpired`).
- **@constraints** 401 de `/auth/login` e `/auth/unlock` NÃO é expiração (senha errada) — filtrado no cliente HTTP.

### Funções internas do ciclo de expiração

- `scheduleExpiry(seconds)`: limpa o timer anterior, grava `expiresAt` e agenda `checkSession` com `expires_in` relativo do servidor.
- `hardExpire()`: chamado pelo timer, pela checagem ao voltar à aba ou por 401/403. Limpa o timer, chama `useDashboardStore().reset()`, marca `sessionExpired` e muda para `state = "expired"`. Ignorado em `login`, `bootstrap`, `setup`, `expired` e `locking` (o secure lock em andamento termina no login).
- `onReturnToTab()`: em `visibilitychange`/`focus`/`pageshow`, expira na hora se `Date.now() >= expiresAt`; senão revalida com `checkSession()` (timers de aba em segundo plano são estrangulados).
- `finishUnlock()` agenda a primeira checagem ao entrar em `dashboard`/`recovery`.

## Funções internas (não exportadas — contrato referencial)

### `postDerivedKey(masterPassword, confirmed)`

- **@purpose** Deriva a chave no browser (PBKDF2) e envia para `/auth/unlock`.
- **@contract**
  - **fluxo** `Api.get("/config/crypto-params")` → `CryptoUtil.deriveKey(masterPassword, params.salt_b64, params.iterations)` → `Api.post("/auth/unlock", { aes_key_b64, confirmed })`.
  - **parâmetro `confirmed`** `false` = fluxo automático pós-login (backend exige sentinel existente); `true` = confirmação explícita na tela de unlock.

### `finishUnlock()`

- **@purpose** Pós-unlock compartilhado entre `login` e `unlock`.
- **@contract** `Api.get("/recovery/manifest")` (com `.catch(() => null)`); se `manifest?.requires_auth` → `state.value = "recovery"`, caso contrário `state.value = "dashboard"`.

Fonte única dos parâmetros PBKDF2 (it/salt): contrato do endpoint em [../../api.md](../../api.md#system--api). Máquina de estados completa: [../state-machines.md](../state-machines.md#autenticação-ui-uistoresauthjs).
