# Máquinas de estado

Contratos transicionais. Fontes: `pwm/effective.py`, `pwm/session.py`, `pwm/sync.py`, `pwm/addons.py`, `pwm/userjs.py`, `ui/stores/*`.

## Autenticação (UI — `ui/stores/auth.js`)

Estados: `bootstrap | setup | login | unlock | recovery | locking | dashboard | expired` (`auth.state`).

```
mount ──bootstrap (POST /setup/bootstrap)──┬─ 200 onboarding/admin_reset → setup (SetupView)
   │                                       ├─ 409 blocked → login (guias S5/S6 via estado salvo)
   │                                       └─ 401 config válida → login (stateless, D-c)
setup ──(initialize + derive + unlock confirmed)── finishUnlock ─→ dashboard
   └─(restore-backup multipart)── estado recarregado ─→ setup (pode virar admin_reset/S4)
login ──(auto-unlock, confirmed=false)──┬─→ (sentinel ok)  finishUnlock ─→ recovery? n→ dashboard
   │                                    └─→ unlock (tela) — **F1 (ciclo v3)**: login OK + 401 aqui = a mestra é
   │                                        DIFERENTE da admin → mensagem honesta, não "senha incorreta" genérica
unlock ──(confirmed=true; ou replace_sentinel em 409 replacable)── finishUnlock ─→ recovery | dashboard
recovery ──(finalize; requires_auth=false)── dashboard
dashboard ──(Encerrar sessão)── locking ──(wiped + 1,5 s)── login
dashboard ──(Configuração → Trocar senhas: troca de senha SSE)── reauth_required ─→ login
dashboard | recovery ──(timer da sessão, volta à aba ou 401/403)── expired ──(OK)── login
expired: Dashboard DESMONTADO + `useDashboardStore().reset()` — nada no DOM
locking: Dashboard permanece montado (navegação pelo SecureLockBtn); expiração é ignorada
```

- Expiração proativa (plano `expire-session`): a UI agenda `expires_in` de `GET /auth/session` e chama `hardExpire()` no instante do vencimento, sem depender de requisição.
- 401/403 em qualquer chamada exceto `POST /auth/login`, `POST /auth/unlock` e as provas de senha do wizard (`/vault/password-switch/verify-master`, `verify-admin`, `/vault/admin-password` e o SSE `/vault/password-switch` exato) → `hardExpire()` → modal "Sua sessão expirou" (idempotente) → OK → `login`. `/status`, `/backup` e `/verify-backup` continuam expirando.
- `403 "Chave mestre não disponível"` na UI = sessão sem chave (restart/TTL) → `expired` (fail-closed); `409 FIRST_RUN_CONFIRM_MESSAGE` → tela de confirmação; `409/401` de sentinela → tela unlock com mensagem (`{replacable: true}` → botão "confirmar/substituir sentinela").
- Wizard de troca (ciclo v3, plano `change-master-password-cycle-v3` §4): duas senhas — mestra via `/vault/password-switch/verify-master` (sentinel), admin via `/vault/password-switch/verify-admin` (bcrypt) e `/vault/admin-password` (re-hash 0600, sem saga — D-c); o cliente decide quantas provas pedir (1 no estado replicado, 2 no divergente) e no divergente as **DUAS** são obrigatórias em qualquer caminho, inclusive "só admin"; o formulário novo é o mesmo do setup (`PasswordPairFields`: checkbox "mesma senha" + 1 ou 2 pares) e "só admin" é atalho separado; saga da mestra em passos (backup → verify → nova senha → re-login) com pré-condições 409 estruturadas (fonte única com o CLI: `pwm.vault.switch_precondition`, incl. `encrypted_profiles` — **sempre** bloqueia com perfis `.aes`); `old_aes_key_b64` obrigatório no POST (prova da mestra ANTIGA no sentinel) + `backup_id` obrigatório (o servidor re-verifica o backup); sucesso invalida a sessão (a RAM guarda a chave antiga) → re-login. Flag do saga é só no cliente: recarregar a página recomeça com backup novo.

## Sessão HTTP (`adapter/routes/auth.py` + `session_store.py`)

