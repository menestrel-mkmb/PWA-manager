# CLI — `pwm`

Entrada: `pwm = "pwm.cli:main"` (Typer, `pyproject.toml`). Convenções: saída rica via `rich`; mutação de perfil sob `profile_ops()`; erros de domínio → exit 1.

**Gate do banco cifrado (Fase 2/v2 + selo v3/D10)**: `pwm init` (instalação nova) pede a **senha mestra** e o DB nasce CIPHER; os 29 comandos DB-dependent passam pelo `_ensure_db_key()` — fontes da chave: `PWM_INIT_MASTER_PASSWORD` (não interativo, autoload silencioso), prompt (TTY) ou queda honesta sem chave (boot/FS-mode; o comando decide o comportamento). O gate deriva em modo **somente-leitura do vault** (nunca recria `vault.json`). Com a chave carregada e provada, o gate **desela o inventário de metadados** (`meta.unseal_all`) e registra `atexit` o **re-selo do conjunto que deselou** (I7: o CLI devolve o disco ao estado de selo encontrado; plaintext na entrada = sessão ativa do adapter = o CLI não toca no selo). `change-master-password` chama o gate com `seal=False` (D9: quem desela/re-sela é o próprio `run_password_switch`, com as chaves antiga e nova).

## Comandos raiz

| Comando | Assinatura (resumo) | Efeito |
|---|---|---|
| `pwm init` | — | valida estado cripto antes de alterar: `.aes` existentes com `vault.json`/sentinela incompletos → **exit 1 absoluto** ("começar do zero" = parar serviço, remover `DATA_DIR`, re-init); estado completo → aviso de restauração; instalação NOVA (sem vault, sem `.aes`): senha mestra (prompt ou `PWM_INIT_MASTER_PASSWORD`) → cria `vault.json` + **DB já cifrado**; gera hash bcrypt da senha admin em `.env` chmod 600 apenas se ausente |
| `pwm crypto-test` | — | autoteste de criptografia |
| `pwm deps-check` | — | valida host stores autorizados e `firefoxpwa` no PATH; exit 1 em bloqueio (não-binário faltante = warn) |
| `pwm service enable` | — | `daemon-reload` + enable em `default.target` + start; idempotente, sem sudo; recusa unit antiga em `graphical-session.target` (exit 1) e espelha o resumo em `journalctl --user -t pwa-service` |
| `pwm recovery` | `--full-scan --strict` | sem gate bloqueante (ExecStartPre): TTY pede senha (v3/D10: desela metadados e re-sela na saída); sem TTY segue sem chave e o manifesto sai **FS-mode** (`fs_mode: true`, `db_ok: null`, `config_ok: null` se o config vivo estiver selado, `requires_auth: true`, anomalies só de FS); `--strict` exit 1 apenas com veredicto real (corrupção comprovável: DB ilegível SEM cofre) |
| `pwm merge` | — | gera config do DB (`generate_config`) |
| `pwm sync` | — | run_sync leitura; relatório de anomalias |
| `pwm lock` | `--force`, `--timeout` | reusa a vault key do gate quando carregada (no prompt duplicado do DB cifrado); senha mestre via prompt → `lock_all` → **`meta.seal_all(key)`** (v3: metadados selados, estado "locked" idêntico ao da UI); exit 1 se `failed`; pendências → `pwm retry` |
| `pwm resolve` | `--type --id --action [--target]` | despacha resolução de anomalia; mesma matriz de POST `/recovery/resolve` |
| `pwm restore` | `[id] \| --all` | prompt senha mestre → `restore_all`/`restore_many` |
| `pwm pending` | — | lista `pending_lock` |
| `pwm retry` | `--force` | reaplica pendências (`retry_pending`) |
| `pwm kill` | `<target> --force` | app_id→profile_id via `sites`; `terminate_profile`; depois `retry_pending` |

## `pwm db`

| Comando | Efeito |
|---|---|
| `verify-integrity` | `{ok, quick_check, fk_violations, schema_version}`; DB cipher sem chave (ExecStartPre, FS-mode) → `quick_check: "locked"` + `db_ok: null` → **exit 0** com aviso (verificação completa roda pós-unlock); corrupção sem cofre → exit 1 |
| `backup` | `backups/persona_manager.<ts>.db` chmod 600 — DB cipher: saída **cifrada** com a mesma `db_key` (ATTACH + `sqlcipher_export`); plaintext de transição sai plaintext |
| `rebuild-from-snapshot <path>` | reconstrói personas/sites/junções a partir de snapshot JSON (`source='imported'`) |

