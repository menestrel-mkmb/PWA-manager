# API HTTP

Superfície do `adapter/` (FastAPI). Base `/api`, mesmo domínio; CORS apenas `http://localhost:5173` (dev). Dependências:

| Dependência | Exige | Falha | Usada em |
|---|---|---|---|
| `get_session_payload` | Cookie JWT `pwm_session` (HS256) | 401 `Não autenticado` / `Sessão expirada` / `Token inválido` | `GET /auth/session` |
| `get_session_id` | Cookie JWT `pwm_session` (HS256, TTL = `session_ttl_seconds`, default 15 min) | 401 `Não autenticado` / `Sessão expirada` / `Token inválido` | rotas pré-unlock |
| `get_current_session` | JWT + chave registrada | 401 / 403 | rotas pós-unlock |
| `get_aes_key` | JWT + chave 32 B na RAM (`session_store`) + **DB openable** (Fase 2) | 401 sem JWT · 403 sem chave · 403 `Unlock necessário` (FS-mode: DB cipher sem db_key) | maioria das rotas |

Mapeamento de erros de domínio: `ScriptError`→400, `AddonError`→400, `LookupError`→404, `PermissionError` (incl. `VaultKeyMismatch`)→409, `HostStoreBlockedError`→403, `DatabaseLockedError`→**403 handler global** (FS-mode).

## Erros e idioma

Toda resposta de erro humana usa `detail` como **objeto**:

```json
{
  "detail": {
    "code": "auth.invalid_password",
    "message": "Incorrect password",
    "params": {}
  }
}
```

- `code` é inglês, slug-safe e estável (`auth.*`, `vault.*`, `personas.*`…).
- `message` é localizada pelo header `Accept-Language`; sem header ou idioma desconhecido, `en-US`.
- `params` contém os valores de interpolação; extras existentes (`reason`, `hint`, `replacable`, `state`, `errors`) são preservados.
- `pt-BR` é suportado; idioma/código ausente cai silenciosamente para `en-US`.
- 422/404/405/500 também passam pelo envelope (`request.*` / `internal.*`); os `errors[]` técnicos do Pydantic continuam em inglês.
- Logs internos e detalhes de diagnóstico não são traduzidos.

## Auth — `/api/auth`

| Rota | Req | Res | Erros |
|---|---|---|---|
| `POST /login` | `{password}` | `{status: "ok"}` + cookie HttpOnly JWT | 401 senha incorreta; 500 hash admin não configurado |
| `GET /session` | — | `{expires_in}` — segundos restantes (relativo) do JWT; alimenta o timer de expiração proativa da UI | 401 sessão expirada/inválida |
| `POST /unlock` | `{aes_key_b64, confirmed=true, replace_sentinel=false}` — b64 de 32 B exatos | 204 vazio | 401 sentinela não confere (com `.aes` existentes); 409 `{message SENTINEL_MISMATCH, replacable: true}` — sentinela divergente com 0 `.aes` (segunda tentativa com `replace_sentinel=true` substitui e segue); 409 ARCHIVE_KEY_MISMATCH; 409 first-run (sem sentinela, `confirmed=false`) |

`confirmed=false` é o auto-unlock pós-login: valida a chave mas nunca cria sentinela nem a armazena.

## System — `/api`

| Rota | Req | Res |
|---|---|---|
| `GET /sync` | — | `{anomalies, db_consistent, fs_consistent, config_valid, requires_resolution}` (run_sync, somente leitura) |
| `GET /config/crypto-params` | JWT only | `{iterations, hash: "SHA-256", key_size: 32, salt_b64}` |
| `GET /settings/addon-install` | JWT | `{mode: "dialog"\|"silent", consent: bool, managed_policies: [{addon_id, ts, install_url, active}]}` |
| `POST /settings/addon-install` | `{mode?, consent?}` | idem — grava `runtime_state.addon_install`; `silent` sem consentimento → 400; consent `false` sem modo rebaixa para `dialog`; corpo vazio → 400 |
| `GET /settings/lock-on-logout` | JWT | `{enabled}` (default true) |
| `POST /settings/lock-on-logout` | `{enabled}` | `{enabled}` |
| `POST /sites/sync?reconcile=bool` | — | `{imported, updated, removed, removed_ids, added_ids, total_in_config, changed, config_synced, ...}`; com `reconcile=true`: + `{locked, unlocked, hidden, shown, pending, failed}`; sempre incrementa `apply_gen` |
| `GET /status` | — | `{reconcile_pending, pending, firefoxpwa_ok, apply, last_apply}` |

