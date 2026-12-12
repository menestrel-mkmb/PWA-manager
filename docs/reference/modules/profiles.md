# pwm/profiles

- **@purpose** Editar `user.js` e limpar caches de cópias gerenciadas pelo manager sob `PROFILES_DIR` (`data/profiles/`), com backup e rollback por edição.

## Constantes

| Nome | Significado |
|---|---|
| `Operation` | alias de tipo: `dict[str, Any]` com `action` (`add`/`replace`/`remove`), `line` (índice 0-based) e `content` |
| `CACHE_DIRS` | subdiretórios de cache regeneráveis removidos por `clean_cache`: `cache2`, `startupCache`, `shader-cache` |

## Funções internas (contrato observado)

- Edição `_edit_at`: valida todas as operações antes de modificar (erro de índice aborta sem tocar o arquivo); aplica operações bottom-up (ordem decrescente de linha) para preservar índices; garante `content` terminando em `\n` em `add`/`replace`; usa leitura com `newline=""` + `splitlines(keepends=True)` para preservar os finais de linha exatos (`\r\n` sobrevive); rejeita o resultado se o total de `(` e `)` divergir (rollback); cria backup timestampado `user.js.YYYYmmdd_HHMMSS` em `.backups/` (mode 0700) antes de alterar arquivo existente e mantém só os últimos `USERJS_BACKUP_KEEP` (5), para o `.aes` do perfil não crescer sem limite; em falha desfaz a edição (arquivo original restaurado via backup, arquivo recém-criado pela edição é removido) e propaga `RuntimeError`.

### `edit_user_js(profile_id: str, operations: list[Operation]) -> Path`

- **@purpose** aplicar operações de edição em `data/profiles/<profile_id>/user.js`.
- **@contract** inputs: id do perfil gerenciado (namespace `data/profiles/`) e lista de operações; outputs: path do `user.js` editado; errors: `FileNotFoundError` quando o `user.js` do perfil não existe; `RuntimeError` (roll back aplicado) em qualquer falha de edição; `IndexError`/`SyntaxError` são empacotados em `RuntimeError` pelo rollback; sideEffects: backup timestampado em `.backups/`, escrita do arquivo.
- **@constraints** operações `remove` exigem índice dentro do arquivo; `add` insere apósla linha especificada (clamp no fim do arquivo); `replace` sobrescreve a linha exata.
- **@example**

```python
from pwm.profiles import edit_user_js
edit_user_js("<persona_id>", [
    {"action": "replace", "line": 2, "content": 'user_pref("xpinstall.whitelist.required", false);'},
])
```

### `set_pref(profile_id: str, key: str, value: str) -> Path`

- **@purpose** definir uma preferência `user_pref("key", value)` no `user.js` do perfil gerenciado, substituindo a linha existente ou adicionando ao fim.
- **@contract** inputs: id do perfil, nome da pref bruta, valor textual; outputs: path do `user.js` resultante; errors: `FileNotFoundError` quando o `user.js` não existe; `RuntimeError` em falha de edição (reuso de `edit_user_js`); sideEffects: backup + rollback idênticos a `edit_user_js`.
- **@constraints** matching de linha por prefixo `user_pref("<key>"` (primeira ocorrência); conversão de valor: `true`/`false` (case-insensitive) viram literais JS, inteiro parseável vira literal numérico, qualquer outro vira string com escaping JSON (`ensure_ascii=False`). `add` apenda após a última linha (ou índice 0 em arquivo vazio).
- **@example**

```python
from pwm.profiles import set_pref
set_pref("<persona_id>", "xpinstall.whitelist.required", "false")
```

### `clean_cache(profile_id: str) -> None`

- **@purpose** remover os caches regeneráveis do perfil gerenciado.
- **@contract** inputs: id do perfil; outputs: —; errors: —; sideEffects: `shutil.rmtree` de `cache2/`, `startupCache/` e `shader-cache/` sob `data/profiles/<profile_id>/` (erros de remoção ignorados; diretórios ausentes pulados).
- **@constraints** nunca toca em dados de perfil — apenas `CACHE_DIRS`.
