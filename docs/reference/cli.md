# CLI — `pwm`

Entrada: `pwm = "pwm.cli:app"` (Typer, `pyproject.toml`). Convenções: saída rica via `rich`; mutação de perfil sob `profile_ops()`; erros de domínio → exit 1.

## Comandos raiz

| Comando | Assinatura (resumo) | Efeito |
|---|---|---|
| `pwm init` | — | cria diretórios+DB, gera hash bcrypt da senha admin grava em `.env` chmod 600 |
| `pwm crypto-test` | — | autoteste de criptografia |
| `pwm deps-check` | — | valida host stores autorizados e `firefoxpwa` no PATH; exit 1 em bloqueio (não-binário faltante = warn) |
| `pwm recovery` | `--full-scan --strict` | executa `run_sync`; grava `/tmp/pwm-recovery-manifest.json`; `--strict` exit 1 se `quick_check` falha |
| `pwm merge` | — | gera config do DB (`generate_config`) |
| `pwm sync` | — | run_sync leitura; relatório de anomalias |
| `pwm lock` | `--force`, `--timeout` | senha mestre via prompt → `lock_all`; exit 1 se `failed`; pendências → `pwm retry` |
| `pwm resolve` | `--type --id --action [--target]` | despacha resolução de anomalia; mesma matriz de POST `/recovery/resolve` |
| `pwm restore` | `[id] \| --all` | prompt senha mestre → `restore_all`/`restore_many` |
| `pwm pending` | — | lista `pending_lock` |
| `pwm retry` | `--force` | reaplica pendências (`retry_pending`) |
| `pwm kill` | `<target> --force` | app_id→profile_id via `sites`; `terminate_profile`; depois `retry_pending` |

## `pwm db`

| Comando | Efeito |
|---|---|
| `verify-integrity` | `{ok, quick_check, fk_violations, schema_version}`; exit 1 (gate de boot) |
| `backup` | `backups/persona_manager.<ts>.db` chmod 600 |
| `rebuild-from-snapshot <path>` | reconstrói personas/sites/junções a partir de snapshot JSON (`source='imported'`) |

## `pwm profile`

| Comando | Efeito |
|---|---|
| `edit <profile_id> --set k=v…` | `set_pref` no `user.js` do perfil real — backup timestampado + rollback |

## `pwm desktop`

| Comando | Efeito |
|---|---|
| `toggle <app_id> [--hide]` | `toggle_visibility` — renomeio `.desktop`↔`.deskcrypt` + upsert `desktop_files` + `update-desktop-database` |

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

## `pwm addon`

| Comando | Efeito |
|---|---|
| `export <addon_id> [--profile]` | envelope `pwm-addon-storage` v1 (estado `exported`/`exported (partial)`); persiste em `data/addon-envelopes/` |
| `import <file> --profile <id>` | backup bruto → upsert sqlite → verify → auto-rollback (estado `verified`/`failed`) |
| `rollback <addon_id> --profile <id> [--ts]` | restaura backup (`restore_backup`) |
| `verify <addon_id> --profile <id>` | `{"state": "verified", "keys": n}` |
| `status` | `status_rows()` — tabela de estados + histórico |

## `pwm vault`

| Comando | Efeito |
|---|---|
| `export <dest>` | tar.gz: `profiles/`, `real-profiles/`, `vault.json`, `scripts.json`, `addons/*.json`, `README.txt` (chmod 600, atômico) |
| `import <src>` | extração segura; upsert de scripts; `invalidate_sentinel()` |

## Códigos de saída

| Código | Condição |
|---|---|
| 0 | sucesso |
| 1 | falha de domínio: `deps-check` bloqueado, `verify-integrity` negativo, `failed` não vazio (lock/apply/import), script/addon ausente, recovery `--strict`, resolução inválida |
