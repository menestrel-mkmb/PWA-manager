# Runtime e operação

Contrato de execução. Fontes: `systemd/pwa-manager.service`, `scripts/install-service.sh`, `pwm/config.py`, `pwm/logging_config.py`.

## Unidade systemd --user

Renderizada pelo instalador com placeholders `@@VENV_BIN@@`, `@@PORT@@` (default 8765), `@@DATA_DIR@@` (`%h/.local/share/pwa-manager`), `@@ENV_FILE@@` (`%h/.config/pwa-manager/.env`).

```ini
[Service]
Type=simple
Environment=PWM_LOG_LEVEL=INFO PWM_PORT PWM_DATA_DIR PWM_ENV_FILE PWM_HOST_STORES=1
ExecStartPre=pwm deps-check
ExecStartPre=pwm recovery --full-scan --strict
ExecStartPre=pwm db verify-integrity
ExecStart=uvicorn adapter.main:app --host 127.0.0.1 --port $PWM_PORT --workers 1
TimeoutStopSec=120
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=read-only
ReadWritePaths=<DATA_DIR> %h/.local/share/firefoxpwa %h/.local/share/applications
             %h/.config/pwa-manager %h/.var/app/org.mozilla.firefox/... (flatpak, - prefix) /tmp
PrivateTmp=true
MemoryDenyWriteExecute=true
RestrictRealtime=true
MemoryMax=512M
CPUQuota=80%
```

**FS-mode (Fase 2/v2)**: os dois gates de DB (`recovery --strict`, `verify-integrity`) rodam pré-unlock com o DB em repouso CIPHER — manifesto sai com `fs_mode: true`/`db_ok: null` e verify sai **0** (a verificação completa roda pós-unlock, no warm-up). Boot nunca toca o DB; corrupção comprovável (DB ilegível SEM vault) continua abortando strict.

Restrições effective:
- `--workers 1` obrigatório — sessão (`SecureSessionStore`) e watcher vivem no processo.
- `ReadWritePaths` define as únicas escritas permitidas; RWI denied  4 escritas essenciais levam a no-op silencioso.
- `MemoryMax=512M` compatível com streaming de criptografia (RAM constante, ~1 MiB por leitura).
- `WantedBy=default.target`: o `enable` cria o vínculo no alvo padrão do `systemd --user`, ativado no login. `graphical-session.target` não é ativado por Cinnamon/GNOME — usá-lo deixava o `enable` inerte (`docs/plans/enable-on-boot.md`). Linger **não** é habilitado pelo instalador (operação manual) e não garante boot com home criptografado.
- Escalonamento é por usuário Linux: `systemctl --user`; instalador independente por usuário.

**Home criptografado (ecryptfs).** O `systemd --user` pode iniciar antes do mount do home (com `Linger=yes`, no boot) e não enxerga `~/.config/systemd/user`; ele não revarre depois do mount. O instalador grava `~/.config/autostart/pwa-manager.desktop`, que roda `pwm service enable` no login gráfico — depois do mount — e faz `daemon-reload` + `start`. Para SSH/TTY, rode `pwm service enable` após o login. `Linger=yes` não antecipa o serviço: a unit, o venv, o DB e o vault estão dentro do home bloqueado.

## Instalador (`scripts/install-service.sh`)

Bandeiras: `--custom-install` (prompts interativos de porta/paths/kill), `--smoke-test` (pós-validação completa), `--migrate-checkout` (cópia opt-in de `repo/data` + `repo/.env` para os paths XDG, só em DATA_DIR sem DB — **sempre `cp -a`, nunca `mv`**), `--dev`, `--offline`, `--uninstall`, `--port=`, `--data-dir=`, `--env-file=` (`--yes` é alias sem efeito: o padrão já não pergunta; `--keep-original` está deprecado e virou no-op: a migração é sempre cópia). Saída em en-us com prefixos `[ok]/[info]/[warn]/[error]` e cabeçalho `PWA Manager — install v<versão> (<commit>)`. **Sem prompts de senha** (first-run web, `docs/plans/web-first-run-setup.md`): porta/paths usam os defaults (porta ocupada → kill do uvicorn do checkout ou sugestão automática); a senha admin/mestre nasce na UI (`POST /api/setup/bootstrap` → onboarding). Executa preflight com linha `Requirements found: ...`, `pwm init` (estrutural em instalação virgem: sem senha, sem cofre — `PWM_INIT_STRUCTURE_ONLY`), renderização da unidade, shim CLI `~/.local/bin/pwm` (mesmas variáveis do serviço) e healthcheck + UI check (200); com `--smoke-test` roda `scripts/smoke-test.sh` e, com `PWM_TEST_PASSWORD`, apply end-to-end (login 200 + `POST /api/actions/apply` `failed == []`). **Prod nunca consome dados do checkout**: `repo/data` e `repo/.env` são ignorados com `warn` (sem a flag `--migrate-checkout`) — o checkout é fonte de código, não de dados; a detecção de instalação anterior (`update`) olha só o estado XDG (DB ou hash em `ENV_FILE`) → mensagem única de atualização. Avisos, erros e o resumo final vão para o journal do usuário: `journalctl --user -t pwa-install`.

