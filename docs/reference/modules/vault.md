# pwm/vault

- **@purpose** Cofre portátil de derivação: `vault.json` guarda somente KDF/salt (não é segredo) e permite rederivar a chave mestra em outra máquina a partir da senha + arquivos `.aes`; inclui sentinel de verificação da chave, guarda de correspondência de chave (prova de abertura) e export/import de bundle de resgate.

## Constantes e mensagens exportadas

### `VAULT_VERSION` / `SALT_SIZE` / `DEFAULT_ITERATIONS`

- **@purpose** Parâmetros do formato do cofre: versão do schema do vault.json, tamanho do salt (16 bytes) e iterações PBKDF2 padrão quando o vault.json não declara o campo.
- **@constraints** `vault.json` tem `version`, `kdf` (`PBKDF2-SHA256`), `iterations`, `salt_b64` (base64 do salt), `created_at` (ISO UTC) e, quando migrado de DB, `migrated_from`.

### `ARCHIVE_KEY_MISMATCH` / `SENTINEL_MISMATCH`

- **@purpose** Mensagens de erro (pt-BR) carregadas por `VaultKeyMismatch` quando a guarda de chave falha — uma por contexto: cofre de arquivos vs sentinel.
- **@constraints** São mensagens de usuário, não chaves internas; voltam por cima da exceção, que entra em 409 na rota de resolução de anomalias.

### `class VaultKeyMismatch(PermissionError)`

- **@purpose** Exceção levantada por `assert_key_matches_archives` quando a chave fornecida não corresponde ao cofre existente (arquivos `.aes` ou sentinel).
- **@contract** errors: herda de `PermissionError`; a mensagem carregada segue a causa — `ARCHIVE_KEY_MISMATCH` quando a prova contra arquivos falha, `SENTINEL_MISMATCH` quando a prova contra o sentinel falha.
- **@constraints** Herdar de `PermissionError` é contrato com os adaptadores (a rota de recovery já o converte em 409).

## Funções

### `load_vault() -> dict | None`

- **@purpose** Lê o vault.json existente.
- **@contract** inputs: nada; outputs: `dict` do cofre, ou `None` se o arquivo não existe ou falha na leitura/parse (JSON ilegível, OSError) — neste segundo caso registra o problema em log.
- **@constraints** Nunca lança por arquivo persistido corrompido — absolutamente devolve `None` (o chamador decide criar/migrar).

### `load_or_create_vault() -> dict`

- **@purpose** Garante que há um cofre: retorna o existente; senão promove o salt de `runtime_state.crypto_salt` (instalações que guardavam o salt no DB) para o vault.json; senão cria um com salt aleatório.
- **@contract** inputs: nada; outputs: `dict` do cofre em uma das três formas; errors: erros de IO criando o arquivo propagam.
- **@sideEffects** Pode escrever `vault.json` (atomicamente via `.tmp` + `replace`, `chmod 0o600`) e criar o diretório pai; no caso de migração, lê `runtime_state.crypto_salt` do DB para recuperar o salt em uso.
- **@constraints** Nunca regenera salt por cima de cofre existente válido — a rederivação da chave mestra depende da estabilidade do salt. A migração preserva o salt de origem (senão invalida a chave já derivada).

### `get_vault_salt() -> bytes`

- **@purpose** Expõe o salt estável e portátil do cofre (`load_or_create_vault()["salt_b64"]` decodificado de base64).
- **@contract** inputs: nada; outputs: `bytes` do salt; errors: erros de leitura/escrita de `load_or_create_vault` propagam.
- **@constraints** O salt sobrevive à formatação da máquina quando o cofre é exportado junto do bundle de resgate.

### `get_vault_iterations() -> int`

- **@purpose** Número de iterações PBKDF2 declarado no cofre (fallback para `DEFAULT_ITERATIONS`).
- **@contract** inputs: nada; outputs: `int`; errors: os de `load_or_create_vault` propagam.

### `derive_vault_key(master_password: bytes) -> bytes`

- **@purpose** Rederiva a chave da sessão de forma determinística: senha + salt + iterações lidos do vault.json.
- **@contract** inputs: senha mestra em `bytes`; outputs: chave simétrica em `bytes` (material que cifra os perfis); errors: os de `load_or_create_vault` e de derivação PBKDF2.
- **@constraints** A chave nunca é persistida — o vault.json só guarda o material público de derivação; a chave resultante é a mesma sempre que a senha e o vault.json não mudarem.

### `sentinel_exists() -> bool`

- **@purpose** Indica se existe o arquivo sentinel da chave (`key-sentinel.aes`).
- **@contract** outputs: `bool`.

### `create_sentinel(vault_key: bytes) -> None`

- **@purpose** Escreve o sentinel: um ciphertext minúsculo do plaintext fixo da aplicação, cifrado com a vault key.
- **@contract** inputs: chave da sessão; outputs: `None`; errors: os de `encrypt_profile` (OSError) propagam.
- **@sideEffects** Cria diretório pai e o arquivo sentinel (`chmod 0o600` indireto via `encrypt_profile`).
- **@constraints** Serve como canário de verificação da chave sem nunca guardar a senha; o plaintext cifrado é fixo da aplicação.

### `verify_sentinel(vault_key: bytes) -> bool`

- **@purpose** Verifica se a chave fornecida abre o sentinel.
- **@contract** inputs: chave da sessão; outputs: `bool` (`True` só se o sentinel existe e o plaintext decifrado bate com o esperado); errors: nenhum — qualquer exceção (`PermissionError`, `ValueError`, file missing) devolve `False`.
- **@constraints** Pergunta binária: verdadeiro se a chave corresponde à última confirmada — não prova que a chave abre os arquivos `.aes` reais.

