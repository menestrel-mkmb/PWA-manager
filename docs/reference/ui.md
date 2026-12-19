# UI — contratos

Vue 3 + Pinia (ESM vendorizado em `ui/vendor/`, sem build e sem CDN); carregada por `<script type="module">` em `ui/index.html`. Sem vue-router: navegação por estado (`auth.currentView`) e tabs do store Components em `ui/components/`, stores em `ui/stores/`, utilitários em `ui/lib/`. Os textos visíveis são traduzidos em runtime (`pt-BR`/`en-US`).

## i18n (`ui/lib/i18n.js`, `ui/locales/*.json`, `ui/components/LocaleSwitch.js`)

- Catálogos declarativos `ui/locales/pt-br.json` e `ui/locales/en-us.json`, com chaves flat e namespaced; carregados por `fetch()` antes do mount (`initI18n()` em `ui/app.js`).
- `t(chave, params)` interpola `{param}`; fallback para `en-US` e, sem chave, devolve a própria chave. `setLocale()` valida, persiste em `localStorage["pwm.locale"]` e sincroniza `<html lang>`.
- Seletor `LocaleSwitch` (bandeira SVG + `PT`/`EN`) aparece nas telas de auth/onboarding e no header desktop ou no bottom sheet **Ações** (`AppActions`) do shell compacto; o `ThemeSwitch` fica ao lado.
- `ui/lib/api.js` envia `Accept-Language` com o locale ativo em requests e SSE; o backend devolve `detail.message`/`hint` já localizados.
- O bloco `terms` guarda substantivos canônicos (`terms.persona`, `terms.script`, `terms.addon`, `terms.pwaManager`); labels de UI flexionados usam chaves próprias.
- Mensagens do backend/CLI ainda chegam em pt-BR; a tradução dessas mensagens está fora deste contrato (ver `docs/plans/i18n-front.md` §7/§8).

## Transporte (`ui/lib/pwa-manager.js` + transports, casca `ui/lib/api.js`, `ui/lib/crypto.js`)

- **Núcleo transportável** (`createPwmClient({transport})` em `ui/lib/pwa-manager.js`): ESM puro, sem `window`/DOM/baseUrl — todo IO passa pelo contrato `{ resolve(path), fetch(url, init) }`. Browser usa `ui/lib/transport-browser.js` (same-origin `/api`, `credentials:"include"`; porta 5173 → `http://127.0.0.1:8765/api`); Node usa `ui/lib/transport-node.js` (cookie jar). Prova de portabilidade: `scripts/first-run-node.mjs` (mesmo núcleo, fluxo bootstrap→initialize→unlock).
- `Api.request(path, options)` — JSON automático (passe `headers: {}` para multipart); erro carrega `.status`/`.detail` (detail objeto → mensagem); 204 → `null`.
- `Api.streamSSE(path, body, handlers)` — SSE por POST-over-fetch (EventSource não faz POST); parser manual de blocos `event:`/`data:`; heartbeats ignorados.
- `onLog(cb)` — barramento de log: `{time, method, path, status, ok}` de toda request.
- `onSessionExpired(cb)` — 401 de sessão morta, **exceto** `/auth/login`, `/auth/unlock` e as provas de senha (`/vault/password-switch/verify-master`, `verify-admin`, `/vault/admin-password` e o SSE `/vault/password-switch` exato). `/status`, `/backup` e `/verify-backup` continuam expirando: o 401 de prova é ramo do wizard (senha errada), não sessão expirada.
- `CryptoUtil.deriveKey(password, saltBase64, iterations)` — PBKDF2-SHA256 via Web Crypto; params sempre de `/config/crypto-params`. A senha mestre nunca sai do navegador após derivação.
- `ui/lib/strength.js` — `scorePassword` + `passwordRequirements`, usados pelo formulário compartilhado (`PasswordPairFields`).

## Stores

### `useAuthStore` (`ui/stores/auth.js`)