O watcher do `config.json` do firefoxpwa roda continuamente no processo (intervalo ~3 s), independentemente de modo instalação: cada mudança chama `pwm.runtime_sync.sync_runtime_sites()` e republica o config vivo. `install-mode` foi removido; o consentimento/modo de add-ons vive em `runtime_state.addon_install` e é exposto por `/settings/addon-install`.

## Setup — `/api/setup` (`get_session_id`; JWT válido, pré-unlock)

Rotas do onboarding web (`docs/plans/web-first-run-setup.md`): o instalador não pede mais senhas — a primeira senha nasce na UI. **Nota**: no bootstrap de instalação virgem o DB nasce plaintext e é migrado para SQLCipher no primeiro unlock (mesmo caminho da migração F2.1 — `from_pwm_needs_migration`).

| Rota | Req | Res |
|---|---|---|
| `GET /state` | — | `{vault_present, sentinel_present, archives: {manager, real}, vault_state}` — visão de saúde do cofre (única fonte) |
| `POST /bootstrap` | — | 200 `{mode: "onboarding"\|"admin_reset"\|"blocked", state: <state>}` + cookie de sessão (S1/S3/S4); 401 config válida (S8 — stateless: a UI cai no login normal); 409 blocked sem cookie (S5/S6 — só guia, sem sessão) |
| `POST /initialize` | `{admin_password}` | 201 `{status, mode, crypto_params: {iterations, hash, key_size, salt_b64}}` + sessão (cofre novo criado); 409 se hash/vault/aes já existem |
| `POST /admin-password` | `{admin_password}` | `{status, state}` — só o hash admin (reset S3/S4; não toca o cofre); 409 se hash já existe |
| `POST /inspect` | multipart: bundle tar | `{salt_b64, iterations, format, version, aes_manager, aes_real}` (400 inválido) — cliente exibe `salt_fp` (8 primeiros bytes em hex) como cara-crachá |
| `POST /restore-backup` | multipart: bundle + Form `aes_key_b64` (32 B) | 204 — valida manifest, **desela o selo local com a chave postada quando existe metadado `.aes`** (v3/D12: unseal ANTES de extrair; não abre → 409 genérico "salt ou senha mestra incorreta ou ausente"), prova **todos** os `.aes` (streaming, sem fim no disco), extrai (envelopes → `addon-envelopes/`), mescla scripts, invalida sentinela; 409 genérico; 400 chave/tar inválidos |

## Vault — `/api/vault` (`get_aes_key` salvo onde indicado)

Wizard de troca de senha — mestra e administrador (ciclo v3, plano
`change-master-password-cycle-v3`; `run_password_switch` em fases decrypt → **rekey do SQLCipher** → reconfirm, retomável por `runtime_state`). Zero-knowledge: as CHAVES (velha e nova) são derivadas no navegador (PBKDF2) e as rotas recebem só os 32 B em b64 — a senha de ADMINISTRADOR é a exceção por design (vive em bcrypt server-side, mesma exposição do `/auth/login`).

