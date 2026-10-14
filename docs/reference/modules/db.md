# pwm/db

- **@purpose** Persistência SQLite do manager em DUAS superfícies de driver (Fase 2/v2): **SQLCipher** como estado final (DB em repouso cifrado, `db_key` HKDF na RAM) e `sqlite3` stdlib como superfície de TRANSIÇÃO (plaintext legado pré-migração). Schema, migrações versionadas, estado de runtime e utilidades de integridade/backup.

## Constantes e exceção

### `SQLITE_MAGIC` / `SCHEMA_SQL` / `SCHEMA_VERSION` / `MIGRATIONS`

- **@purpose** `SQLITE_MAGIC` (`SQLite format 3\x00`): header de plaintext — teste barato que distingue plain de SQLCipher em disco. DDL/migrações: idênticos ao histórico.
- **@constraints** `SCHEMA_SQL`/`MIGRATIONS`: sem alteração semântica (schema v1+v2); a superfície de DRIVER é a única diferença.

### `class DatabaseLockedError(PermissionError)`

- **@purpose** DB em repouso CIPHER e sem `db_key` na RAM (pré-unlock) — R7 do mestre (`nada lê o DB pré-unlock`).
- **@contract** errors: herda `PermissionError`; superfície HTTP mapeia para 403 via handler global do adapter.

## Chave de páginas (`pwm-db`)

### `derive_db_key(vault_key: bytes) -> bytes`

- **@purpose** Subchave HKDF da vault key com `info=b"pwm-db"` e `length=settings.aes_key_size` — separação de domínio entre cifragem de perfis e do banco.

### `set_database_key(db_key) -> None` / `get_database_key() -> bytes | None` / `clear_database_key() -> None`

- **@purpose** Ciclo de vida da chave na RAM: sobrescreve no unlock (warm-up), lê nas aberturas cipher, apaga no lock/shutdown (`post_lock_cleanup`).
- **@contract** thread-safe (`RLock` interna); jamais persistida.

### `db_file_encrypted(path: Path | None = None) -> bool`

- **@purpose** True quando o arquivo em repouso NÃO começa com `SQLITE_MAGIC` (SQLCipher ou arquivo arbitrário); arquivo ausente/pequeno → False.

### `key_opens_database(db_key: bytes) -> bool`

- **@purpose** Prova binária de que a `db_key` candidata abre o DB em repouso (`SELECT count(*) FROM sqlite_master`).
- **@constraints** Uso: sentinela órfã (v1 D3 + Fase 2) — 0 `.aes` não torna a sentinela substituível se o DB restante está chaveado por outra chave.

## Funções

### `get_connection() -> Generator[Any, None, None]`

- **@purpose** Context manager de conexão — driver decidido pelo estado do DISCO.
- **@contract** cipher em disco: abre com `PRAGMA key = "x'<db_key.hex()>'"`, `row_factory = cipher3.Row` (Row do PRÓPRIO driver), `DatabaseLockedError` sem chave; arquivo AUSENTE com chave na RAM (init novo) nasce CIPHER direto; plaintext em disco: `sqlite3` stdlib, `row_factory = sqlite3.Row`, sem chave.
- **@sideEffects** `ensure_directories()` + PRAGMAs por conexão (`WAL`, `foreign_keys=ON`, `busy_timeout=5000`); fecha a conexão ao sair.
- **@constraints** `Row` NUNCA misturada entre drivers (construtor de cada um exige o próprio Cursor).

### `initialize_db()`

- **@purpose** Aplica migrações pendentes (idempotente, `PRAGMA user_version`).
- **@contract** DB cipher sem chave → `DatabaseLockedError` — o boot FS-mode trata como NO-OP e o warm-up reexecuta pós-unlock.

### `migrate_db_to_cipher(vault_key: bytes) -> bool`

- **@purpose** Cifra o DB em repouso (F2.1 do mestre): receita oficial SQLCipher — conexão no plaintext (sem key), ATTACH destino cifrado com `derive_db_key(vault_key)`, `sqlcipher_export('dest')`, `user_version` reposto manualmente (o export NÃO copia), sanity `quick_check` no destino, then replace atômico + limpeza dos laterais `-wal/-shm` do plaintext.
- **@contract** inputs: vault key (não a db_key); outputs: `True` só quando MIGROU de fato; já cifrado ou arquivo ausente → `False` (idempotente); errors: falhas de export/quick_check → plaintext intocado + tmp apagado + raise (próximo unlock reexecuta).
- **@sideEffects** Grava fase em `runtime_state["vault"]` (`mode: "db_migration"`; limpa no fim — a limpeza roda COM a chave em RAM: o arquivo já cipher exige). Pro tino: chamada pós-unlock (warm-up) sob `_migration_lock` (RLock).

### `get_runtime_state(key: str) -> dict | None` / `set_runtime_state(key, value)`

- **@purpose** Estado de runtime (JSON por key) — sem alteração semântica; agora pela superfície híbrida de conexão.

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

- **@purpose** Relatório de integridade: `PRAGMA quick_check`, `PRAGMA foreign_key_check` e versão de schema.
- **@contract** outputs: `dict` com `ok` (bool), `path`, `quick_check` (`"missing"` sem arquivo; **`"locked"`** quando cipher sem `db_key`, acompanhado de `db_ok: None` — FS-mode), `fk_violations`, `schema_version`; errors: nenhum — qualquer `DatabaseError` dos dois drivers devolve `ok=False` com o erro descritivo.
- **@constraints** `ok=True` somente com `quick_check == "ok"`, zero violações de FK e `1 <= schema_version <= SCHEMA_VERSION`. ExecStartPre não deve gerar threat-level: CLI mapeia `locked` → exit 0 "pós-unlock".

### `backup_db(dest: Path | None = None) -> Path`

- **@purpose** Cópia consistente do banco para `backups/` — SAÍDA CIPHER no estado final (F2.3).
- **@contract** DB cipher: `PRAGMA key` no main + `ATTACH dest KEY` com a MESMA `db_key` + `sqlcipher_export('backup')` → o arquivo de backup nasce cifrado e abre só com a mesma chave; `DatabaseLockedError` sem chave. DB plaintext (transição): API `sqlite backup` como historicamente.
- **@sideEffects** Cria diretório de backups (chmod `0o700`), dest `chmod 0o600`.
- **@constraints** Nome com carimbo UTC `%Y%m%d_%H%M%S` quando `dest` é None.