## `pwm profile`

| Comando | Efeito |
|---|---|
| `edit <profile_id> --set k=v…` | `set_pref` no `user.js` do perfil real — backup timestampado + rollback |

## `pwm desktop`

| Comando | Efeito |
|---|---|
| `toggle <app_id> [--hide]` | `toggle_visibility` — renomeio `.desktop`↔`.deskcrypt` + upsert `desktop_files` + `update-desktop-database` |
| `doctor [--json]` | Diagnóstico read-only da colisão de `StartupWMClass` que agrupa PWAs no ícone do browser (KDE Plasma 6.8) |
| `fix-kde [--dry-run] [--restore] [--no-rebuild]` | Cria override em `~/.local/share/applications` sem `StartupWMClass` (backup `.pwm.bak` quando reescreve arquivo do usuário) + `kbuildsycoca6`; `--restore` desfaz |

**KDE Plasma 6.8:** ao resolver uma janela, o Plasma compara `resourceName` com `StartupWMClass` antes de `desktopFileName`/app_id. Como o runtime do firefoxpwa herda o `RemotingName` do navegador (`librewolf`, `firefox`), todas as janelas `FFPWA-*` casam com o launcher do navegador instalado pelo sistema. `doctor` detecta a colisão; `fix-kde` sombreia o `.desktop` do sistema no diretório do usuário com o mesmo nome e sem essa chave. Os launchers `FFPWA-*` nunca são alterados.

## `pwm catalog`

| Comando | Efeito |
|---|---|
| `status` | `catalog_drift` / sites suspensos |
| `restore` | `restore_catalog` a partir do `config.json.pwm.bak` |

## `pwm script`

| Comando | Efeito |
|---|---|
| `list` | id, título, nº de prefs (A→Z) |
| `show <id>` | JSON do script + contagem por status + template |
| `create <title> --description --pref k=v…` | `ScriptError` → exit 1; id `token_hex(6)` |
| `delete <id>` | remoção |
| `apply <id> [--targets…] [--template]` | `_mutate` → `{applied, skipped, failed, template}`; exit 1 se `failed` |
| `remove <id> [--targets…] [--template]` | idem |
| `export [-o path]` | formato `pwm-scripts` v1; `-` = stdout |
| `import <file> [--replace]` | merge upsert por id; `--replace` remove não listados (exclusivo CLI) |
| `doctor [--profile]` | conflitos de pref (`find_conflicts`) em todos os perfis + template |

## `pwm persona`

| Comando | Efeito |
|---|---|
| `export [dest] [--with-profiles]` | envelope `pwm-personas` v1 (JSON puro, não sensível); `dest` default `personas.json`, `-` = stdout; `--with-profiles` = backup completo, com vínculos site→perfil (estado computado no FS) |
| `import <src> [--replace/--merge]` | merge upsert por id (default); `--replace` remove as personas não listadas (exclusivo CLI; as linhas sintéticas legadas `all`/`temp-new` não são personas reais e são ignoradas; sites nunca removidos); religa vínculos de perfil só quando o dado local é prova (dir → direto; `.aes` → `decrypt_check` com a chave do gate; sem chave → skip com aviso); `publish_config()` + `set_reconcile_pending` no sucesso |

## `pwm addon`

| Comando | Efeito |
|---|---|
| `export <addon_id> [--profile]` | envelope `pwm-addon-storage` v1 (estado `exported`/`exported (partial)`); persiste em `data/addon-envelopes/` |
| `import <file> --profile <id>` | backup bruto → upsert sqlite → verify → auto-rollback (estado `verified`/`failed`) |
| `rollback <addon_id> --profile <id> [--ts]` | restaura backup (`restore_backup`) |
| `verify <addon_id> --profile <id>` | `{"state": "verified", "keys": n}` |
| `status` | `status_rows()` — tabela de estados + histórico |

## `pwm backup`

| Comando | Efeito |
|---|---|
| `restore <capsule> --out <dir>` | restauração standalone de uma Cópia de Quarentena (`.tar.aes` + `.key`) só com a senha mestra (prompt ou `PWM_INIT_MASTER_PASSWORD`), sem DB/manager rodando; valida chave/DEK, extrai `manifest.json` + `payload/` para `--out`; erro de chave/formato → exit 1 |