| Rota | Req | Res |
|---|---|---|
| `GET /password-switch/status` | — | `{active, stage, preconditions: {ok, reason, hint}, remediation}` — pré-condições (fonte única `pwm.vault.switch_precondition`, CLI incluso): `encrypted_profiles`, `profiles_in_use`, `pending`, `no_sentinel`, `db_migration`, `meta_conflict`. `remediation` (fonte única `pwm.vault.remediation_state`, plano §11): `{sealed_real, sealed_manager, sites_sealed, sites_decrypted, can_decrypt_all, can_restore_legacy}` — flags que a UI usa para habilitar os 2 botões de remediação do check |
| `POST /password-switch/verify-master` | `{aes_key_b64}` (`get_session_id`; **não exige unlock**) | `{ok: true}` — prova da senha mestra ATUAL via sentinel (§3.2); 401 `master_password_incorrect` |
| `POST /password-switch/verify-admin` | `{admin_password}` (`get_session_id`; **não exige unlock e NÃO re-emite sessão** — o login re-emitiria o cookie e mataria a chave da RAM) | `{ok: true}` — prova da senha de administrador ATUAL via bcrypt (§3.1); 401 `admin_password_incorrect`; 409 `admin_hash_absent` |
| `POST /admin-password` | `{current_admin_password, new_admin_password}` (`get_session_id`; piso 8 / teto 72 chars — medidor de força roda no cliente) | `{status: "ok"}` — troca de admin: prova do bcrypt da ATUAL → re-hash no `.env` (0600, `pwm.config.overwrite_admin_hash`). **Instantânea, sem saga** (D-c: toca só o hash); sessões existentes não são invalidadas; 401/409 idem verify-admin |
| `POST /password-switch/backup` | — | Saga step 1: `{backup_id, dir, personas, scripts}` — grava personas+scripts (`data/backups/pre-switch-<ts>/` + `manifest.json` com sha256/contagens); falha aborta a saga |
| `POST /password-switch/verify-backup` | `{backup_id}` | Saga step 2: relê os arquivos do disco (sha256 + re-parse) → `{backup_id, dir, files: {<arq>: {count}}}`; 404 id desconhecido; 409 corrompido; 400 id malformado |
| `POST /password-switch` | `{old_aes_key_b64, new_aes_key_b64, backup_id}` (b64 de 32 B; `old` = a mestra ANTIGA derivada no browser — **prova no sentinel**, §3.4; `backup_id` **obrigatório** — o servidor RE-VERIFICA o backup antes da troca) | SSE: heartbeat 0,5 s + eventos **`stage` ao vivo** (`{stage}` conforme `runtime_state`; decrypt → rekey do SQLCipher → reconfirm — **SEM re-encrypt de perfis**, ciclo v2/fresh-start: perfis seguem desbloqueados) → `complete` (relatório `{complete, stage, rekeyed?, failed[], backup: {backup_id, dir}}`; sessão **invalidada** no sucesso: `reauth_required: true` + mensagem de re-login) ou `error {error}`; 409 precondição/`backup_required`/`backup_unknown`/`backup_corrupt`/`already_running`; 400 senha idêntica/`resume_needs_current_password`; 401 `old_password_incorrect` (sentinel não confere); retomada em `stage == "reconfirm"` (crash pós-troca de sentinela) exige `old == new` |

> Decisão mestra×admin (§4.2 do plano v3): a checagem "é replicada?" é do
> CLIENTE — no estado replicado a mesma senha passa em `verify-master` +
> `verify-admin`; no divergente as **DUAS** provas são obrigatórias em
> **qualquer** caminho (inclusive "só admin"). Cada troca tem prova
> server-side independente, então um cliente malicioso não pula nenhuma prova.
>
> UI: os 401 de `verify-master`, `verify-admin`, `/admin-password` e do SSE
> `/password-switch` são resposta de prova (senha errada) e **não** disparam
> o modal de sessão expirada; `/status`, `/backup` e `/verify-backup`
> continuam expirando.

## Recovery — `/api/recovery` (`get_aes_key`)

