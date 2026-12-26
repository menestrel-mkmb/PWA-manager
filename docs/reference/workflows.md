# Workflows

Fluxos ponta a ponta. Fontes: `adapter/main.py`, `adapter/routes/*`, `systemd/pwa-manager.service`, `pwm/*`, `ui/stores/*`.

## Boot

Inicialização da unidade systemd e do ciclo de vida do adapter:

1. `ExecStartPre` (ordem obrigatória): `pwm deps-check` → `pwm recovery --full-scan --strict` → `pwm db verify-integrity` (Fase 2: com DB em repouso CIPHER e sem chave, recovery sai `fs_mode: true`/`db_ok: null` e verify sai **0** — nada do DB é lido pré-unlock)
2. `ExecStart`: `uvicorn adapter.main:app --host 127.0.0.1 --port $PWM_PORT --workers 1` com `TimeoutStopSec=120`

Lifespan do adapter (`adapter/main.py`) — com FS-mode da Fase 2 (DB em repouso CIPHER):

- start: `setup_logging()` → `initialize_db()` e passo de DB **SOMENTE se o DB é openable**; senão, `DatabaseLockedError` → boot FS-mode e os passos (imports/sync/flags/watcher) serão executados no warm-up pós-unlock (`adapter/warmup.py`).
- unlock (rota `/auth/unlock`, após `store.set_key`): `post_unlock_warmup(aes_key)` — **PRIMEIRO passo: `meta.unseal_all(aes_key)`** (v3: o config vivo precisa estar aberto p/ import/sync), depois deriva `db_key = HKDF(chave, "pwm-db")`, migra o DB para SQLCipher (idempotente, F2.1), aplica schema, importa sites do firefoxpwa via runtime sync, sincroniza config vivo, marca `reconcile_pending`, reseta `apply_progress`, sobe o watcher sempre ativo. Falha em qualquer passo nunca derruba o 204 do unlock.
- shutdown: para o watcher → `lock_all(store.any_key(), force=False, deadline_seconds=25)` quando `lock_on_logout=true` → **`meta.seal_all(key)` INCONDICIONAL (v3/D5 — política de metadados separada da de perfis; no-op sem chave na RAM)** → `store.wipe()` + `post_lock_cleanup()` (a **db_key também sai da RAM** — o DB fica em repouso CIPHER).

Não existe `ExecStop=pwm lock`: não há TTY para a senha mestre; o lock do shutdown cifra perfis com a chave que já está na RAM e o DB permanece automático (páginas sob SQLCipher).

Manifesto de boot em `DATA_DIR/recovery-manifest.json` (0600) — `{timestamp, requires_auth, anomalies: {…}, integrity: {db_ok, config_ok}}` — gravado por `pwm recovery --full-scan --strict` (exit 1 se `PRAGMA quick_check` falha; anomalies não vazio → `requires_auth=true`; config vivo selado (par `.aes`) → `config_ok: null` — v3). A tela de login usa `GET /api/recovery/manifest` (scan `run_sync`, não este arquivo).

## Autenticação e desbloqueio

```
senha admin ──POST /auth/login── bcrypt ── cookie JWT HttpOnly 15 min
cliente ──GET /config/crypto-params── PBKDF2-SHA256 600k local (salt do vault) ── 32 B ─
POST /auth/unlock {aes_key_b64, confirmed}
 ├ sentinela existe → verify_sentinel
 │   ├ ok → store.set_key → 204
 │   └ fail → 401 "Senha mestra incorreta." → tela unlock
 ├ sem sentinela + confirmed=true → prova key_opens_any_archive (.aes menor primeiro, limit=3, ~0,35 s)
 │   ├ não abre nenhuma → 409 ARCHIVE_KEY_MISMATCH
 │   └ abre ≥1 → create_sentinel + store.set_key → 204
 └ sem sentinela + confirmed=false → 409 mensagem de primeira execução (chave nunca armazenada)
```