Layout: código `~/.local/lib/pwa-manager/venv` (pip install ., não-editável, pacotes `["pwm","adapter"]` + `force-include ui`), dados `~/.local/share/pwa-manager`, env `~/.config/pwa-manager/.env` chmod 0600.

## First-run web (onboarding)

Instalação virgem entrega o manager **sem nenhuma senha configurada**: abrir a UI no browser dispara `POST /api/setup/bootstrap` no mount (guard em `ui/app.js` → `auth.bootstrap()`).

| Situação (matriz S1–S9) | Bootstrap | Tela |
|---|---|---|
| Virgem (sem hash, sem cofre) | 200 `mode: onboarding` + sessão | `SetupView`: senha única (admin+master, pré-marcada) + medidor de força + aviso zero-knowledge + guia de backup; etapa "Restaurar backup" (multipart + cara-crachá de `salt_fp`) |
| Hash existe, cofre/sentinela ausentes | 200 `mode: admin_reset` | reset só do hash admin (não toca o cofre) → volta ao login |
| `.aes` sem vault/sentinela (backup parcial) | 409 `blocked` sem sessão | guia S5/S6 — **sem botão de continuar** |
| Config válida (instalação existente) | 401 | login normal (stateless — sem flash de UI) |

No caminho `onboarding`: `POST /setup/initialize` cria cofre + hash e devolve `crypto_params`; o cliente deriva a chave (PBKDF2) e confirma no unlock (`confirmed=true`, o único caminho que cria sentinela). **Janela aceita**: o DB nasce plaintext e só vira SQLCipher no primeiro unlock (migração F2.1 — `DatabaseLockedError`/403 até lá é esperado em rotas DB-dependent pré-unlock).

Pre-hooks em máquina virgem: `recovery --full-scan --strict` sai honesto (`db_ok: null`, exit 0) e `db verify-integrity` **adia o first-run** (DB ausente sem cofre → exit 0 "First-run pending"; DB ausente **com** cofre → exit 1, estado suspeito) — o adapter cria o DB plaintext no boot via `initialize_db()`.

## Variáveis de ambiente

Lidas em `pwm/config.py` (raiz de dados) e `pwm/external.py` (stores host). `.env` sob `extra="forbid"`:

| Variável | Escopo | Valor padrão |
|---|---|---|
| `PWM_DATA_DIR` | raiz do DATA_DIR | `<repo>/data` (dev) / `~/.local/share/pwa-manager` (prod) |
| `PWM_PROFILES_DIR` | namespace `data/profiles` | `DATA_DIR/profiles` |
| `PWM_BACKUP_DIR` | backups | `DATA_DIR/backups` |
| `PWM_DB_PATH` | banco | `DATA_DIR/persona_manager.db` |
| `PWM_ENV_FILE` | arquivo de settings | `<BASE_DIR>/.env` |
| `PWM_VAULT_PATH` | vault.json | `DATA_DIR/vault.json` |
| `PWM_SENTINEL_PATH` | sentinela | `DATA_DIR/key-sentinel.aes` |
| `PWM_REAL_ARCHIVE_DIR` | `.aes` de perfis reais | `DATA_DIR/real-profiles` |
| `PWM_LOG_LEVEL` | log padrão | `INFO` |
| `PWM_INIT_MASTER_PASSWORD` | fuga não interativa: senha mestre para `pwm init` (cofre novo) e para o gate `_ensure_db_key()` dos comandos DB | — (usada UMA vez; nunca logada) |
| `PWM_PORT` | porta do adapter | 8765 (installer sugere 1ª livre a partir de 8766) — **somente `Environment=`; `PWM_PORT` no `.env` derruba o boot** |
| `PWM_EXTERNAL_HOME` | raiz sandbox dos 4 stores do host | — (default: `Path.home()`) |
| `PWM_HOST_STORES` | escape de escrita privada | `1` no serviço |
| `PWM_REAL_PROFILES_DIR` / `PWM_FIREFOX_CONFIG` / `PWM_APPS_DIR` / `PWM_LIVE_CONFIG` / `PWM_TEMPLATE_DIR` | sobreposições finas | — |
| `PWM_SKIP_DEP_FIREFOXPWA` | fuga do deps-check (binário) | — |

