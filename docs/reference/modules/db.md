# pwm/db

- **@purpose** Persistência SQLite do manager: schema, migrações versionadas, estado de runtime (key/value em JSON) e utilidades de integridade/backup.

## Constantes exportadas

### `SCHEMA_SQL`

- **@purpose** DDL das tabelas base (`personas`, `sites`, `persona_sites`, `runtime_state`, `desktop_files`), aplicado como migração v1.
- **@contract** outputs: string SQL executável via `executescript`; usa `CREATE TABLE IF NOT EXISTS` em todas as tabelas.
- **@constraints** `sites.source` é limitado por CHECK aos valores `'manager' | 'external' | 'imported'`; `persona_sites` usa PRIMARY KEY composta `(persona_id, app_id)` com `ON DELETE CASCADE` nas duas FKs; `desktop_files.app_id` referencia `sites(app_id)`.

### `SCHEMA_VERSION`

- **@purpose** Versão máxima de schema suportada (inteiro).
- **@constraints** `verify_integrity` considera o schema válido apenas quando `1 <= versão <= SCHEMA_VERSION`.

### `MIGRATIONS`

- **@purpose** Lista de scripts SQL de migração, ordenados; a posição (1-based) de cada entrada é a versão de schema que ela produz.
- **@contract** outputs: `list[str]`; cada entrada é executável via `executescript` e contém a primeira DDL base (v1) e a v2 (tabela `scripts` + seeds `INSERT OR IGNORE`).
- **@constraints** As seeds usam `INSERT OR IGNORE`: apagadas pelo usuário, não retornam no boot, só num restore de DB anterior à v2. Entradas já aplicadas não devem ser editadas; novas migrações entram ao final.

## Funções

### `get_connection() -> Generator[sqlite3.Connection, None, None]`

- **@purpose** Fornece conexão SQLite configurada como context manager (`with get_connection() as conn`).
- **@contract** inputs: nada; outputs: `sqlite3.Connection` com `row_factory = sqlite3.Row` e `isolation_level=None` (autocommit), aberto sobre o caminho de DB do config; errors: nenhuma tipada — erros do sqlite3 propagam.
- **@sideEffects** Cria os diretórios de dados (via `ensure_directories`) e aplica PRAGMAs por conexão: `journal_mode=WAL`, `foreign_keys=ON`, `busy_timeout=5000`. Fecha a conexão ao sair do contexto.
- **@constraints** Os PRAGMAs são re-aplicados em toda abertura (são por conexão, não por arquivo).

### `initialize_db()`

- **@purpose** Põe o schema em dia, aplicando em ordem cada migração pendente e gravando `PRAGMA user_version` com o número da versão aplicada.
- **@contract** inputs: nada; outputs: `None`; errors: erros SQL do sqlite3 propagam.
- **@sideEffects** Cria/altera o arquivo de DB e cria os diretórios de dados.
- **@constraints** Idempotente: migrações com versão `<= user_version` são puladas.

### `get_runtime_state(key: str) -> dict | None`

- **@purpose** Lê um registro da tabela `runtime_state` e o desserializa de JSON.
- **@contract** inputs: chave única da linha; outputs: `dict` armazenado, ou `None` se a chave não existir; errors: erros do sqlite3 e de desserialização JSON (`json.JSONDecodeError`) propagam sem envoltório.

### `set_runtime_state(key: str, value: dict)`

- **@purpose** Insere ou substitui (upsert) um registro `runtime_state` na tabela.
- **@contract** inputs: chave; objeto serializável a JSON (seriado com `json.dumps` na escrita); outputs: `None`; errors: erros do sqlite3 propagam.
- **@sideEffects** Escrita em banco, imediata (autocommit da conexão).

### `managed_persona_ids() -> set[str]`

- **@purpose** Lista os IDs de todas as personas registradas — o namespace cujo armazenamento cifrado vive em `data/profiles/<id>.aes`.
- **@contract** inputs: nada; outputs: conjunto de `str` com os `id` da tabela `personas`.

### `managed_profile_ids() -> set[str]`

- **@purpose** Lista os IDs de profile reais do firefoxpwa referenciados pelos sites — o namespace de `~/.local/share/firefoxpwa/profiles/<profile_id>/`.
- **@contract** inputs: nada; outputs: conjunto de `str` de `sites.profile_id`, distintos, não-nulos e distintos de string vazia.

### `verify_integrity() -> dict`

- **@purpose** Roda um relatório de integridade do banco: `PRAGMA quick_check`, `PRAGMA foreign_key_check` e versão de schema.
- **@contract** inputs: nada; outputs: `dict` com as chaves `ok` (bool), `path` (caminho de DB), `quick_check` (texto do PRAGMA — `"missing"` se o arquivo não existe ou tem tamanho 0), `fk_violations` (int; `-1` em caso de não-consulta) e `schema_version` (int, presente quando a consulta foi possível); errors: nenhum — `sqlite3.DatabaseError` é capturado e devolvido como relatório com `ok=False` e `quick_check` descrevendo o erro.
- **@constraints** O relatório `ok=True` somente com `quick_check == "ok"`, zero violações de FK e `1 <= schema_version <= SCHEMA_VERSION`.

### `backup_db(dest: Path | None = None) -> Path`

- **@purpose** Copia o banco por inteiro usando a API de backup do SQLite — consistente mesmo com o banco em uso.
- **@contract** inputs: caminho de destino; outputs: caminho efetivamente gravado; errors: erros `sqlite3`/`OSError` propagam.
- **@sideEffects** Cria o diretório de backups (chmod `0o700`), grava o arquivo de backup com a cópia integral e aplica chmod `0o600` em cima do resultado.
- **@constraints** O nome de arquivo quando `dest` for `None` é gerado com carimbo UTC `%Y%m%d_%H%M%S`; o arquivo de saída é uma cópia em claro do banco (metadados incluídos), por isso fica com permissão restrita ao dono.
