# UI — contratos

Vue 3 (CDN ESM, sem build) + Pinia; carregada por `<script type="module">` em `ui/index.html`. Sem vue-router: navegação por estado (`auth.currentView`) e tabs do store Components em `ui/components/`, stores em `ui/stores/`, utilitários em `ui/lib/`. Todo texto é pt-BR.

## Transporte (`ui/lib/api.js`, `ui/lib/crypto.js`)

- `Api.request(path, options)` — fetch com `credentials:"include"`; JSON automático; erro carrega `.status`/`.detail`; 204 → `null`.
- `Api.streamSSE(path, body, handlers)` — SSE por POST-over-fetch (EventSource não faz POST); parser manual de blocos `event:`/`data:`; heartbeats ignorados.
- `onLog(cb)` — barramento de log: `{time, method, path, status, ok}` de toda request.
- `onSessionExpired(cb)` — disparado em qualquer 401 exceto `/auth/login`, antes do throw.
- `CryptoUtil.deriveKey(password, saltBase64, iterations)` — PBKDF2-SHA256 via Web Crypto (navegador); params sempre de `/config/crypto-params`. A senha mestre nunca sai do navegador após derivação.
- Base da API: `http://127.0.0.1:8765/api` quando porta 5173 (dev Vite); senão same-origin `/api`.

## Stores

### `useAuthStore` (`ui/stores/auth.js`)

Estados: `login | unlock | recovery | locking | dashboard`; `currentView` computado por componente (Dashboard permanece montado em `locking`). Ações: `login(password)` (auto-unlock `confirmed=false`), `unlock(masterPassword)` (`confirmed=true`, único caminho que cria sentinela), `backToLogin`, `enterLockingMode`, `onLockComplete`, `handleSessionExpired` (idempotente, via barramento 401), `ackSessionExpired`.

### `useDashboardStore` (`ui/stores/dashboard.js`) — núcleo da aplicação

- **Estado carregado por `load()`**: 6 GETs em paralelo — `/personas`, `/sites`, `/settings/install-mode`, `/settings/lock-on-logout`, `/actions/pending` (tolerante), `/status`.
- `activity {running, phase, current, total, message}` — indicador único compartilhado (phases `apply | lock | scripts | addons | externo`); reentrada bloqueada por `activity.running` em toda ação mutadora.
- `toasts` (`pushToast(message, type, ttl=6000)`), `log` (máx 50) espelha erros de rede e ações.
- `applySummary` — string de resumo a partir de arrays do relatório.
- **Convergência**: `runApply` (SSE `/actions/apply`), `runLock` (SSE `/actions/lock`, evento `wiped`), `retryPending`, `closePending(item, force)`; polling externo `startExternalPolling` (2,5 s em `/status`) quando `load()` detecta apply em andamento no servidor.
- **Personas**: `togglePersona` (otimista com rollback), `createPersona`, `renamePersona`, `deletePersona` (dialog confirm), `enterEditMode`/`exitEditMode`, `savePersonaSites`, `setInstallMode` (guarda de reentrada; POST rápido; depois `runApply`), `syncSites` (`/sites/sync?reconcile=false` + `runApply`), `setLockOnLogout`.
- **Modo/navegação**: `currentMode: runtime | edit | install` (edit prevalece sobre install; `load()` não sobrescreve edit); `mainTab: personas | scripts | addons`; `personaPage: estado | lista`; seleções sobrevivem à troca de abas.
- **Scripts**: `loadScripts`, `selectScript`, `loadScriptStatus`, `runScriptBatch(action, targets, includeTemplate)` ( fase `"scripts"`), CRUD, `exportScripts` (download `pwm-scripts-YYYYMMDD.json`), `importScripts` (sempre `replace:false`).
- **Add-ons**: `loadAddons`, `selectAddon`, `captureAddon`, `applyAddons`, `installAddons`, `pollInstallStatus(addonId, profileIds, timeoutMs=300000)` (loop 2 s, tolerante a erros), `runDialogInstall` (fila guiada 1 por vez; cancela por timeout), `installAddonsSilent` (interpreta `policy` ∈ added/already-foreign/already-managed), `uninstallAddons`, `verifyAddon`, `rollbackAddon`, `cancelPendingInstall`, `removeAddonPolicy`, `refreshInstallStatus`.
- **Regenerativo**: `syncAddonInstallMode` — no `load()` e nas decisões; `silent` sem consentimento em disco → degrada para `dialog` e registra. `setSilentConsent` é write-only (nunca limpa). localStorage: `pwm.addons.installMode`, `pwm.addons.silentConsent`.

### `useDialogStore` (`ui/stores/dialog.js`)

Promises nativas substituindo as 5 chamadas nativas: `alert → Promise<void>`, `confirm → Promise<boolean>`, `prompt → Promise<string|null>`; reentrância cancela a promise anterior (nunca pendura); Esc/backdrop = cancel; prompt Enter = aceitar. Montado na raiz (`app.js`) junto de `SessionExpiredModal`.

## Componentes

| Componente | Papel |
|---|---|
| `LoginView` / `UnlockView` | formulários de senha; `UnlockView` carrega crypto-params e mostra fase de derivação |
| `RecoveryView` | resolve anomalias (POST `/recovery/resolve`), restore global (`entity_id "__global_reset__"`), `finalize` gate |
| `Dashboard` | shell: navbar + abas de seção + sidebar + conteúdo + log + toaster; mount → `load()` → `loadResultante()` → `runApply` se pendente; banner `firefoxpwaOk` e `reconcilePending` ("Reconciliar agora") |
| `PersonaSidebar` / `ScriptsSidebar` / `AddonsSidebar` | seções da sidebar; badges de pendências/prefs/perfis instalados; `ActivityIndicator` embutido |
| `ScriptsView` | grid ↔ detalhe; linha template fixa; badges `applied/divergent/missing/unavailable`; CRUD com coerção de tipo; export/import |
| `AddonsView` | grid ↔ detalhe; snapshot de linhas congelado por sessão de detalhe; grupos "Instalados"/"Novos"; modos dialog/silent com consentimento; import valida `format === "pwm-addon-storage"` |
| `ResultanteView` | "Estado atual": chips do summary, badges por perfil, abas estado/pendências (auto-switch em pending/install-mode); oculta pill em install mode |
| `AppChecklist` | lista runtime ↔ checkboxes em edit; `siteIndex` computado por app (exclui balde `all`) |
| `PendingPanel` / `PendingActions` | banner de pendências; `PendingActions` com cooldown 3 s em escopo de módulo (SIGTERM → SIGKILL) |
| `SecureLockBtn` | `enterLockingMode` → `runLock` → 1,5 s → `onLockComplete`; timer anulado em unmount |
| `InstallModeToggle` / `LockOnLogoutToggle` | switches com revert em falha (toast) |
| `ActivityIndicator` / `Toaster` / `ActionLog` / `DialogModal` / `SessionExpiredModal` | feedback global |

## Contrato de interação com o backend (tudo via rotas em [api.md](api.md))

- Toda mutação rápida registra `reconcile_pending` e a UI converte em `runApply` (SSE).
- Indicador único de atividade: barra no `Toaster` + spinner nas sidebars + botões navbar — estados derivados de `activity`.
- Erros: 401 → modal de sessão; 403 → tela unlock; demais → log vermelho + toast.
