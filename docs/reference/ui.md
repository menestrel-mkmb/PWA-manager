# UI — contratos

Vue 3 (CDN ESM, sem build) + Pinia; carregada por `<script type="module">` em `ui/index.html`. Sem vue-router: navegação por estado (`auth.currentView`) e tabs do store Components em `ui/components/`, stores em `ui/stores/`, utilitários em `ui/lib/`. Todo texto é pt-BR.

## Transporte (`ui/lib/pwa-manager.js` + transports, casca `ui/lib/api.js`, `ui/lib/crypto.js`)

- **Núcleo transportável** (`createPwmClient({transport})` em `ui/lib/pwa-manager.js`): ESM puro, sem `window`/DOM/baseUrl — todo IO passa pelo contrato `{ resolve(path), fetch(url, init) }`. Browser usa `ui/lib/transport-browser.js` (same-origin `/api`, `credentials:"include"`; porta 5173 → `http://127.0.0.1:8765/api`); Node usa `ui/lib/transport-node.js` (cookie jar). Prova de portabilidade: `scripts/first-run-node.mjs` (mesmo núcleo, fluxo bootstrap→initialize→unlock).
- `Api.request(path, options)` — JSON automático (passe `headers: {}` para multipart); erro carrega `.status`/`.detail` (detail objeto → mensagem); 204 → `null`.
- `Api.streamSSE(path, body, handlers)` — SSE por POST-over-fetch (EventSource não faz POST); parser manual de blocos `event:`/`data:`; heartbeats ignorados.
- `onLog(cb)` — barramento de log: `{time, method, path, status, ok}` de toda request.
- `onSessionExpired(cb)` — disparado em qualquer 401 exceto `/auth/login`, antes do throw.
- `CryptoUtil.deriveKey(password, saltBase64, iterations)` — PBKDF2-SHA256 via Web Crypto; params sempre de `/config/crypto-params`. A senha mestre nunca sai do navegador após derivação.
- `ui/lib/strength.js` — `scorePassword` (medidor do onboarding e do wizard).

## Stores

### `useAuthStore` (`ui/stores/auth.js`)

Estados: `bootstrap | setup | login | unlock | recovery | locking | dashboard`; `currentView` computado por componente (Dashboard permanece montado em `locking`; `bootstrap` = splash sem view). Ações: `bootstrap()` (mount do `app.js` → `POST /setup/bootstrap`: onboarding → `setup` com `setupState {mode, state}`; 401 → `login` stateless), `login(password)` (auto-unlock `confirmed=false`), `unlock(masterPassword, {replaceSentinel})` (`confirmed=true`, único caminho que cria sentinela; 409 `{replacable:true}` expõe `unlockDetail` para o botão "confirmar/substituir sentinela" do UnlockView), `postDerivedKey`, `finishUnlock`, `backToLogin`, `enterLockingMode`, `onLockComplete`, `handleSessionExpired` (idempotente, via barramento 401), `ackSessionExpired`.

### `useDashboardStore` (`ui/stores/dashboard.js`) — núcleo da aplicação

- **Estado carregado por `load()`**: 6 GETs em paralelo — `/personas`, `/sites`, `/settings/install-mode`, `/settings/lock-on-logout`, `/actions/pending` (tolerante), `/status`.
- `activity {running, phase, current, total, message}` — indicador único compartilhado (phases `apply | lock | scripts | addons | externo`); reentrada bloqueada por `activity.running` em toda ação mutadora.
- `toasts` (`pushToast(message, type, ttl=6000)`), `log` (máx 50) espelha erros de rede e ações.
- `applySummary` — string de resumo a partir de arrays do relatório.
- **Convergência**: `runApply` (SSE `/actions/apply`), `runLock` (SSE `/actions/lock`, evento `wiped`), `retryPending`, `closePending(item, force)`; polling externo `startExternalPolling` (2,5 s em `/status`) quando `load()` detecta apply em andamento no servidor.
- **Personas**: `togglePersona` (otimista com rollback), `createPersona`, `renamePersona`, `deletePersona` (dialog confirm), `enterEditMode`/`exitEditMode`, `savePersonaSites`, `exportPersonas(includeProfiles)` (`GET /personas/export` + download `pwm-personas[-completo]-<aaaammdd>.json`), `importPersonas(payload)` (merge via `POST /personas/import`, `load()` + `runApply` em sucesso; `dialog.alert` em JSON inválido), `setInstallMode` (guarda de reentrada; POST rápido; depois `runApply`), `syncSites` (`/sites/sync?reconcile=false` + `runApply`), `setLockOnLogout`.
- **Modo/navegação**: `currentMode: runtime | edit | install` (edit prevalece sobre install; `load()` não sobrescreve edit); `mainTab: personas | scripts | addons | seguranca` (seguranca = wizard full-width, sem sidebar); `personaPage: catalogo | estado | lista` (default `catalogo` = catálogo de personas; `lista` = página interna da persona); seleções sobrevivem à troca de abas.
- **Scripts**: `loadScripts`, `selectScript`, `loadScriptStatus`, `runScriptBatch(action, targets, includeTemplate)` ( fase `"scripts"`), CRUD, `exportScripts` (download `pwm-scripts-YYYYMMDD.json`), `importScripts` (sempre `replace:false`).
- **Add-ons**: `loadAddons`, `selectAddon`, `captureAddon`, `applyAddons`, `installAddons`, `pollInstallStatus(addonId, profileIds, timeoutMs=300000)` (loop 2 s, tolerante a erros), `runDialogInstall` (fila guiada 1 por vez; cancela por timeout), `installAddonsSilent` (interpreta `policy` ∈ added/already-foreign/already-managed), `uninstallAddons`, `verifyAddon`, `rollbackAddon`, `cancelPendingInstall`, `removeAddonPolicy`, `refreshInstallStatus`.
- **Regenerativo**: `syncAddonInstallMode` — no `load()` e nas decisões; `silent` sem consentimento em disco → degrada para `dialog` e registra. `setSilentConsent` é write-only (nunca limpa). localStorage: `pwm.addons.installMode`, `pwm.addons.silentConsent`.

