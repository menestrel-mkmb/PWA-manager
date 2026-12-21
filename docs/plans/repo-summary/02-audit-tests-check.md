# Plano 2 — Testes que evidenciam a auditoria + roteiro manual

Cada teste falha pelo motivo do achado correspondente (numeração do audit).
`ruff` continua limpo; o vermelho fica em `pytest` (e `mypy`, que já falha
no achado 9). A Etapa 1 já cobre o achado 12 (`q=0`).

## Matriz de testes

| # | Teste | Falha hoje porque |
|---|---|---|
| 1 | `tests/test_oplock.py::test_nested_profile_ops_holds_interprocess_flock` | subprocesso adquire o `flock` com dois `profile_ops()` aninhados |
| 2 | `tests/test_lock_on_logout.py::test_lock_stream_disconnect_still_wipes_session` | fechar o gerador SSE antes do fim deixa a chave no store e não sela metadados |
| 3 | `tests/test_personas_api.py::test_create_persona_leaves_no_missing_profile_anomaly` | `POST /personas` gera `missing_profile` no sync/recovery |
| 4 | `tests/test_personas_api.py::test_delete_persona_marks_reconcile_pending` + `tests/test_ui_static.py::test_delete_persona_runs_apply` | delete não marca reconciliação nem chama `runApply` |
| 5 | `tests/test_userjs.py::test_set_prefs_string_with_unbalanced_parenthesis` e `::test_remove_prefs_ignores_parenthesis_inside_string` | checagem de parênteses conta dentro de strings |
| 6 | `tests/test_config.py::test_overwrite_admin_hash_preserves_other_env_keys` | `.env` perde outras chaves ao gravar hash admin |
| 7 | `tests/test_event_loop_io.py` (status, effective/state, sites, personas) | rota `async` faz DB/FS síncrono e bloqueia o loop |
| 8 | `tests/test_hygiene.py::test_dead_public_symbols_removed` | símbolos mortos/só-teste ainda existem |
| 9 | gate `mypy pwm adapter` (7 erros) | já vermelho |
| 10 | `tests/test_recovery.py::test_manifest_lives_under_data_dir_with_0600` | manifesto vai para `/tmp` 0644 |
| 11 | `tests/test_hygiene.py::test_legacy_phase_scripts_removed` | validadores de fase e `cmds.txt` ainda existem |
| 13 | `tests/test_hygiene.py::test_shell_scripts_do_not_pass_secrets_in_argv` | senha/chave vão em `curl -d` (argv) |
| 14 | `tests/test_addons.py::test_rollback_rejects_backup_ts_traversal` e `::test_restore_backup_rejects_manifest_path_escape` | `to`/`path` escapam da raiz |
| 15 | `tests/test_vault_v4.py::test_request_cancel_does_not_rewrite_lock_metadata` | cancel reescreve o arquivo do lock fora do mutex |

## Roteiro manual no navegador

Arquivo novo `docs/plans/ponytail-audit/repro-manual.md`, usando
`./demo/run.sh` (sandbox `.demo/`, porta 8766, senha `pwa-demo-2026`):

- M1 (#2): travar, fechar a aba durante o progresso, reabrir — bug loga
  direto no dashboard; corrigido pede login.
- M2 (#3): criar persona, recarregar e logar — bug cai em Recuperação com
  `missing_profile`; corrigido vai ao dashboard.
- M3 (#4): `all` desligada, persona ativa com site, apagar persona — bug não
  aplica (perfil segue descriptografado e launcher visível); corrigido aplica.
- M4 (#5): script com valor string `open ( paren` — bug falha com
  `Unbalanced parentheses`; corrigido fica `applied`.
- M5 (#6): adicionar `SESSION_TTL_SECONDS=300` ao `.env` do demo, trocar
  senha admin — bug apaga a linha; corrigido preserva.
- M6 (#10, terminal): rodar `pwm recovery` e conferir o manifesto em
  `DATA_DIR` 0600 (antes `/tmp` 0644).

## Pronto quando

`pytest -q` mostra as falhas novas esperadas; `ruff check .` segue limpo;
cada teste tem docstring citando o número do achado.