| Rota | Req | Res |
|---|---|---|
| `GET /manifest` | — | `{requires_auth, anomalies, fs_consistent, config_valid, report_pending, auto_resolved[], backup_issues[]}` — anomalias enriquecidas com `subject`, `auto_failure`/`auto_paused`; `auto_resolved` traz caminho/status da cápsula |
| `POST /resolve` | `{type, entity_id, action, target_persona_id?, target?}` | `{"status": <por par tipo×ação>}` — matriz completa em [state-machines.md](state-machines.md#recuperação--anomalia--ação); `entity_id`/`target`/`target_persona_id` são componentes únicos (sem `/`, `..`, absoluto ou symlink para fora da raiz); erros: 400 `recovery.invalid_target`/par inválido, 404 ausente, 409 `recovery.oplock_timeout`/permissão/vault |
| `POST /report/ack` | — | `{acknowledged}` — marca itens pendentes de `recovery_auto_report` como lidos |
| `POST /finalize` | — | `{requires_auth, anomalies}` |

## Backups — `/api/backups` (`get_aes_key`)

| Rota | Req | Res | Erros |
|---|---|---|---|
| `GET ""` | — | `{items: [{id, created_at, anomaly_type, action, origin, entity_id, entity_name, rel_path, key_rel_path, size_bytes, capsule_sha256, restored_at, acknowledged_at, status, path, key_path}], total_bytes, legacy: [{name, path, entries, size_bytes}], legacy_total_bytes}` — `status ∈ available\|missing\|corrupt` reconciliado a cada listagem | — |
| `POST /{id}/restore` | — | `{status: "restored", id, pre_restore_capsule, restored, skipped}` — nova cápsula `pre_restore` do estado atual, verificação/extração completa, lock `profile_ops`, `external.assert_writable`, troca de paths com rollback, transação de metadados (links órfãos são skipped, nunca 500 parcial) e `reconcile_pending` quando metadados mudam | 404 `backups.missing`/`not_found`; 409 `backups.corrupt`/`in_use`/`busy`; 403 `backups.host_blocked` |
| `POST /{id}/delete` | — | `{deleted, size_bytes}` — remove `.tar.aes` + `.key` + índice | 404 `backups.not_found` |
| `POST /delete-old` | `{dry_run?}` | `{count, size_bytes, ids, dry_run}` — mantém a mais recente por `(anomaly_type, entity_id)` (`created_at DESC, rowid DESC`); cápsulas legadas nunca entram | — |

## Personas — `/api/personas` (`get_aes_key`)

| Rota | Req | Res | Erros |
|---|---|---|---|
| `GET ""` | — | `[PersonaOut {id, name, enabled, sort_order, site_ids}]` — personas reais do DB + duas visões derivadas sem linha no DB: `{id: "all", name: "All", enabled: true, sort_order: 0, site_ids: [todos os sites detectados]}` e `{id: "unassigned", name: "No Persona", enabled: true, sort_order: 1, site_ids: [sites sem persona real]}` | — |
| `POST ""` | `{name}` | PersonaOut (id `uuid4().hex[:8]`) | 400 nome vazio |
| `POST /{id}/rename` | `{name}` | `{status, id, name}` | 400 se `id` for `all`/`unassigned`/`temp-new` (visão derivada/legado); 404 |
| `POST /{id}/delete` | — | `{status: "deleted", id, reconcile_pending: true}` — artefatos não vazios em `PROFILES_DIR` viram cápsula de quarentena cifrada (`deleted_persona`) antes de sair do disco | 400 se `all`/`unassigned`/`temp-new`; 404; cascatada de `persona_sites` |
| `POST /{id}/sites` | `{site_ids[]}` | `{status: "saved", id, count, reconcile_pending: true}` | 400 se `all`/`unassigned`/`temp-new`; 404 |
| `POST /{id}/toggle` | — | `{status: "toggled", id, reconcile_pending}` | 400 se `all`/`unassigned`/`temp-new` (visão derivada sempre ativa); 404 |
| `POST /enable-all` | — | `{status: "enabled_all", enabled, reconcile_pending}` — ativa personas reais desabilitadas (`enabled` = alteradas, 0 = idempotente) + `publish_config` + reconcile (botão "Descriptografar tudo" em Configuração → Trocar senhas; a aplicação via SSE `/actions/apply` segue sendo da UI) | — |
| `GET /export?profiles=` | — | envelope `pwm-personas` v1 + `Content-Disposition: attachment; filename="pwm-personas.json"`; `profiles=true` acrescenta vínculos site→perfil com estado computado no FS (`decrypted`/`locked`/`missing`); exclui `all`/`unassigned`/`temp-new` (views/legado) e sites sem persona | — |
| `POST /import` | `{personas[], sites[], profiles?[], replace=false}` | `{status: "imported", created, updated, removed, sites_created, sites_updated, linked, unlinked, reconcile_pending}` (merge por id; `replace` é CLI-only e ignora linhas sintéticas legadas; `all_enabled` é ignorado) | 400 `PersonaError` (formato/versão desconhecidos, `Entrada #N`, id sintético/reservado `all`/`temp-new`/`unassigned`, id duplicado) |

## Sites / Effective

| Rota | Req | Res |
|---|---|---|
| `GET /api/sites?persona_id=` | — | `[{app_id, name, url, icon_url, source, profile_id, persona_count, persona_names, unassigned}]` (contagem exclui `all`/`unassigned`/`temp-new`; ORDER BY name NOCASE) |
| `GET /api/sites/events` | `get_aes_key` | `{items: [{id, kind: "added"\|"removed", ts, app_id, name, url, icon_url, profile_id, persona_ids, resolved?, reinstalled_app_id?}]}` — histórico recente (máx. 30) do runtime sync, mais novo primeiro |
| `POST /api/sites/events/{event_id}/dismiss` | — | remove só o evento; perfil e `.lock.aes` ficam intactos; 404 `sites.event_not_found` |
| `POST /api/sites/events/{event_id}/reinstall` | — | executa `firefoxpwa site install` no mesmo perfil, restaura vínculos de persona e sincroniza; 404 evento ausente; 400 `sites.reinstall_failed` em falha |
| `GET /api/effective/state` | `get_aes_key` | `effective_view()`: sites com `profile_state ∈ {both, decrypted, encrypted, missing}`, pendências, summary, last_apply (sem `install_mode`) |

## Runtime profiles — `/api/runtime/profiles` (`get_aes_key`)

Listagem e extração dos perfis reais do runtime (`config.json` do firefoxpwa; fonte da verdade é o runtime, não o DB):

| Rota | Req | Res |
|---|---|---|
| `GET ""` | — | `{profiles: [{profile_id, name, description, is_default, shared, site_count, sites: [{app_id, name, url}]}]}` — `shared` = mais de um PWA; `is_default` = perfil `Default` |
| `POST "/{app_id}/extract"` | `{name?}` | `{status: "extracted", app_id, profile_id, name, source_profile_id, source_shared, backup, db_updated}` — cria perfil NOVO vazio via `firefoxpwa profile create`, move o MESMO `app_id` no `config.json` sob `profile_ops` e atualiza `sites.profile_id`; sem cópia de dados; 409 `runtime_profiles.in_use`/`already_dedicated`, 404 `site_not_found`; backup em `data/backups/runtime-profiles/` + `config.json.pwm.bak` |

## Actions — `/api/actions` (`get_aes_key`)

| Rota | Req | Res |
|---|---|---|
| `POST /restore` | `{profile_ids?[], all? bool}` | `{restored[], failed[{id,error}]}` |
| `GET /pending` | — | `{items[...]}` (enriquecidos com `label`/`apps`/`in_use`) |
| `POST /retry?force=` | — | ApplyReport `{locked, unlocked, hidden, shown, pending, failed}` |
| `POST /close` | `{app_id? , profile_id?, force}` | `{profile_id, pids, closed, forced, locked, hidden, pending, failed}` (404 se perfil não resolvido) |
| `POST /apply` (SSE) | — | eventos `progress` / `complete` (só estável, com `rounds`) / `error`; heartbeat 0,5 s |
| `POST /lock` (SSE) | `get_current_session` | eventos `progress` → `complete` (payload lock_all) → `wiped`; wipe da chave + cookie expirado no fim |

## Scripts — `/api/scripts` (`get_aes_key`; ScriptError→400, LookupError→404)

| Rota | Req | Res |
|---|---|---|
| `GET ""` | — | lista (ORDER BY title NOCASE) |
| `POST ""` (201) | `{title, description="", prefs[]}` | script |
| `PUT /{id}` | `{title, description, prefs}` | script |
| `DELETE /{id}` | — | `{deleted: true}` |
| `GET /{id}/status` | — | `{items[{app_id, name, profile_id, status, reason, in_use}], template}` |
| `POST /{id}/apply` | `{targets[], include_template}` | `{applied, skipped[{id,reason}], failed, template}`  |
| `POST /{id}/remove` | `{targets[], include_template}` | idem |
| `GET /export` | — | `pwm-scripts` v1 + `Content-Disposition: attachment` |
| `POST /import` | `{scripts, replace=false}` | `{created, updated, removed}` (formato/version inválidos → 400) |

## Add-ons — `/api/addons` (`get_aes_key`; AddonError→400, LookupError→404)

| Rota | Req | Res |
|---|---|---|
| `GET ""` | — | `overview()` |
| `POST /capture` | `{addon_id, profile_id?}` | envelope `pwm-addon-storage` v2 (`{format, version: 2, addon_id, keys, sync_keys, skipped}`) |
| `POST /apply` | `{addon_id, source_profile?, envelope?, targets[], install=false}` | escrita direta no perfil (exige PWA fechado); aceita envelope v1/v2; `{applied[{profile_id,state,written,kept,backup_ts,seeded}], skipped, failed[{profile_id,error}]}` |
| `POST /install` | `{addon_id, targets[], mode="seed"\|"dialog"\|"silent"}` | por modo: dialog exige exatamente 1 alvo (400); `{installed[{profile_id, uuid, xpi}], skipped, failed}`; dialog/silent aceitam PWA aberto (seed e escritas diretas exigem fechado) |
| `POST /install-status` | `{addon_id}` | payload de detecção/conclusão (polling UI 2 s) |
| `POST /install-cancel` | `{addon_id, profile_id?}` | cancela pendência |
| `POST /policy-remove` | `{addon_id}` | `{policy_removed, cancelled, done}` |
| `GET /xpi/{addon_id}` | **sem auth** (localhost) | `FileResponse application/x-xpinstall`; 404 se cache falha |
| `POST /uninstall` | `{addon_id, targets[]}` | `{restored, skipped, failed}` |
| `POST /verify` | `{addon_id, profile_id}` | `{"state": "verified", "keys": n}` |
| `POST /rollback` | `{addon_id, profile_id, ts?}` | estado `rolled-back` |

## UI — endpoint map (lado cliente)

A UI consome apenas as rotas acima via `Api` (fetch, `credentials:"include"`); SSE via POST-over-fetch (EventSource não faz POST). Fluxos de chamada: [ui.md](ui.md); contratos de cada rota: tabelas acima.