## `pwm vault`

| Comando | Efeito |
|---|---|
| `export <dest> [--plaintext]` | gate (v3/D10) → desela para ler envelopes/scripts; **sem chave E metadado selado → exit 1 honesto** (o bundle sairia sem envelopes/scripts); tar.gz: `profiles/`, `real-profiles/`, `vault.json`, `manifest.json` (format/version/counts/salt_fp/sentinel), `scripts.json`, `addons/*.json` (em claro — R1), `README.txt` (chmod 600, atômico). `--plaintext` recusa com qualquer `.aes` de perfis (exit 1); export padrão permite estado misto com contagem + aviso; re-selo do conjunto no fim do processo |
| `import <src> [--yes]` | gate ANTES da extração (v3/D12: unseal evita clobber D4; recusa honesta com metadado selado sem chave); lê manifest e reporta contagens; confirmação (prompt, ou `--yes`) quando `salt_fp` diverge do vault local — sobrescrito sobre `.aes` locais os deixam irrecuperáveis (e o re-selo do atexit é cancelado: plaintext fica para o lock seguinte, que já sela com a chave importada); extração segura; envelopes de `addons/` vão para `addon-envelopes/` (inventário do selo); upsert de scripts; `invalidate_sentinel()`; resumo `{aes_manager, aes_real}` |
| `change-master-password` | gate puro (`seal=False`, F6.5) + precondições rígidas: perfil(ns) em uso, reconciliação/pendências, sentinel ausente, **conflito de selo D4 não resolvido** (v3) → exit 1. Troca em fases retomáveis: decrypt (todos os `.aes` **de perfis e do selo**, com a chave antiga) → re-embrulho das Cópias de Quarentena (backup `.rewrap.bak` por sidecar) → rekey do SQLCipher → reconfirm (sentinela nova); falha/cancelamento antes do rekey restaura sentinela, cápsulas e `vault_state`. Estado da fase em `runtime_state["vault"]`; reexecutar retoma; **sem re-selo no atexit** (I7) |

## Códigos de saída

| Código | Condição |
|---|---|
| 0 | sucesso |
| 1 | falha de domínio: `deps-check` bloqueado, `verify-integrity` negativo, `failed` não vazio (lock/apply/import), script/addon ausente, recovery `--strict`, resolução inválida |
| 2 | erro de uso do Click/Typer (opção/argumento inválido) |

## Idioma (i18n)

O CLI fala `en-US` e `pt-BR` reutilizando `pwm/i18n.py` e os catálogos
`pwm/locales/*.json` (namespace `cli.*`). Help, opções, prompts, mensagens de
execução e erros de domínio (`PwmError.code`) são traduzidos.

Ordem de resolução:

1. `--lang <tag>` (opção global, antes do subcomando);
2. `PWM_LANG`;
3. `LANGUAGE`;
4. `LC_ALL`;
5. `LC_MESSAGES`;
6. `LANG`;
7. `en-US`.

Tags inválidas são ignoradas e a resolução continua na próxima fonte. `pt`,
`pt-BR` e variantes `pt_*` caem em `pt-BR`; `en*` cai em `en-US`.

`--lang` é pré-lido de `sys.argv` antes do Typer montar o help, então
`pwm --lang pt-BR --help` sai em português. Sem `--lang`, o help segue
`PWM_LANG`/`LANGUAGE`/`LC_*`/`LANG`. A opção não é aceita depois do
subcomando (`pwm sync --lang pt-BR` é erro de uso).

**Contratos de máquina não são traduzidos**: `console.print_json` e exports
(`script`, `persona`, `addon`, `catalog`, `recovery --full-scan`,
`db verify-integrity`, `desktop doctor --json`, retomadas do vault) mantêm
chaves, status, `reason`, `error` e `details` idênticos nos dois idiomas.
Diagnósticos crus (ids, detalhes de anomalia, erros por item) permanecem como
detalhe técnico. Confirmações continuam exigindo `RESTAURAR`/`DESCARTAR`.

Erros de uso gerados pelo Click/Typer permanecem em inglês e saem no stderr
com o prefixo `[DEPS] CLICK ERROR:`. Logs internos de `pwm/` e `adapter/`, o
texto de exceções e valores técnicos (`reason`, `details`, `hints`) são sempre
em inglês, independentes de `--lang`/`Accept-Language`, e não entram no
catálogo.