### `useDialogStore` (`ui/stores/dialog.js`)

Promises nativas substituindo as 5 chamadas nativas: `alert → Promise<void>`, `confirm → Promise<boolean>`, `prompt → Promise<string|null>`; reentrância cancela a promise anterior (nunca pendura); Esc/backdrop = cancel; prompt Enter = aceitar. Montado na raiz (`app.js`) junto de `SessionExpiredModal`.

## Componentes

| Componente | Papel |
|---|---|
| `SetupView` | onboarding web (first-run): senha única pré-marcada + medidor (`strength.js`) → `initialize`/`admin-password` → derive → unlock confirmed; etapa "Restaurar backup" (multipart + cara-crachá `salt_fp`, aviso de salt divergente); reset de admin (S3/S4); guias bloqueadas S5/S6 sem "continuar" |
| `LoginView` / `UnlockView` | formulários de senha; `UnlockView` carrega crypto-params, mostra fase de derivação e oferece "confirmar/substituir sentinela" quando o 409 vem `{replacable: true}` |
| `RecoveryView` | resolve anomalias (POST `/recovery/resolve`), restore global (`entity_id "__global_reset__"`), `finalize` gate |
| `Dashboard` | shell: navbar + abas de seção + sidebar + conteúdo + log + toaster; mount → `load()` → `loadResultante()` → `runApply` se pendente; banner `firefoxpwaOk` e `reconcilePending` ("Reconciliar agora") |
| `EntitySidebar` | base comum das sidebars: header → entradas fixas → separador → zona dinâmica (A→z) + `ActivityIndicator` |
| `PersonaSidebar` / `ScriptsSidebar` / `AddonsSidebar` | wrappers da `EntitySidebar`: fixas `Catálogo` (+ `Estado atual`/`All` em personas) e lista A→z com badges; personas mantêm só o checkbox de ativar/desativar (CRUD vive no catálogo/página interna) |
| `CatalogView` | catálogo genérico: header (título + contador + slots `tools`/`actions`) → separador → slot default (zona dinâmica A→z) + slot `empty` |
| `PersonasView` | catálogo de personas (home da seção): toggles `LockOnLogout`/`InstallMode` em `tools`, Novo (`dialog.prompt`) + **backup portátil** em `actions` — dropdown "Exportar" (Vue puro, sem `data-bs-toggle`: o bootstrap.bundle JS não está carregado) com "Somente personas"/"Completo (com perfis)" e botão "Importar" com file input escondido (docs/plans/personas-backup.md); card `All` destacado + cards com checkbox de toggle; clique → página interna |
| `ScriptsView` | `CatalogView` (Exportar/Importar/Novo) ↔ detalhe; linha template fixa; badges `applied/divergent/missing/unavailable`; CRUD com coerção de tipo |
| `AddonsView` | `CatalogView` ↔ detalhe; snapshot de linhas congelado por sessão de detalhe; grupos "Instalados"/"Novos"; modos dialog/silent com consentimento; import valida `format === "pwm-addon-storage"` |
| `ResultanteView` | "Estado atual": chips do summary, badges por perfil, abas estado/pendências (auto-switch em pending/install-mode); oculta pill em install mode |
| `AppChecklist` | página interna da persona: runtime = instalados + header com ativar/desativar, renomear, editar, excluir; edição = seções "Na persona"/"Fora da persona" com botões adicionar/remover sobre buffer local (`Salvar e Sair`); `siteIndex` computado por app (exclui balde `all`) |
| `PendingPanel` / `PendingActions` | banner de pendências; `PendingActions` com cooldown 3 s em escopo de módulo (SIGTERM → SIGKILL) |
| `SecureLockBtn` | `enterLockingMode` → `runLock` → 1,5 s → `onLockComplete`; timer anulado em unmount |
| `ChangePasswordWizard` | aba **Segurança**: saga da troca da senha mestra pós-login (plano `change-master-password-cycle`): **1. Backup** (`/vault/password-switch/backup` → personas+scripts) → **2. Verificar** (`/vault/password-switch/verify-backup`, sha256) → **3. Nova senha** (pré-condições `/vault/password-switch/status`, medidor + checklist de requisitos sempre visível X/check, SSE com **fases ao vivo** — eventos `stage`; `backup_id` obrigatório) → **4. Conclusão** (`reauth_required` → re-login; painel mostra o dir do backup e nota de perfis-desbloqueados) |
| `InstallModeToggle` / `LockOnLogoutToggle` | switches com revert em falha (toast); vivem no header do catálogo de personas e na toolbar de modo edição |
| `ActivityIndicator` / `Toaster` / `ActionLog` / `DialogModal` / `SessionExpiredModal` | feedback global |

## Contrato de interação com o backend (tudo via rotas em [api.md](api.md))

- Toda mutação rápida registra `reconcile_pending` e a UI converte em `runApply` (SSE).
- Indicador único de atividade: barra no `Toaster` + spinner nas sidebars + botões navbar — estados derivados de `activity`.
- Erros: 401 → modal de sessão; 403 → tela unlock; demais → log vermelho + toast.