### `invalidate_sentinel() -> None`

- **@purpose** Apaga o sentinel se ele existir.
- **@contract** outputs: `None`; errors: nenhum — `OSError` na remoção é capturado e logado como warning.
- **@sideEffects** Remove o arquivo do sentinel do disco (`unlink(missing_ok=True)`).
- **@constraints** Sempre executado após import de bundle: a chave do cofre pode ter mudado junto com o vault.json importado, e o sentinel vigente deixa de ser referência válida.

### `archived_profiles() -> list[Path]`

- **@purpose** Lista todos os `.aes` dos dois namespaces de arquivo (profiles reais do firefoxpwa + cópias do manager), do menor para o maior.
- **@contract** inputs: nada; outputs: `list[Path]` ordenada por tamanho de arquivo crescente; errors: nenhum — diretório inexistente é ignorado silenciosamente.
- **@constraints** A ordem por tamanho é requisito de `key_opens_any_archive` (provar a chave com o menor custo de PBKDF2 primeiro).

### `key_opens_any_archive(vault_key: bytes, paths: list[Path], *, limit: int = 3) -> bool`

- **@purpose** Responde binariamente: a chave abre ao menos um dos arquivos `.aes`?
- **@contract** inputs: chave, lista de caminhos (idealmente ordenada por tamanho), limite de arquivos a provar; outputs: `bool` — `True` ao primeiro arquivo que decifra sem erro, `False` se nenhum dos primeiros `limit` abrir; errors: nenhum — qualquer exceção (`PermissionError` de senha, `ValueError` de header) conta como "não abriu" e tenta o próximo.
- **@constraints** Com `paths` ordenado por tamanho, `limit` só afeta o custo do caminho de rejeição (a falha custa `limit` derivações PBKDF2); `True` exige sucesso real de decifração.

### `assert_key_matches_archives(vault_key: bytes) -> None`

- **@purpose** Guarda de consistência: assegura que a chave corresponde ao cofre existente antes de qualquer cifragem em lote — nunca deixar um vault com duas chaves.
- **@contract** inputs: chave da sessão; outputs: `None` quando a prova passa; errors: `VaultKeyMismatch` (com `ARCHIVE_KEY_MISMATCH` ou `SENTINEL_MISMATCH` conforme o caso) quando falha.
- **@constraints** Existem três cenários mutuamente exclusivos: há `.aes` → a chave precisa abrir ao menos um (via `key_opens_any_archive`); sem `.aes` mas com sentinel → precisa ser a chave do sentinel (com zero arquivos, ele é a única referência já confirmada); sem nenhum dos dois → instalação limpa, qualquer chave é válida. A prova é cara (PBKDF2 + leitura), executa apenas em confirmação de unlock e início de cifragem em lote.

### `export_bundle(dest: Path, profiles_dir: Path | None = None, real_archive_dir: Path | None = None) -> Path`

- **@purpose** Empacota num único `.tar.gz` de resgate os perfis dos dois namespaces, o vault.json, a lista de scripts declarativos, os envelopes de add-on capturados e um README com instruções de importação.
- **@contract** inputs: caminho de saída; overrides opcionais dos diretórios de perfis/cópias (por padrão, da configuração global); outputs: `Path` do arquivo gravado; errors: `OSError` na escrita propagam.
- **@sideEffects** Cria diretório pai, escreve `dest.<suffix>.tmp` e promove por `replace` com `chmod 0o600`; internamente garante que o vault.json existe (pode criá-lo), lê scripts do DB via `export_scripts` e envelopes de add-on de `data/addon-envelopes/*.json` (válidos em JSON).
- **@constraints** Os membros do bundle são `profiles/*`, `real-profiles/*`, `vault.json`, `scripts.json`, `addons/<nome>.json`, `README.txt`. Scripts e envelopes são best-effort: um problema neles é logado e pulado — o bundle nunca falha por causa deles. A senha mestra não entra no bundle em hipótese alguma.

### `import_bundle(src: Path, dest_dir: Path | None = None) -> None`

- **@purpose** Extrai um bundle de resgate para o DATA_DIR (perfis, vault.json) e aplica o `scripts.json` ao banco por merge; ao fim invalida o sentinel.
- **@contract** inputs: caminho do `.tar.gz` de origem; `dest_dir` (default: `DATA_DIR` da configuração); outputs: `None`; errors: erros de leitura do tar / IO propagam; membro fora do destino levanta `ValueError` via `safe_extractall`.
- **@sideEffects** Escreve arquivos no `dest_dir` (perfis, vault.json, addons), importa scripts (merge por id, best-effort — erro neles é logado como warning e o resto segue) e remove o sentinel (`invalidate_sentinel`) porque a chave do cofre pode ter mudado.
- **@constraints** `scripts.json` é lido do tar antes de qualquer extração e nunca é escrito no disco de `DATA_DIR` (skip via `safe_extractall`); a ausência dele é tratada como `None` silencioso (o import segue sem scripts).

### `safe_extractall(tar: tarfile.TarFile, dest_dir: Path, skip: set[str] | None = None) -> None`

- **@purpose** Extração segura de um tar sem path traversal: rejeita membros absolutos ou que escapem de `dest_dir` via `..`.
- **@contract** inputs: objeto tar aberto, destino, membros a pular; outputs: `None`; errors: `ValueError` (`Membro fora do destino: <name>`) quando algum membro resolve fora de `dest_dir`; erros de extração do tarfile propagam.
- **@constraints** A conferência é por membro (`resolve` + checagem de `dest_root not in target.parents`), antes de qualquer escrita; membros em `skip` são filtrados e não tocam o disco; usa o filtro `data` do tarfile na extração final.