Estados: `bootstrap | setup | login | unlock | recovery | locking | dashboard`; `currentView` computado por componente (Dashboard permanece montado em `locking`; `bootstrap` = splash sem view). `errorTone: "danger" | "warning"` define o tom do alerta (`UnlockView`/`LoginView` usam `alert-warning` quando a admin está correta e a mestra é diferente; senha errada/outros erros seguem `alert-danger`), resetado para `"danger"` em bootstrap/login/unlock/backToLogin/ackSessionExpired/onLockComplete/hardExpire. Ações: `bootstrap()` (mount do `app.js` → `POST /setup/bootstrap`: onboarding → `setup` com `setupState {mode, state}`; 401 → `login` stateless), `login(password)` (auto-unlock `confirmed=false`; **F1 do ciclo v3**: 401 no auto-unlock após login OK = a mestra é DIFERENTE da admin → mensagem honesta "Senha de administrador correta — a senha mestre é diferente; informe-a" com `errorTone="warning"`), `unlock(masterPassword, {replaceSentinel})` (`confirmed=true`, único caminho que cria sentinela; 409 `{replacable:true}` expõe `unlockDetail` para o botão "confirmar/substituir sentinela" do UnlockView), `postDerivedKey`, `finishUnlock`, `backToLogin`, `enterLockingMode`, `onLockComplete`, `handleSessionExpired` (idempotente, via barramento 401), `ackSessionExpired`.

**Trim de senha (F2 do ciclo v3)**: TODO campo de senha do browser passa por `ui/lib/crypto.js::trimPasswordEdges` antes de sair — remove `\r\n` das PONTAS, **nunca espaços** (senha legítima pode contê-los). Paridade browser×CLI: a entrada por linha do CLI nunca carrega `\r\n` no fim, o campo web pode. Aplicado em LoginView, UnlockView, SetupView (3 pares) e ChangePasswordWizard. **F3**: falhas de senha exibem a contagem de caracteres da tentativa + hint "(se colou, confira o conteúdo do campo)".

### `useDashboardStore` (`ui/stores/dashboard.js`) — núcleo da aplicação

