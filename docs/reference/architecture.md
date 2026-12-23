# Arquitetura

Documento canônico da arquitetura implementada. Planos históricos localizam-se em `docs/plans/`; este diretório (`docs/reference/`) é a verdade atual.

## Visão geral

PWA-manager é um gerenciador de PWAs do Firefox (`firefoxpwa`) com selo parcial dos dados sensíveis dos perfis de navegador, dividido em três camadas desacopladas:

```
┌────────────────────────────────────────────────┐
│  ui/            Vue 3 + Pinia (SPA, sem build) │
│  Fetch same-origin /api · SSE over fetch        │
└──────────────┬─────────────────────────────────┘
               │ HTTP (127.0.0.1, cookie HttpOnly)
┌──────────────▼─────────────────────────────────┐
│  adapter/       FastAPI (uvicorn, workers=1)   │
│  Sessão em RAM · JWT cookie · SSR/SSE          │
└──────────────┬─────────────────────────────────┘
               │ import direto
┌──────────────▼─────────────────────────────────┐
│  pwm/           Núcleo (Python ≥ 3.11)          │
│  DB SQLite · criptografia · perfis firefoxpwa  │
└────────────────────────────────────────────────┘
```

- **`pwm/`** — toda a lógica de domínio. Sem dependência de HTTP. Testável isoladamente.
- **`adapter/`** — tradução HTTP: rotas, sessão, SSE. Sem lógica de domínio própria (apenas despacho, mapeamento de erros e ciclo de vida do processo).
- **`ui/`** — consome exclusivamente `adapter/`. Nunca acessa disco ou executa comandos.

## Modelo de dados: DB é verdade para personas/links; runtime para PWAs/perfis

O DB é a verdade para personas, vínculos e reconciliação; o `config.json` do firefoxpwa é a verdade para PWAs instalados e seus perfis reais (o runtime sync importa adições e registra remoções externas em `runtime_state.runtime_sync_events`). O restante do filesystem é estado derivado.

| Armazenamento | Papel | Conteúdo |
|---|---|---|
| `data/persona_manager.db` (SQLite, WAL) | **Verdade** para relacionamentos e estado de reconciliação — **SQLCipher em repouso** (`db_key` HKDF) | `personas`, `sites`, `persona_sites`, `runtime_state`, `desktop_files`, `scripts` |
| `data/config.complete.json` | Snapshot derivado do DB — **selado PWM2 em repouso** (v3) | Config completa gerada por `merge.generate_config()` |
| `data/config.last_valid.json` | Backup do último snapshot válido — **selado em repouso** (v3) | Usada por `pwm db rebuild-from-snapshot` |
| `~/.config/pwa-manager/config.json` | Estado vivo do firefoxpwa — **selado em repouso** (v3) | Escrita de `merge.publish_config()`; leitura do watcher (3 s) |
| `data/profiles/<persona_id>.aes` | Payload cifrado (cópia do gerenciador) | **Payloads de perfis nunca estão no DB ou snapshots** — somente em `.aes` |
| `data/real-profiles/<ulid>.lock.aes` | Pacote selado (lock parcial) dos dados sensíveis do perfil real | cookies, logins, armazenamento web e estado de extensões saem do diretório |
| `~/.local/share/firefoxpwa/profiles/<ulid>/` | Diretório do perfil real | permanece no disco com `user.js`, `prefs.js`, histórico, caches e IndexedDB de extensões; só o conjunto sensível é selado/restaurado |
| `data/vault.json` | Parâmetros de derivação | apenas salt + iterações; senha mestre nunca em disco |
| `data/key-sentinel.aes` | Cifra de teste da chave | `AES-GCM(pwm-sentinel-v1, chave do cofre)` |

**Selo dos metadados (v3)**: os artefatos privativos do manager fora do DB (envelopes, diários, snapshots, config vivo, backups de add-on) são selados PWM2 sob `meta_key = HKDF(vault_key, "pwm-meta")` no ciclo lock/shutdown (incondicional) e deselados no unlock; o filesystem é o estado (`.aes` = selado). Inventário e contratos: [modules/meta.md](modules/meta.md).

