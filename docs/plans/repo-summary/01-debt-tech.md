# Plano 1 — Dívida técnica pequena: i18n no produtor

Escopo: o único `shortcut:` do repositório (`pwm/progress.py`) e o
`Accept-Language` com `q=0` (`pwm/i18n.py`).

## Objetivo

Hoje `effective`/`session` emitem texto humano em inglês e `pwm/progress.py`
adivinha a chave de tradução por regex. Trocar por eventos estruturados
`{key, params}` emitidos pelos produtores. Com isso a tradução aplica i18n
direto e o comentário `shortcut:` deixa de existir.

## Mudanças

- `pwm/progress.py`: substituir tabelas de regex por `Progress(key, params)`
  (dataclass frozen) e `localize(event, lang) -> str`; `str` passa intacto
  (compatibilidade com marcador `apply_progress` antigo persistido no DB).
- `pwm/effective.py`: `apply_state`, `converge_state`, `_lock_all_locked`,
  `_start_apply_marker`, `_tick_apply_marker` e `_finish_apply_marker`
  emitem/guardam `message_key` + `params` (em vez de `message`).
- `pwm/session.py`: apenas as chamadas de `progress_cb` de `secure_lock`
  (código será removido no Plano 3; mantém o tipo coerente).
- `adapter/routes/actions.py`: `_progress_payload` recebe `Progress`; o
  payload SSE continua com `message_key`, `params` e `message` localizada.
- `adapter/routes/system.py` (`/status`): localiza marcador com
  `message_key`; marcador legado só com `message` é devolvido como está.
- `pwm/cli.py` (callback do `lock`): imprime `tr_map` da chave/params.
- `pwm/i18n.py`: `resolve_lang` ignora entradas com `q <= 0`.

## Testes

- `tests/test_i18n_backend.py`: `resolve_lang("pt-BR;q=0") == "en-US"`,
  `_progress_payload` com `Progress`, marcador legado.
- Ajustar asserções de texto cru em `tests/test_cli_i18n.py`,
  `tests/test_effective_state_view.py`, `tests/test_converge.py`,
  `tests/test_pending.py`, `tests/test_session.py`.

## Pronto quando

`pytest` nos arquivos afetados, `ruff check .` e `node --check` passam;
`git grep 'shortcut:'` não encontra nada; payload SSE e `/status` continuam
com os mesmos campos.