- **Estado carregado por `load()`**: 6 GETs em paralelo — `/personas`, `/sites`, `/settings/install-mode`, `/settings/lock-on-logout`, `/actions/pending` (tolerante), `/status`.
- `activity {running, phase, current, total, message}` — indicador único compartilhado (phases `apply | lock | scripts | addons | externo`); reentrada bloqueada por `activity.running` em toda ação mutadora.
- `toasts` (`pushToast(message, type, ttl=6000)`), `log` (máx 50) espelha erros de rede e ações; `clearLog()` limpa apenas o array local (sem chamada de API).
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
| `PasswordPairFields` | par senha+confirmação com medidor (`scorePassword`) e checklist (`passwordRequirements`) — fonte única do formulário de criação do `SetupView` e do `ChangePasswordWizard` (1 ou 2 pares) |
| `SetupView` | onboarding web (first-run): `PasswordPairFields` (senha única pré-marcada ou 2 pares admin+mestra) → `initialize`/`admin-password` → derive → unlock confirmed; etapa "Restaurar backup" (multipart + cara-crachá `salt_fp`, aviso de salt divergente); reset de admin (S3/S4); guias bloqueadas S5/S6 sem "continuar". Com `.aes` (`archives.manager + archives.real > 0`): aviso "Perfis criptografados detectados — a migração de chaves anteriores deve ser feita.", criação da mestra bloqueada, `admin_reset` permitido com aviso (§4.4 do cycle-v3) |
| `LoginView` / `UnlockView` | formulários de senha; `UnlockView` carrega crypto-params, mostra fase de derivação e oferece "confirmar/substituir sentinela" quando o 409 vem `{replacable: true}` |
| `RecoveryView` | resolve anomalias (POST `/recovery/resolve`), restore global (`entity_id "__global_reset__"`), `finalize` gate |
| `Dashboard` | shell de 2 modos (`matchMedia('(max-width: 1023.98px)')`): desktop ≥1024 com navbar + abas + sidebar contextual + conteúdo; compacto <1024 com app bar (contextual no detalhe), bottom taskbar (ou rail 72px em landscape curto) e sheet **Ações**; sem log global — log recolhível só na aba Segurança; toaster; mount → `load()` → `loadResultante()` → `runApply` se pendente; banner `firefoxpwaOk` e `reconcilePending` ("Reconciliar agora") |
| `AppActions` | ações globais compartilhadas header desktop / bottom sheet compacto: `syncSites`, `LocaleSwitch`, `SecureLockBtn` (com confirmação no sheet) e `Cancelar Edição` em modo edit; sheet com `role="dialog"`, `aria-modal`, foco preso/devolvido, Escape/backdrop |
| `detailContext` (`ui/lib/detailContext.js`) | `useDetailContext` publica título/descrição/voltar/edição/ações da view de detalhe no ref fornecido pelo `Dashboard`, alimentando a app bar contextual compacta (`role="menu"` com itens 48px) |
| `EntitySidebar` | base comum das sidebars: header → entradas fixas → separador → zona dinâmica (A→z) + `ActivityIndicator` |
| `PersonaSidebar` / `ScriptsSidebar` / `AddonsSidebar` | wrappers da `EntitySidebar`: fixas `Catálogo` (+ `Estado atual`/`All` em personas) e lista A→z com badges; personas mantêm só o checkbox de ativar/desativar (CRUD vive no catálogo/página interna) |
| `CatalogView` | catálogo genérico: header (título + contador + slots `tools`/`actions`) → separador → slot default (zona dinâmica A→z) + slot `empty` |
| `PersonasView` | catálogo de personas (home da seção): toggles `LockOnLogout`/`InstallMode` em `tools`, Novo (`dialog.prompt`) + **backup portátil** em `actions` — dropdown "Exportar" (Vue puro, sem `data-bs-toggle`: o bootstrap.bundle JS não está carregado) com "Somente personas"/"Completo (com perfis)" e botão "Importar" com file input escondido (docs/plans/personas-backup.md); card `All` destacado + cards com checkbox de toggle; clique → página interna; no compacto a subnavegação `Catálogo | Estado atual` fica inline acima do conteúdo (Estado atual omitido em instalação) |
| `ScriptsView` | `CatalogView` (Exportar/Importar/Novo) ↔ detalhe (app bar contextual + H1 no corpo no compacto); linha template fixa (card rebaixado no compacto); badges `applied/divergent/missing/unavailable`; CRUD com coerção de tipo em modal sheet no compacto (textarea de descrição, contador, cards de pref com labels, switch booleano, trash 44px, footer 50/50 com safe-area) |
| `AddonsView` | `CatalogView` ↔ detalhe; modo global Diálogo/Silenciosa no slot `tools` do catálogo; snapshot de linhas congelado por sessão de detalhe; grupos "Instalados"/"Novos"; modos dialog/silent com consentimento; detalhe com ações Baixar/Carregar JSON também no overflow compacto; import valida `format === "pwm-addon-storage"` |
| `ResultanteView` | "Estado atual": chips do summary, badges por perfil, abas estado/pendências (auto-switch em pending/install-mode); oculta pill em install mode |
| `AppChecklist` | página interna da persona: runtime = instalados + header com ativar/desativar, renomear, editar, excluir (no compacto: app bar contextual com overflow + H1 no corpo e switch no heading); edição = seções "Na persona"/"Fora da persona" com botões adicionar/remover sobre buffer local (`Salvar e Sair`, com Cancelar/Salvar na app bar compacta); `siteIndex` computado por app (exclui balde `all`) |
| `PendingPanel` / `PendingActions` | banner de pendências; `PendingActions` com cooldown 3 s em escopo de módulo (SIGTERM → SIGKILL) |
| `SecureLockBtn` | `enterLockingMode` → `runLock` → 1,5 s → `onLockComplete`; timer anulado em unmount |
| `ChangePasswordWizard` | aba **Segurança** (acompanhada pelo painel recolhível `Log de atividade (debug)` com `Copiar`/`Limpar`, expansão empurrando o conteúdo e `max-height: min(220px, 35dvh)`): troca de senha no ciclo v3 (`change-master-password-cycle-v3` §4). **Senhas atuais**: ordem do login — admin primeiro (`verify-admin`); em 200, tenta a mesma senha como mestra (`verify-master`), replicado se ambas passarem ou divergente (aviso laranja) pedindo a mestra atual; 409 admin cai em `noAdmin` (só mestra). **Continuar** e **Só admin** só aparecem com `masterOk && (adminOk || noAdmin)`. Depois: **Continuar** (par novo) ou **Trocar só a senha de administrador** (atalho instantâneo, sem saga). **Backup** (só quando a mestra entra) → **Verificar** → **Nova(s) senha(s)** no MESMO `PasswordPairFields` do setup: checkbox "mesma senha" reflete o estado atual (replicadas → marcado; divergentes → desmarcado); no par independente o formulário é em duas páginas (senha nova do admin → Continuar → senha nova da mestra → Voltar/Revisar), enquanto unificado/admin-only/só-mestra usam uma página; aviso ao unificar/separar e bloqueio de mestra igual à atual. Submissão = admin **primeiro** (`/vault/admin-password`), depois SSE `/vault/password-switch` com `old_aes_key_b64` + `backup_id`; sucesso da mestra = `reauth_required`. Retomada em `stage=reconfirm`: só a senha ATUAL (a nova já aplicada). Falha parcial avisa que o admin já mudou e recomeça com a senha admin NOVA. **Remediação do guard (§11)**: no bloqueio `encrypted_profiles` o painel ganha **2 botões sem CLI/console** — **Descriptografar tudo** (`POST /personas/enable-all` + `store.runApply()`; habilitado só com `can_decrypt_all = sites_sealed > 0`) e **Restaurar AES legados** (`POST /actions/restore {all:true}`; habilitado só com `can_restore_legacy` = sites limpos + selos restantes) — sequência A → B sem re-selo, flags do bloco `remediation` do status |
| `InstallModeToggle` / `LockOnLogoutToggle` | switches com revert em falha (toast); vivem no header do catálogo de personas e na toolbar de modo edição |
| `ActivityIndicator` / `Toaster` / `ActionLog` / `DialogModal` / `SessionExpiredModal` | feedback global; `ActionLog` aceita `embedded` (omite o header interno `ATIVIDADE`) e vive no rodapé da aba Segurança |