```
sem cookie ──POST /auth/login── cookie JWT (TTL = session_ttl_seconds)
JWT ok, sem chave ──POST /auth/unlock── chave 32 B na RAM (204)
   └─ warm-up pós-unlock (Fase 2 + v3): PRIMEIRO `meta.unseal_all(chave)`
     (selo dos metadados aberto — config vivo pronto p/ import/sync);
     db_key = HKDF(chave, "pwm-db") na RAM
     → migração SQLCipher (idempotente, F2.1) → schema/imports/sync/flags/watcher
JWT expirado ──401 (qualquer rota) OU timer da UI (GET /auth/session)──
    hardExpire: Dashboard desmontado + stores limpas + modal "Sessão expirada"
POST /actions/lock ──(opcional lock_all)── meta.seal_all (INCONDICIONAL, v3 D5)
   ── wipe da chave + cookie Max-Age=0
   └─ db_key também sai da RAM (post_lock_cleanup) — DB fica em repouso CIPHER
lifespan shutdown ──lock_all(deadline 25 s, se lock_on_logout)── meta.seal_all
   (incondicional, no-op sem chave) ── store.wipe() total + post_lock_cleanup
TTL session_ttl_seconds — expiração preguiçosa (get_key/any_key/cleanup_expired)
```

**FS-mode (Fase 2/v2, R7 do mestre)**: boot com DB em repouso cifrado e sem chave — qualquer rota DB-dependent → `DatabaseLockedError` → **403 "Unlock necessário"** (handler global); tudo que exige DB roda no warm-up pós-unlock. Com DB plaintext (transição pré-F2.1 ou instalação nova), os passos rodam no lifespan como antes.

Códigos: `401` "Não autenticado"/"Sessão expirada"/"Token inválido"; `403` "Chave mestre não disponível. Faça unlock." / `403` "Unlock necessário: faça login e desbloqueie." (FS-mode); `401` "Senha mestra incorreta."; `409 ARCHIVE_KEY_MISMATCH` / `409` first-run.

**Sentinela órfã (v1 D3 + Fase 2)**: sentinela divergente com `archived_profiles()==0` e **DB ausente/plaintext** → `409 {message: SENTINEL_MISMATCH, replacable: true}`; requisição seguinte com `replace_sentinel: true` → `invalidate_sentinel` + `create_sentinel` + 204. Com `.aes>0` OU DB cifrado em repouso (a chave precisa ABRIR o DB): 401 — há algo a proteger.

**Troca de senha mestra (`pwm vault change-master-password`, v1 D5 + saga do plano `change-master-password-cycle`)**: pré-saga (sem estado gravado — backup forçado de personas+scripts → verificação sha256 → código de autorização A+B digitado → senha nova com teste de força) e estados em `runtime_state["vault"]` (`mode: "password_switch"`, `stage: decrypt|rekey|reconfirm`) — `decrypt` (todos `.aes` decifrados — **perfis E selo de metadados, com `meta_key_old`**; dir+`.aes` coexistindo = `failed`, resolução manual antes; metadado não deselável = `failed`, aborta) → **`rekey` (SQLCipher re-chaveado — antes do reconfirm de propósito, P4)** → `reconfirm` (exige 0 `.aes` de perfis; sentinela nasce sob a nova chave). **Ciclo v2 (decisão do dono, 2026-10-18): NÃO existe fase reencrypt** — perfis seguem desbloqueados (fresh-start pós-first-run); o lock normal re-sela com a chave nova. Reexecutar o comando retoma pela fase gravada — EXCETO com `.aes` presentes (guard `encrypted_profiles`, D1: vale sempre; recuperação pelo backup pré-troca, ver operations.md); sucesso limpa o objeto `vault`. O CLI passa por `_ensure_db_key(seal=False)` (v3/F6.5: o comando toca o DB) — sem re-selo do gate no atexit (o ciclo v2 não re-sela nada: quem sela depois é o lock normal).

## Máquina de convergência (`pwm/effective.py`)

