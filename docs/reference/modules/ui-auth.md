# Módulo `ui/stores/auth.js` — `useAuthStore`

Store Pinia (setup style) da máquina de estados de autenticação. Estados de `state`: `login` | `unlock` | `recovery` | `locking` | `dashboard`.

## Estado exportado (refs)

| Ref | Tipo | Valor inicial | Contrato |
|---|---|---|---|
| `state` | `Ref<string>` | `"login"` | Estado da máquina de autenticação. |
| `errorMessage` | `Ref<string>` | `""` | Mensagem da última falha; limpo antes de cada tentativa e nos retornos para `login`. |
| `sessionExpired` | `Ref<boolean>` | `false` | Modal "Sua sessão expirou"; só vira `true` fora do estado `login` (idempotente em N pedidos paralelos). |

### `currentView`

- **@purpose** Nome do componente de view correspondente ao estado — mantém o Dashboard montado durante `locking` (o SecureLockBtn conduz o fluxo a partir do Dashboard montado).
- **@contract**
  - `"login"` → `"LoginView"`
  - `"unlock"` → `"UnlockView"`
  - `"recovery"` → `"RecoveryView"`
  - default (`locking` incluído) → `"Dashboard"`

## Actions

### `login(password)`

- **@purpose** Autentica com a senha admin e executa o auto-unlock com a MESMA senha (senha única).
- **@contract**
  - **inputs** senha admin em texto.
  - **sideEffects** `Api.post("/auth/login", { password })`; limpa `errorMessage` no início. Em caso de sucesso no auto-unlock, segue `finishUnlock()`. Em falha do auto-unlock (`409` sem sentinel ou `401` divergente): `state.value = "unlock"` e `errorMessage.value = e.message` — cai na tela de unlock dedicada com a mensagem do servidor.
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

### `ackSessionExpired()`

- **@purpose** Confirma o modal de sessão expirada e volta à tela de senha.
- **@contract** `sessionExpired.value = false`; `errorMessage.value = ""`; `state.value = "login"`.

### `handleSessionExpired()` *(interno — registrado via `onSessionExpired`)*

- **@purpose** Trata 401 em qualquer chamada (exceto `/auth/login`), entendido como cookie morto.
- **@contract**
  - **retorna cedo** se `state.value === "login"` (já está no login) ou se `sessionExpired.value` é `true` (idempotente para N pedidos em paralelo).
  - **sideEffects** `errorMessage.value = ""`; `sessionExpired.value = true`.
- **@constraints** O estado vira `login` somente quando o usuário clica em OK (`ackSessionExpired`).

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