`Settings` (.env): `admin_password_hash`, `pbkdf2_iterations=600000`, `aes_key_size=32`, `session_ttl_seconds=900`; qualquer campo extra → crash de boot.

## Logging

`pwm/logging_config.py`: stderr + arquivo rotativo `DATA_DIR/pwm.log` (3×1 MB); `uvicorn.access` e spam de `cryptography` silenciados para WARNING; idempotente (force=True); logger `pwm.<name>`.

## Constantes de operação

| Constante | Valor | Onde |
|---|---|---|
| TTL de sessão / cookie | 900 s (15 min) | `Settings.session_ttl_seconds`, cookie `pwm_session` |
| PBKDF2 | 600.000 iter, SHA-256, 32 B | `vault.py` / `crypto.py` |
| Custos de verificação | ~0,05 s/cifração (1000 hashes cached), ~0,35 s prova de sentinela | `vault.py` |
| Polling `/status` externo | 2,5 s | UI `startExternalPolling` |
| Polling install-status | 2 s, timeout 300 s | UI `pollInstallStatus` |
| Heartbeat SSE | 0,5 s | `adapter/routes/actions.py` |
| Deadline do lock no shutdown | 25 s | `adapter/main.py` |
| Deadline `pwm lock --timeout` | configurável; perfis restantes = `skipped` | `pwm/cli.py` |
| Cooldown UI "Forçar fechar" | 3 s | `PendingActions.js` |
| Cooldown toasts | ttl 6.000 ms | `dashboard.js` |
| Histórico de addon-state | 20 transições | `addons.py` |
| Cache de varredura de perfis | 2 s TTL | `profiles_io.py` |
| Watcher config viva | 3 s | `adapter/routes/system.py` |
| Selo dos metadados (v3) | incondicional no lock SSE / shutdown / `pwm lock`; CLI: gate desela + atexit re-sela o conjunto deselado | `pwm/meta.py` |
| Chunk de streaming | 1 MiB; tag no fim; tail-buffer 16 B | `crypto.py` |
| Header PWM2 | 33 B (`PWM2` v salt16 nonce12); size delta +49 B | `crypto.py` |
| Keep-alive do DB | busy_timeout 5000 ms | `db.py` |
| Log rotativo | 3 × 1 MB | `logging_config.py` |

## Smoke e gates

- `scripts/smoke-test.sh` — pós-instalação: serviço ativo, login 200, `GET /status` OK, banner sem erro.
- Gates de desenvolvimento: `pytest`, `ruff`, `mypy`, `node --check`, `bash -n` (scripts), `systemd-analyze verify` (unit).
- Validação destrutiva: `scripts/validate_phase1.sh` e `validate_phase2.sh` apagam `data/` e `.env` — gate `PWM_ALLOW_RESET=1`; **nunca em produção**.

## Operação de rotina

| Sintoma | Procedimento |
|---|---|
| Falha após atualização de código | `pwm db rebuild-from-snapshot data/config.last_valid.json`; payloads de perfis nunca estiveram no DB/snapshot — só em `.aes` |
| `deps-check` bloqueado | `Environment=PWM_SKIP_DEP_FIREFOXPWA=1` (env only) ou instalar firefoxpwa |
| Escrita bloqueada em store host (ES-D7) | `PWM_HOST_STORES=1` ou `PWM_EXTERNAL_HOME=%h` (env only; sobreposições finas não autorizam) |
| Lock travado em perfil em uso | `pwm lock --force`; perfis por deadline recuperáveis com sessão aberta via `pwm retry` |
| Sessão expirada (15 min) | modal → OK → re-login |
| Instalação virgem sem senha | abrir a UI → onboarding (`SetupView`); senha única criada no browser (zero-knowledge) |
| Trocar a senha mestra | UI: **Configuração → Trocar senhas** (wizard SSE, sessão invalidada no fim → re-login); CLI: `pwm vault change-master-password` |
| Loop de recovery | `pwm resolve --type <t> --id <i> --action <a>` por anomalia |
| Página em branco | refresh forçado; `scripts/validate_phase4.sh` (dev) |
| Login após reboot | Autostart XDG roda `pwm service enable` depois do mount do home; o serviço fica `active` |
| Boot antes do login | Impossível com home ecryptfs: código e dados só existem após o login; linger não resolve |
| Erro `extra fields not permitted` | variável estranha no `.env` — mover para `Environment=` |
| Erro `Read-only file system` | caminho fora do `ReadWritePaths` — revisar unit |