Estado desejado (`compute_effective_state`) ←→ real (`plan_actions` via filesystem) ⇒ `ActionPlan {encrypt_profiles, decrypt_profiles, hide_sites, show_sites}`.

```
muação de DB ──set_reconcile_pending(True)── apply_gen += 1 ; reconcile_pending=True
POST /sites/sync ──── apply_gen += 1 (mesmo com reconcile=false)
converge_state ──laço── cada rodada: gen_start = apply_generation()
    apply_state (uma passada, sob profile_ops)  ├ encrypt inativos → locked → _remove_pending
                                                ├ pending/conflict → _add_pending
                                                ├ decrypt ativos → unlocked
                                                ├ visibilidade .desktop (esconde mesmo em uso)
                                                └ catalog.apply_catalog(inactive_sites)
    abort cooperativo entre perfis quando apply_generation() ≠ gen_start
    estável (gen não mudou na rodada inteira) ──→ sai
```

Marcadores no fim (`_finish_apply_marker`):
| Situação | `apply_progress.running` | `reconcile_pending` |
|---|---|---|
| Sucesso com gen estável | `false` | `false` |
| Sucesso com gen alterado ("replanejando…") | `true` | `true` |
| Exceção | `false` | `true` |

Todos os casos gravam `last_apply = {ts, ok, locked, unlocked, pending, failed, rounds}`. Boot força `apply_progress = {running: false}` (`adapter/main.py`).

## Ação de perfil — `ProfileActionResult.status ∈ {locked, unlocked, pending, noop, conflict}`

`pwm/session.py` — cada perfil, sob `profile_ops()`:

`lock_profile`: `noop` (sem dir) → `pending` (`in_use`, force=false) → `conflict` (`.aes` já existe `archive_exists`; ou `cleanup_failed`) → `locked` (snapshot triplo antes de `rmtree`).
`unlock_profile` (real) e `restore_profile` (manager): `noop` (sem `.aes`; destino existe) → `unlocked` (extração verificada primeiro; o `.aes` é CONSUMIDO só depois da conferência — F11-D2, plano `change-master-password-cycle-v2` §10.3; qualquer falha preserva o `.aes`, I3).

`lock_all`: inclui `skipped` com motivos `in_use` | `archive_exists` | `deadline` (deadline 25 s no shutdown; `pwm lock --force` contorna `in_use`).

## Recuperação — anomalia × ação (`AnomalyType` × `resolve`)

Anomalias auto-resolvíveis rodam no warm-up pós-unlock (antes do manifesto):
`config_drift` (regenerar do DB, com cápsula da config viva), `desktop_visibility_drift`
e `catalog_drift` (reapply reversível, sem cápsula), `real_pending_decrypt`
(quarentena dos dados sensíveis planos, mantendo `.lock.aes`),
`pending_decrypt` (`.aes` vence; pasta vai para cápsula) e `orphan_archive`
(`.aes` vai para cápsula). Falhas ficam registradas no card manual
(`auto_failure`).

Anomalias manuais bloqueiam o dashboard até resolver:

| Anomalia | Ações | Efeito / resultado |
|---|---|---|
| `unmanaged_decrypted` | `archive` / `import` | arquivado em `.aes` / importado como persona desabilitada |
| `missing_profile` | `forget` / `relink` / `restore_archive` | remove persona+junções (cápsula de metadados) / aponta para dir existente / restaura `backups/*.aes` |
| `config_drift` | `regenerate` / `restore_snapshot` | `publish_config` / copia snapshot sobre config viva (cápsula da config viva) |
| `pending_decrypt` | `quarantine` / `complete` / `discard` | mantém `.aes` e quarentena a pasta |
| `desktop_visibility_drift` | `reapply` | reaplica estado de `desktop_files` |
| `real_pending_decrypt` | `quarantine` / `complete` / `discard` | quarentena dados sensíveis planos, mantém `.lock.aes`; `PermissionError` se em uso |
| `real_missing_profile` | `forget` | remove sites/personas refs do DB (cápsula de metadados), do `config.json` do firefoxpwa e do `.pwm.bak` (snapshot em `backups/catalog-forget/`) + `publish_config` |
| `catalog_drift` | `reapply` | `catalog.apply_catalog` |