Rotas protegidas usam `get_aes_key`: `401` sem JWT · `403` JWT válido sem chave.

Pós-204, o adapter roda o warm-up (nunca derruba o unlock): **v3 — primeiro `meta.unseal_all`** (envelopes/diários/snapshots/config vivo voltam a plaintext), depois `db_key = HKDF` + migração SQLCipher/schema/imports/sync/flags/watcher (Fase 2); contratos em [modules/adapter.md](modules/adapter.md) e [modules/meta.md](modules/meta.md).

## Reconciliação (mutações → convergência)

Toda mutação de persona/sites/sync responde rápido e marca `reconcile_pending: true`; a UI dispara `runApply`:

```
POST /actions/apply (SSE) → converge_state (thread executor)
  eventos: progress {current,total,message,profile_id?,action?,label?} · heartbeat 0,5 s
           complete {locked,unlocked,hidden,shown,pending,failed,rounds} (apenas estável) · error {error}
UI: loadResultante a cada progress; log de falhas; toast de resumo; load() no finally
SERVIDOR: progresso durável em runtime_state; clientes externos fazem polling GET /status a cada 2,5 s (fase "externo")
```

## Encerramento de sessão seguro (`POST /actions/lock`, SSE)

`SecureLockBtn` → UI entra em `locking` (Dashboard permanece montado, fase `"lock"`); servidor:

1. lê `lock_on_logout` (se `false`: sem criptografia de perfis, resultado desabilitado);
2. `lock_all(vault_key, force=false)` — cifra **todos os perfis gerenciados**, oculta todos os launchers, suspende o catálogo do firefoxpwa via `catalog.apply_catalog`;
3. `meta.seal_all(aes_key)` — **selo dos metadados, fora do condicional `lock_on_logout`** (v3 D5); conflito D4 recusa e segue honesto, o selo falho nunca trava o lock;
4. `store.wipe(session_id)` + `Set-Cookie: pwm_session=; Max-Age=0`;
5. evento `wiped` → UI: atraso 1,5 s → `onLockComplete()` → estado `login`.

Mesmo fluxo no shutdown do processo, com `deadline_seconds=25`.

## Recuperação

Roteamento: após unlock, o warm-up roda `recovery_auto.auto_resolve` (Cópias de Quarentena antes de qualquer remoção/substituição) e `finishUnlock` faz GET `/recovery/manifest`; `requires_auth=true` ou `report_pending=true` → RecoveryView. A tela mostra o relatório das auto-resoluções (entidade, descrição, ação, impacto, caminho/status da cápsula), avisos de cápsulas ausentes/corrompidas e só os cards manuais. "Ir para backups" fica sempre disponível (Configuração → Backups); "Ir para dashboard" só habilita sem anomalia manual. Ações destrutivas geram cápsula antes de mutar; `finalize` reavalia `requires_auth`. Equivalentes de CLI: `pwm resolve --type … --action …`, `pwm db rebuild-from-snapshot data/config.last_valid.json`, `pwm catalog restore`, `pwm backup restore <capsula> --out <dir>` (standalone, sem DB).

## Scripts (user.js)

Modelo: DB `scripts.prefs` ↔ arquivos reais `user.js` (o disco é a verdade por perfil).

- destino = perfis reais via `sites.profile_id`; `__template__` = linha fixa herdada por novos perfis.
- `POST /scripts/{id}/apply|remove` sobre `targets[]` sob `profile_ops()` → `{applied, skipped:[{id,reason}], failed}`. Motivos de skip: `criptografado`, `perfil ausente`, `sem template`; perfil em uso **não** pula ("efeito ao reiniciar").
- fluxo UI: card grid ↔ detalhe; seleção múltipla com select-all; seleção divergente recebe aviso de conflito; export/import JSON em Configuração → Importar/Exportar; import UI é sempre merge (`replace:false`) — `--replace` é exclusivo do CLI.
- export: GET `/scripts/export` → arquivo `pwm-scripts.json`; import aceita merge por id (duplicata rejeitada).