### Tema e marca (`ui/theme.css`, `ui/lib/theme.js`, `ui/components/ThemeSwitch.js`)

- Bootstrap 5.3.3 vendorizado permanece como base; `ui/theme.css` carrega depois do Bootstrap e antes do CSS de layout inline em `ui/index.html`, com tokens semânticos Nord para tema escuro (`:root, [data-bs-theme="dark"]`) e claro (`[data-bs-theme="light"]`) e overrides de variáveis `--bs-*`, botões, formulários, alerts, badges/utilitários, cards, tabs, dropdown, progress e toast.
- Tokens oficiais Nord + derivados AA documentados em `ui/theme.css` (texto/preenchimento de perigo, borda de controle, acentos e textos de status no claro); `nord3` não é texto, `nord10` não recebe texto claro e Aurora só comunica estado. Contraste coberto por `tests/test_ui_theme_static.py`.
- Preferência `system | dark | light` em `localStorage["pwm.theme"]` (padrão `system`); script inline no `<head>` aplica `data-bs-theme` antes da primeira pintura, e `initTheme()` mantém o estado reativo e escuta `prefers-color-scheme` quando o modo é `system`. Escolha manual ignora o SO.
- `ThemeSwitch` (grupo de 3 botões de 44px, `aria-pressed`) fica no header desktop e na linha de Ações do sheet compacto via `AppActions`, além do canto superior das telas de auth junto ao `LocaleSwitch`. Rótulos em `common.theme`, `theme.system`, `theme.dark`, `theme.light`.
- Marca: `ui/assets/mark.svg`, `favicon.svg` e `favicon-32.png` (os mesmos da landing) no Dashboard desktop/compacto, nas telas de auth e como favicon; ícones semânticos existentes permanecem.
- Foco visível `:focus-visible` 3px/offset 2px; seleção e estados ativos usam `--accent-wash` com texto/realce de contraste validado; `prefers-reduced-motion` preservado.