Cada remoção/substituição cria uma **Cópia de Quarentena** (`.tar.aes` +
sidecar `.key`, DEK embrulhada por `meta_key` e por chave derivada da senha
mestra). O índice fica em `quarantine_index` (schema v5), com caminho relativo
a `DATA_DIR`. A página Configuração → Backups lista, restaura (tudo-ou-nada,
com quarentena prévia do estado atual), apaga e "Apaga antigos" (mantém a
mais recente por tipo+entidade). Cápsulas legadas ficam em inventário
somente leitura.

Restaurar uma cápsula de auto-resolução suprime a auto-resolução daquele
tipo+entidade até uma resolução manual. O relatório de auto-resoluções fica
pendente em `runtime_state["recovery_auto_report"]` até `POST
/api/recovery/report/ack`.

Erros: par não suportado → 400; `FileNotFoundError` → 404; `PermissionError`
(incl. `VaultKeyMismatch`) → 409. `finalize` re-gateia `requires_auth`.

## user.js / pref (`pwm/userjs.py`)

`STATUS ∈ {applied, missing, divergent, no_file}`

```
no_file / missing ──set_prefs── applied
divergent ──set_prefs── applied        (single-write upsert; no-op → False)
qualquer ──remove_prefs── (bottom-up; no-op → False)
```
Perfis indisponíveis: `("unavailable", "criptografado"|"perfil ausente"|"sem profile"|"sem template")`. Escrita em perfil em uso prossegue ("efeito ao reiniciar").

## Add-on — ciclo de vida (`pwm/addons.py`, `data/addon-state.json`, histórico últimos 20)

```
never ──export_addon── exported | "exported (partial)"
never ──launch_dialog_install (awaiting)── installed (uuid em prefs.js) | cancelled (aberto e fechado sem instalar)
never ──install_silent (awaiting, policy ativa)── installed (todos os alvos) → policy removida
never ──seed_install── installed (+marker seeded)   [retirado para novas instalações; uninstall_seed reverte]
import_addon ──(backup bruto → upsert → re-read verify)── verified
divergência na verificação ──auto-rollback restore_backup── failed(reason)
rollback_addon ── rolled-back
```

Estados completos do enum da UI: `never | installed | awaiting | cancelled | exported | "exported (partial)" | verified | failed | rolled-back`. `install-cancel` → `cancelled`. Falha de chave → `failed` com `backup_ts`.

## Cooldown de pendência (UI — `PendingActions.js`)

```
item em uso ──Fechar (SIGTERM)── 3 s COOLDOWN_SECONDS ──→ "Forçar fechar" (SIGKILL) visível
estado em escopo de módulo — sobrevive a modal/abas
```

## Modo e navegação (UI — `ui/stores/dashboard.js`)

- `currentMode: runtime | edit` — `enterEditMode` → edit; `exitEditMode`/`savePersonaSites` → runtime. `load()` não sobrescreve `edit`. Não existe mais `installMode`.
- `mainTab: personas | scripts | addons | config` (Configuração com `configPage: geral | perfis | dados | senhas`); `personaPage: catalogo | estado | lista` (default `catalogo`, home da seção Personas). Seleções (`selectedScriptId`, `addonCapture`) sobrevivem à troca de abas.
- `activity: {running, phase, current, total, message}` com fases `apply | lock | scripts | addons | externo`; reentrada bloqueada por `activity.running` em todas as ações mutadoras da UI.
- Aplicação externa: `load()` detecta `apply.running` → fase `externo` + polling GET `/status` a cada 2,5 s até `running=false`.
- Modo/consentimento de add-on vem do backend (`runtime_state.addon_install`): `silent` sem consentimento registrado degrada para `dialog` na leitura (`GET /settings/addon-install`); a UI relê antes de decidir.

## Instalação de add-on (UI — polling)

```
POST /addons/install (dialog|silent) ──2 s loop POST /addons/install-status──
    disco (uuid em prefs.js) → installed | aberto sem instalar → cancelled | timeout 300 s → install-cancel
```