## Personas (backup portátil)

Modelo: envelope `pwm-personas` v1 (docs/plans/personas-backup.md) — manifesto de CRUD de personas + sites, com religação opcional site→perfil. Sites sem persona não entram no backup; as visões derivadas `all` (todos os sites detectados) e `unassigned` (sem persona) não são personas nem linhas do DB e não há mais flag `all_enabled`.

- export: UI (Configuração → Importar/Exportar, botões "Somente personas"/"Completo (com perfis)") → `GET /personas/export` (Somente personas) ou `?profiles=true` (Completo, com vínculos e estado `decrypted`/`locked`/`missing` computado no FS); CLI: `pwm persona export [dest] [--with-profiles]` (`-` = stdout). Download `pwm-personas[-completo]-<aaaammdd>.json`.
- import: UI (Configuração → Importar/Exportar, botão "Importar personas" + file input escondido; JSON malformado → `dialog.alert`) → `POST /personas/import` sempre merge por id (`replace` é exclusivo do CLI); CLI: `pwm persona import <src> [--replace]`. Dois passos: validação completa antes de qualquer escrita (entrada inválida = zero efeito); `PersonaError` → 400 (API) / exit 1 (CLI).
- religação de vínculos: só com prova do dado local — dir plaintext religa sem chave; `.aes` exige `decrypt_check` com a chave da sessão (API) ou do gate (CLI; sem chave em FS-mode → skip com aviso); sem dados/chave → skip reportado (`unlinked`), nunca clobber do `profile_id` local sem prova; vínculo verificado vence divergente.
- pós-import (rota e CLI): `publish_config()` + `set_reconcile_pending(True)` → UI recarrega (`load()`) e dispara `runApply`.
- fora do escopo: o vault não carrega personas.json — restore na ordem `pwm vault import` (perfis de volta no FS) → `pwm persona import` (vínculos religam aos `.aes` restaurados); sites importados sem o app instalado não viram mais anomalia `stale_site` (o runtime sync cuida do catálogo) (mesmo risco aceito de `rebuild_db_from_snapshot`); instalação automática de apps é FG-2 (o app nunca executa o binário do firefoxpwa).

## Add-ons

**Envelope de config (injeção):** captura por perfil (`POST /addons/capture`) → envelope `pwm-addon-storage` v1 (re-encode canônico; blobs de `_file_ids` e prefixos `/cache/`·`/filters/` listados como `skipped {reason:"cache-blob"}`) → aplicação por perfil: backup bruto com sha256 → upsert sqlite em `object_data` → re-read verify → divergência → auto-rollback → estado `verified`.

**Instalação — três modos:**

1. **dialog** (instalação real com o PWA aberto): `launch_dialog_install` troca `start_url` para `file://…/xpi` no firefoxpwa e lança via `systemd-run --user --collect --unit=pwm-launch-<uniq8> -p KillMode=process firefoxpwa site launch --url …` (fallback Popen); fila guiada de 1 por vez na UI; estado `awaiting`; polling a cada 2 s de POST `install-status`; uuid presente em `prefs.js` = prova de disco; sem instalação em 300 s → `install-cancel` (`cancelled`).
2. **silent** (política temporária): `install_silent` grava `ExtensionSettings[id] = {installation_mode: "normal_installed"}` em `runtime/distribution/policies.json` + registro gerenciado em `data/addon-policy.json`; XPI servida por GET `/api/addons/xpi/{id}` (sem auth, localhost-only); política removida quando todos os alvos instalados (ou via `policy-remove`); modo e consentimento vivem no backend (`runtime_state.addon_install` via `/settings/addon-install`, com consentimento explícito na UI; `silent` sem consentimento degrada para `dialog`). Diálogo/silencioso aceitam o PWA aberto; captura/injeção/rollback/seed exigem fechado.
3. **seed** (retirado para novas instalações): cópia de XPI + fusão de uuid em `prefs.js`; reversível via `uninstall_seed` (exige marcador `seeded`; restauração de prefs byte-exata).

