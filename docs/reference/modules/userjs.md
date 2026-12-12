# pwm/userjs

- **@purpose** `user.js` declarativo (aba Scripts): parsing, cálculo de status, edição em lote com rollback e detecção de conflitos entre ocorrências da mesma chave.

A fonte da verdade é o arquivo no disco (D4 de docs/scripts-tab.md): o status é derivado da leitura e toda mutação é idempotente — aplicar duas vezes produz os mesmos bytes e remover chave ausente é no-op. A mutação roda sob `profile_ops()` (F11-D1) para não colidir com pack/unpack de lock/apply no mesmo perfil.

## Constantes

### `STATUS_APPLIED` / `STATUS_MISSING` / `STATUS_DIVERGENT` / `STATUS_NO_FILE`

- **@purpose** Estados possíveis de um conjunto de prefs num `user.js`: `"applied"`, `"missing"`, `"divergent"` e `"no_file"`.
- **@contract** outputs: strings literais usadas como valores de status por `pwm.scripts` e pela UI.

## Funções

### `render_pref_value(value: Any) -> str`

- **@purpose** Produz o literal JS de um valor de pref aceito pelo CRUD (bool | int | str).
- **@contract** outputs: `true`/`false` para booleano, dígitos para inteiro, string JSON com `ensure_ascii=False` para texto; errors: `TypeError` — tipo não suportado.
- **@constraints** `bool` nunca é serializado como número (checagem de tipo exata).

### `parse_prefs(path: Path) -> dict[str, Any]`

- **@purpose** Lê o `user.js` e devolve `key -> valor` Python.
- **@contract** outputs: dicionário vazio se o arquivo não existe; valores do subconjunto `bool | int | float | str | None`; linhas fora do formato `user_pref("chave", valor);` são ignoradas.
- **@constraints** Última ocorrência vence (semântica do Firefox); literal não parseável vira objeto interno não-igualável a nada (só ocorre com `user.js` corrompido).

### `status_prefs(path: Path, prefs: Mapping[str, Any]) -> str`

- **@purpose** Status de um conjunto de prefs num arquivo.
- **@contract** outputs: `STATUS_NO_FILE` com arquivo inexistente (aplicar cria o arquivo); `STATUS_MISSING` com alguma chave ausente; `STATUS_DIVERGENT` com todas as chaves presentes e alguma com valor diferente; `STATUS_APPLIED` quando todas estão com o valor esperado.
- **@constraints** Igualdade é tipada: `true` nunca é igual a `1` (Python diz que sim); pref com valor de outro tipo produz `divergent`, não `missing`.

### `find_conflicts(path: Path) -> list[dict]`

- **@purpose** Encontra TODAS as chaves com ocorrências de valores divergentes (B1 do v2) — a contradição que `status_prefs` não vê, porque só observa a última ocorrência.
- **@contract** inputs: caminho do `user.js`; outputs: `[{key, occurrences: [{line, raw}]}]` para cada chave com mais de um valor distinto — lista vazia equivale a limpo, inclusive com arquivo inexistente; errors: nenhum tipado.
- **@constraints** Duplicata com valor igual não é conflito (redundante, não contraditório); números de linha são 1-based.

### `set_prefs(path: Path, prefs: Mapping[str, Any]) -> bool`

- **@purpose** Upsert de N prefs numa única escrita, com um backup e rollback.
- **@contract** inputs: mapa de prefs a garantir; outputs: `True` se o arquivo mudou; `False` quando já estava aplicado (idempotência — não gera backup nem toca nos bytes); errors: `TypeError` — valor fora do subconjunto, validado ANTES de qualquer IO.
- **@sideEffects** Reescreve o `user.js` alvo via `_edit_at` (com criação do arquivo), sob `profile_ops()`.
- **@constraints** Chave presente substitui a ÚLTIMA ocorrência (é ela que o Firefox respeita); chave ausente é anexada ao fim num único op de append; EOL do arquivo é preservado (linha em arquivo CRLF não nasce com LF); última linha sem quebra é normalizada antes do append; mapa vazio é no-op imediato.

### `remove_prefs(path: Path, keys: set[str] | list[str]) -> bool`

- **@purpose** Remove TODAS as linhas das chaves indicadas.
- **@contract** outputs: `True` quando houve remoção; `False` com arquivo inexistente ou conjunto vazio (no-op); errors: nenhum tipado.
- **@sideEffects** Edições no `user.js` via `_edit_at`, sob `profile_ops()`.
- **@constraints** Bottom-up: todas as ocorrências da chave são removidas (não só a última); índices decrescentes mantêm os demais referidos válidos; chave ausente = no-op.