**Lock parcial dos perfis**: `lock_profile` sela somente o conjunto sensível em `data/real-profiles/<ulid>.lock.aes` (TAR cifrado PWM2) e remove esses arquivos do diretório; o perfil continua no disco com prefs, histórico e caches. Um journal `. <ulid>.lock-journal.json` cobre interrupção entre empacotar e remover o plaintext; no unlock, plaintext regenerado pelo Firefox é movido para `backups/lock-conflicts/` antes de restaurar o pacote (o pacote vence, sem merge silencioso). Não há compatibilidade com o `.aes` antigo de perfil inteiro.

Reconciliação: mutações alteram o DB e marcam `reconcile_pending`; `converge_state()` planeja o diff desejado↔real e aplica até estado estacionário. Detalhes em [state-machines.md](state-machines.md#máquina-de-convergência).

## Camadas de bloqueio (serialização de escrita)

1. **`pwm/oplock.profile_ops()`** — RLock inter-thread + `flock(LOCK_EX)` inter-processo em `data/.op.lock`. Envolve toda mutação de perfil: crypt/decrypt, `apply_state`, `lock_all`, escrita de `user.js`, import/rollback de add-on e o selo dos metadados (`meta.seal_all`/`unseal_all`, v3 — as duas direções). Reentrante na mesma thread.
2. **Uso de perfil detectado em execução** — `profiles_io.is_profile_in_use()`: varredura de `/proc/*/cmdline` por `--profile <dir>` (cache TTL 2 s) → teste `flock` em `.parentlock` → `lsof +D` opcional. Perfis em uso recebem status `pending`, não bloqueio.
3. **Guarda de escrita em stores externos do host** — `external.assert_writable(path)`: em instância sandbox (`PWM_EXTERNAL_HOME` declarado), toda escrita fora de `DATA_DIR`/home declarada levanta `HostStoreBlockedError`. Escapes: autorização pelo caminho, jamais pelo env fino.
4. **Segurança de conteúdo**: ver [workflows.md](workflows.md#autenticação-e-desbloqueio) e [runtime.md](runtime.md).
5. **Selo parcial do perfil real**: `lock_profile` sela apenas `profiles_io.sensitive_entries` em `.lock.aes` com TAR + PWM2 e journal atômico; o diretório permanece e nunca é apagado. `unlock_profile` restaura o pacote e move qualquer plaintext recriado pelo Firefox para `backups/lock-conflicts/` (o pacote selado vence; conflito fica registrado em `runtime_state.lock_conflicts`). Scripts (`user.js`) continuam aplicáveis a perfis selados.

## Pilha de segurança

```
bcrypt (senha admin) → JWT HS256 HttpOnly cookie (TTL 15 min)
                     → chave de sessão em RAM do processo
PBKDF2-SHA256 600k (senha mestre, no navegador) → AES-256-GCM
                     → chave de 32 B postada no unlock → RAM do servidor
db_key = HKDF(vault_key, "pwm-db") → SQLCipher (DB em repouso CIPHER, páginas nunca plaintext)
meta_key = HKDF(vault_key, "pwm-meta") → PWM2 por artefato (selo dos metadados: envelopes, diários, snapshots, config vivo, backups de add-on)
sentinela data/key-sentinel.aes  → prova de chave (valida contra sentinel e .aes)
```

- A senha mestre nunca é transmitida após a derivação: o navegador deriva a chave (PBKDF2 local) e envia apenas os 32 bytes.
- O cofre (`vault.json`) guarda apenas salt e iterações; a chave não deriva do hash admin (bcrypt é unidirecional).
- `db_key = HKDF(vault_key, info="pwm-db")` (Fase 2/v2): subchave de domínio dedicado; o banco em repouso é SQLCipher — sem unlock NADA lê o DB (R7/FS-mode); warm-up pós-unlock deriva e migra se necessário; lock/shutdown apaga a db_key da RAM.
- `meta_key = HKDF(vault_key, info="pwm-meta")` (Fase 3/v3): subchave para o **selo dos metadados** (`pwm/meta.py`): envelopes de add-on, diários, `config.complete/last_valid.json`, config vivo, `policy-backups/` e backups de add-on (`backups/addon-store/<ts>/` selo por diretório `<ts>.tar.aes`). Filesystem é o estado do selo (plain = aberto; `.aes` = selado): unlock desela (warm-up, primeiro passo), lock/shutdown sela (incondicional); CLI desela no gate e re-sela o próprio conjunto na saída. Conflito (plaintext e `.aes` coexistindo) é recusado honestamente, nunca arbitrado. Runtime-visible (`firefoxpwa/*`, launchers, `addon-xpi/`, `vault.json`, sentinel e `pwm.log` sem labels) fica fora do selo.
- `assert_key_matches_archives` (vista em `pwm/vault.py`) protege toda operação de cifragem contra cifrar com chave errada; falha vira `failed[{"id": "vault_key"}]` / HTTP 409.
- A senha mestre termina em disco somente dentro de `.aes` (fluxo de alteração de senha); em qualquer outro fluxo existe apenas em RAM.

## Sistema de arquivos — pontos de extensão

| Variável | Efeito | Restrição |
|---|---|---|
| `PWM_DATA_DIR` | Raiz do `DATA_DIR` | Somente env/`Environment=`; `.env` usa `extra="forbid"` |
| `PWM_EXTERNAL_HOME` | Reposiciona a raiz dos 4 stores do host (perfis reais, config firefoxpwa, `apps_dir`, config viva) | Sandbox; travessias de escrita são bloqueadas |
| `PWM_HOST_STORES=1` | Escape de operação para autorizar escrita no host | Lido de `os.environ` diretamente, nunca de `.env` |
| `PWM_REAL_PROFILES_DIR` / `PWM_FIREFOX_CONFIG` / `PWM_APPS_DIR` / `PWM_LIVE_CONFIG` / `PWM_TEMPLATE_DIR` | Sobreposições finas | Têm precedência sobre raiz+sujeito |
| `PWM_SKIP_DEP_FIREFOXPWA=1` | Fuga do guarda de runtime (somente binário) | Somente env |

Referência completa: [runtime.md](runtime.md).

## Invariáveis de arquitetura

- **Ordenação determinística**: todas as listagens voltam ordenadas por nome em `casefold` (personas, sites, scripts, add-ons, pendências).
- **Atomicidade de escrita** (`chmod 0600` nos artefatos sensíveis): `.aes.tmp → replace`, `catalog.json.pwm.tmp → replace`, `vault.json`, backups com `0600`.
- **Idempotência**: `initialize_db` e migrações rodam em qualquer boot; `runtime_sync.sync_runtime_sites` e `_sync_live_config` são idempotentes; `set_prefs`/`remove_prefs` retornam `False` em no-op.
- **Runtime profiles**: a página Perfis lê `config.json` (contagem/badges shared/Default) e extrai um PWA para um perfil novo vazio via `firefoxpwa profile create` sob `profile_ops`, movendo o mesmo `app_id` sem copiar dados; backup em `backups/runtime-profiles/`.
- **Um aplicador por processo**: `--workers 1` é obrigatório (sessão e progresso de apply vivem em RAM/DB local).
- **Workspace de referência de perfis**: `managed_profile_ids()` (ULIDs reais em `sites.profile_id`) para perfis reais, `managed_persona_ids()` para a cópia do gerenciador em `data/profiles/`. Perfis do runtime sem PWA no DB aparecem em `runtime_profiles.list_profiles()` por leitura direta do `config.json`; extração nunca copia dados e atualiza `sites.profile_id` sob `profile_ops`.

## Referências cruzadas

- Esquema do DB e registro de chaves: [data-model.md](data-model.md)
- Máquinas de estado: [state-machines.md](state-machines.md)
- Contratos HTTP e CLI: [api.md](api.md), [cli.md](cli.md)
- Contratos por módulo: [modules/](modules/)