### Responsive UI (`ui/index.html`)

- Meta viewport com `viewport-fit=cover`; alvos ≥44px, foco `:focus-visible` 3px/offset 2, `prefers-reduced-motion` e helpers de safe-area; cores e estados visuais em `ui/theme.css`.
- Container: `app.js` usa `<main class="flow-container" :class="Dashboard ? 'pwm-shell-container' : 'container'">` — o Dashboard nunca herda `.container` do Bootstrap; `main.pwm-shell-container` reproduz o container desktop (max-width 960/1140/1320 em ≥1024/1200/1400, centralizado, padding do gutter) e em `@media (max-width: 1023.98px)` zera `max-width/margin/padding` (sem `:has()`), mantendo login/setup/unlock/recovery no container normal.
- `Dashboard` inicializa `isCompact` sincronamente de `window.matchMedia("(max-width: 1023.98px)").matches` (sem flash de header desktop) e mantém listener/cleanup; CSS defensivo `.pwm-shell`/`.compact-appbar`/`.compact-nav` `width/max-width:100%; min-width:0` e `.compact-brand > span` truncado.
- Shell compacto em `@media (max-width: 1023.98px)`; variante landscape curto `(max-width: 1023.98px) and (max-height: 480px) and (orientation: landscape)` com header 48px, rail 72px e Personas em 3 colunas.
- Detalhes usam o header compartilhado `.detail-header` / `.detail-header-row` (esquerda `flex: 1 1 auto; min-width: 0` + título/descrição truncados; `.detail-header-actions` `flex-shrink: 0` à direita); no compacto o header some e a app bar contextual (Voltar + título + overflow/edição) + H1 no corpo assumem. `AppChecklist` mantém desktop sem botão Voltar; `AddonsView` expõe Baixar/Carregar JSON no overflow compacto.
- Catálogos: ícones seguem Exportar = `bi-upload`, Importar = `bi-download`; `.catalog-tools`/`.catalog-actions` quebram linha sem overflow em 320–700px. Editar = `bi-pencil-square`; Renomear = `pwm-icon-rename` (glifo local `a` + `bi-cursor-text` `\f2e2` via pseudo-elementos, funciona também no menu overflow compacto).
- Modal de Script vira bottom sheet full-width (`script-modal`), preferências em cards (`pref-card`/`pref-grid`/`pref-switch`), footer sticky 50/50 com `var(--pwm-safe-bottom)`; `visualViewport` alimenta `--pwm-vvh`.
- Log dentro da aba Segurança (`.security-log-panel`), recolhido por padrão, sem `.log-panel` fixo no Dashboard.

## Contrato de interação com o backend (tudo via rotas em [api.md](api.md))

- Toda mutação rápida registra `reconcile_pending` e a UI converte em `runApply` (SSE).
- Indicador único de atividade: barra no `Toaster` + spinner nas sidebars + botões navbar — estados derivados de `activity`.
- Erros: 401 → modal de sessão; 403 → tela unlock; demais → log vermelho + toast.