```
POST /addons/install {mode} → por alvo (fila guiada na UI)
   → install-status loop 2 s (timeout 300 s → install-cancel)
   → prova de disco → "installed" → fim da fila → loadAddons(); (silent) política removida
```

## Vault (resgate/restauração)

`pwm vault export` — tar.gz com `profiles/`, `real-profiles/`, `vault.json`, `scripts.json`, `addons/*.json`, `README.txt` — escrita atômica, chmod 600, extração segura (rejeita path traversal, nunca falha por schemas desconhecidos — warning + segue). **v3**: passa pelo gate `_ensure_db_key()` (desela metadados, inclui envelopes/scripts, re-sela ao sair); **sem chave e com metadado selado → exit 1 honesto**.

`pwm vault import` — gate primeiro (v3/D12: o unseal vem **antes** da extração — extrair sobre `<nome>.json.aes` local criaria coexistência que o unseal resolveria pelo lado antigo); substitui perfis; upsere de scripts; envelopes de `addons/` → `addon-envelopes/` (inventário do selo — o lock seguinte os cobre); `invalidate_sentinel()` (próximo unlock exige confirmação). Sentinela nunca é incluída no export. Salt divergente confirmado → re-selo do atexit cancelado (o plaintext fica para o lock seguinte, que já sela com a chave importada).

## Runtime: perfis, extração e eventos

- **Sincronização automática**: `runtime_sync.sync_runtime_sites()` reconcilia `config.json` ↔ tabela `sites`; `all`/`unassigned`/`temp-new` não existem como personas persistentes — `all` e `unassigned` são visões derivadas e sites sem persona são sempre ativos; remoções externas viram eventos recentes (máx. 30) com `dismiss` (não apaga perfil nem `.lock.aes`) e `reinstall` (mesmo perfil, restaura vínculos de persona via `firefoxpwa site install`).
- **Perfis do runtime**: `GET /api/runtime/profiles` lê o `config.json` (contagens, `shared`, `is_default`). `POST /api/runtime/profiles/{app_id}/extract` cria um perfil vazio via `firefoxpwa profile create` e move o mesmo `app_id` no `config.json` + `sites.profile_id`, sob `profile_ops` (backup em `backups/runtime-profiles/` + `config.json.pwm.bak`, restauração em falha; recusa perfil em uso e perfil já dedicado). Nenhum dado é copiado.
- **UI**: seção Configuração (`Geral` · `Perfis` · `Importar/Exportar` · `Backups` · `Trocar senhas`) substitui Segurança; `Geral` concentra cifra ao sair e modo de instalação de add-ons (Diálogo/Silencioso com consentimento e lista de policies); `Perfis` lista perfis, extrai com aviso de perfil compartilhado e mostra o histórico do runtime; `Importar/Exportar` reúne backups portáteis de personas e scripts (export JSON + import com merge); `Trocar senhas` mantém wizard e log.

## Watcher da config viva

`_config_watcher_loop` (intervalo 3 s — mtime/tamanho do `config.json` do firefoxpwa): sempre ativo no lifespan; mudança no runtime → `sync_runtime_sites` (novos PWAs entram sem persona/sempre ativos; remoções externas saem do DB com evento no histórico `runtime_sync_events`, preservando perfis/selos e suspensões; `changed` → republica o config vivo). Eventos recentes: `GET /api/sites/events`, `POST /api/sites/events/{id}/dismiss`, `POST /api/sites/events/{id}/reinstall` (mesmo perfil, restaura vínculos de persona). Gatilho manual: POST `/sites/sync?reconcile=…`.

## Pendências (pending_lock)

Sempre enriquecidas com `label`/`apps`/`in_use`. UI: "Fechar" (SIGTERM) → cooldown 3 s → "Forçar fechar" (SIGKILL) via POST `/actions/close {app_id?|profile_id, force}` → `terminate_profile` + `retry_pending`; "Tentar novamente" → POST `/actions/retry`.
