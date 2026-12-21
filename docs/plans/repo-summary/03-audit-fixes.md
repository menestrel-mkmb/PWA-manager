# Plano 3 — Correções da auditoria

Ordem por risco; cada fase fecha um bloco de testes do Plano 2.

## Fase A — dados, sessão e escrita segura

- A1 (#1) `pwm/oplock.py`: profundidade por thread (`threading.local`); só
  adquire/libera o `flock` na transição 0→1 / 1→0.
- A2 (#2) `adapter/routes/actions.py`: mover lock + pós-lock (`meta.seal_all`,
  `store.wipe`, `post_lock_cleanup`) para uma função do executor com
  `finally`; gerador SSE só lê a fila.
- A3 (#5) `pwm/profiles.py`: checar parênteses só fora de strings.
- A4 (#6) `pwm/config.py`: gravação atômica única que preserva linhas
  diferentes de `ADMIN_PASSWORD_HASH` (`overwrite` e `restore` reusam).
- A5 (#14) `pwm/addons.py`: validar `to` do rollback e caminhos do manifest
  em `restore_backup` contra traversal.
- A6 (#13) `scripts/smoke-test.sh` e `scripts/install-service.sh`: JSON por
  `python json.dumps` e `--data-binary @-`; nenhum segredo em argv.

## Fase B — personas, sync e recuperação

- B1 (#3) `adapter/routes/personas.py`: criar `PROFILES_DIR/<id>` em
  `create_persona`.
- B2 (#4) rota `delete_persona` marca `_request_reconcile()`; UI
  `deletePersona` chama `runApply`.
- B3 (#10) `pwm/recovery.py`: `manifest_path()` em
  `DATA_DIR/recovery-manifest.json`, gravação atômica 0600; atualizar
  conftest e docs de referência.

## Fase C — concorrência, event loop e código morto

- C1 (#7) rotas `/status`, `/effective/state`, `/sites`, `/personas`:
  trabalho síncrono via `asyncio.to_thread`.
- C2 (#15) `pwm/maintenance.py`: cancelamento em arquivo próprio
  (`.maintenance-cancel`) com `operation_id`; nunca reescrever o fd do lock.
- C3 (#8 e #11): remover `secure_lock`, `restore_profiles` e helpers só-teste
  de `session.py` (mover o necessário para `tests/`); remover
  `desktop_path`, `reset_for_tests`, `list_profiles_cli`,
  `clear_scanner_cache`, `tr_for_request`, `DEFAULT_LOCALE`,
  `JSON_AES_SUFFIX`, `xpi_cache_path`, `warmup_pending`, `encode_clone`,
  `available_languages` (ou manter só se virar API real); apagar
  `scripts/validate_phase*.sh`, `scripts/benchmark_phase5.py` e `cmds.txt`.
- C4 (#9): anotações para `mypy pwm adapter` voltar a passar.

## Fase D — fechamento

- `pytest -q`, `ruff check .`, `mypy pwm adapter`, `node --check` dos dois
  `app.js`.
- Executar `docs/plans/ponytail-audit/repro-manual.md` no demo (M1–M6).
- Confirmar `git grep 'shortcut:'` vazio e registrar o resultado.
