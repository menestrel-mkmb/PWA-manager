# pwm/vault

- **@purpose** Cofre portátil de derivação: `vault.json` guarda somente KDF/salt (não é segredo) e permite rederivar a chave mestra em outra máquina a partir da senha + arquivos `.aes`; inclui sentinel de verificação da chave, guarda de correspondência de chave (prova de abertura) e export/import de bundle de resgate.

## Constantes e mensagens exportadas

### `VAULT_VERSION` / `SALT_SIZE` / `DEFAULT_ITERATIONS`

- **@purpose** Parâmetros do formato do cofre: versão do schema do vault.json, tamanho do salt (16 bytes) e iterações PBKDF2 padrão quando o vault.json não declara o campo.
- **@constraints** `vault.json` tem `version`, `kdf` (`PBKDF2-SHA256`), `iterations`, `salt_b64` (base64 do salt), `created_at` (ISO UTC) e, quando migrado de DB, `migrated_from`.

### `BUNDLE_FORMAT` / `BUNDLE_VERSION` / `SALT_FP_SIZE`

- **@purpose** Parâmetros do manifest embutido no bundle (v1 D4): identificador de formato (`pwm-vault-export`), versão (1) e tamamho da impressão digital do salt (8 bytes em hex).
- **@constraints** `manifest.json` tem `format`, `version`, `aes_manager`, `aes_real`, `salt_fp`, `sentinel`, `created_at`; versão 0 no leitor = bundle legado (pré-manifest, contagens por membro).

### `VAULT_STATE_KEY`

- **@purpose** Nome da chave de `runtime_state` reservada ao domínio do cofre (`"vault"`) — namespace único do estado durável do cofre (R5 do mestre v2).
- **@constraints** Existe um único objeto sob esta chave (`mode`/`stage`/`started_at`/…); nenhuma outra chave `vault*` pode nascer em `runtime_state`.

### `ARCHIVE_KEY_MISMATCH` / `SENTINEL_MISMATCH` / `VAULT_MISSING`

- **@purpose** Mensagens de erro (pt-BR) carregadas pelas exceções quando a guarda de chave/cofre falha — cofre de arquivos vs sentinel vs cofre ausente.
- **@constraints** `VAULT_MISSING` é genérica ("salt ou senha mestra incorreta ou ausente") e não discrimina a causa; são mensagens de usuário, não chaves internas; voltam por cima da exceção, que entra em 409 nas superfícies HTTP.

### `class VaultKeyMismatch(PermissionError)` / `class VaultMissingError(PermissionError)`

- **@purpose** `VaultKeyMismatch`: a chave fornecida não corresponde ao cofre existente (arquivos `.aes` ou sentinel). `VaultMissingError`: cofre ausente/ilegível com `.aes` já existentes — gerar salt novo ali seria perda de dados (guard D2).
- **@contract** errors: ambas herdam de `PermissionError`; a mensagem carregada segue a causa (`ARCHIVE_KEY_MISMATCH`/`SENTINEL_MISMATCH`/`VAULT_MISSING` + instrução de restauração).
- **@constraints** Herdar de `PermissionError` é contrato com os adaptadores (rotas recovery/unlock/setup já convertem em 409).

### `class BundleEncryptedState(ValueError)` / `class BundleSaltMismatch(ValueError)`

- **@purpose** `BundleEncryptedState`: export otimista (`--plaintext`) recusado porque existem `.aes` no estado de origem. `BundleSaltMismatch`: import recusado porque o `salt_fp` do manifest diverge do vault local sem `confirm=True` — sobrescrever o salt invalidaria os `.aes` locais.
- **@constraints** Saldo binário: o chamador (CLI/rota) decide o retry com confirmação explícita.

## Funções

### `load_vault() -> dict | None`

- **@purpose** Lê o vault.json existente.
- **@contract** inputs: nada; outputs: `dict` do cofre, ou `None` se o arquivo não existe ou falha na leitura/parse (JSON ilegível, OSError) — neste segundo caso registra o problema em log.
- **@constraints** Nunca lança por arquivo persistido corrompido — absolutamente devolve `None` (o chamador decide criar/migrar).

### `load_or_create_vault() -> dict`

- **@purpose** Garante que há um cofre: retorna o existente; senão promove o salt de `runtime_state.crypto_salt` (instalações que guardavam o salt no DB) para o vault.json; senão cria um com salt aleatório.
- **@contract** inputs: nada; outputs: `dict` do cofre em uma das três formas; errors: erros de IO criando o arquivo propagam; `VaultMissingError` quando existem `.aes` e o cofre está ausente/ilegível (guard D2) — nunca há geração de salt novo sob `.aes` órfãos.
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

### `key_opens_all_archives(vault_key: bytes, paths: list[Path]) -> bool`

- **@purpose** Responde binariamente: a chave abre TODOS os `.aes` da lista (v1 D7, restore-backup).
- **@contract** inputs: chave, lista de caminhos; outputs: `bool` — `False` no primeiro arquivo que falha; errors: nenhum — qualquer exceção conta como "não abriu".
- **@constraints** Contraparte completa de `key_opens_any_archive` (que para no primeiro sucesso): aqui a pergunta é "nenhum arquivo fica por fora". Custo: streaming de todos os arquivos sem materializar plaintext (`pwm/crypto.py` `decrypt_check`).

### `key_opens_any_archive(vault_key: bytes, paths: list[Path], *, limit: int = 3) -> bool`

- **@purpose** Responde binariamente: a chave abre ao menos um dos arquivos `.aes`?
- **@contract** inputs: chave, lista de caminhos (idealmente ordenada por tamanho), limite de arquivos a provar; outputs: `bool` — `True` ao primeiro arquivo que decifra sem erro, `False` se nenhum dos primeiros `limit` abrir; errors: nenhum — qualquer exceção (`PermissionError` de senha, `ValueError` de header) conta como "não abriu" e tenta o próximo.
- **@constraints** Com `paths` ordenado por tamanho, `limit` só afeta o custo do caminho de rejeição (a falha custa `limit` derivações PBKDF2); `True` exige sucesso real de decifração.

### `assert_key_matches_archives(vault_key: bytes) -> None`

- **@purpose** Guarda de consistência: assegura que a chave corresponde ao cofre existente antes de qualquer cifragem em lote — nunca deixar um vault com duas chaves.
- **@contract** inputs: chave da sessão; outputs: `None` quando a prova passa; errors: `VaultKeyMismatch` (com `ARCHIVE_KEY_MISMATCH` ou `SENTINEL_MISMATCH` conforme o caso) quando falha.
- **@constraints** Existem três cenários mutuamente exclusivos: há `.aes` → a chave precisa abrir ao menos um (via `key_opens_any_archive`); sem `.aes` mas com sentinel → precisa ser a chave do sentinel (com zero arquivos, ele é a única referência já confirmada); sem nenhum dos dois → instalação limpa, qualquer chave é válida. A prova é cara (PBKDF2 + leitura), executa apenas em confirmação de unlock e início de cifragem em lote.

### `export_bundle(dest: Path, profiles_dir: Path | None = None, real_archive_dir: Path | None = None, plaintext: bool = False) -> Path`

- **@purpose** Empacota num único `.tar.gz` de resgate os perfis dos dois namespaces, o vault.json, o manifest (format/version/counts/salt_fp/sentinel), a lista de scripts declarativos, os envelopes de add-on capturados e um README com instruções de importação.
- **@contract** inputs: caminho de saída; overrides opcionais dos diretórios de perfis/cópias (por padrão, da configuração global); `plaintext` (fluxo otimista); outputs: `Path` do arquivo gravado; errors: `BundleEncryptedState` quando `plaintext=True` e existir qualquer `.aes` nos dois namespaces (nada cifrado sai da máquina); `OSError` na escrita propagam; `VaultMissingError` via `load_or_create_vault` com `.aes` e cofre ausente.
- **@sideEffects** Cria diretório pai, escreve `dest.<suffix>.tmp` e promove por `replace` com `chmod 0o600`; internamente garante que o vault.json existe (pode criá-lo), lê scripts do DB via `export_scripts` e envelopes de add-on de `data/addon-envelopes/*.json` (válidos em JSON).
- **@constraints** Membros do bundle: `profiles/*`, `real-profiles/*`, `vault.json`, `manifest.json`, `scripts.json`, `addons/<nome>.json`, `README.txt`. Sem `plaintext`, estado misto é permitido (rota de recuperação catastrófica) com counts no manifest. Scripts e envelopes são best-effort: um problema neles é logado e pulado — o bundle nunca falha por causa deles. A senha mestra não entra no bundle em hipótese alguma.

### `bundle_archive_counts(profiles_dir: Path | None = None, real_archive_dir: Path | None = None) -> dict[str, int]`

- **@purpose** Contagem de `.aes` dos dois namespaces (`aes_manager` + `aes_real`) — insumo do manifest e da decisão de recusa do export plaintext.

### `read_bundle_manifest(src: Path) -> dict`

- **@purpose** Lê `manifest.json` de um bundle sem extraí-lo.
- **@contract** inputs: caminho do `.tar.gz`; outputs: `dict` do manifest; errors: `ValueError` (manifest ilegível/inesperado), `TypeError` (formato inesperado), erros do tar propagam.
- **@constraints** Bundle legado (pré-manifest): retorna contagens computadas pelos membros do tar com `version: 0` e `salt_fp: None` — import continua possível.

### `import_bundle(src: Path, dest_dir: Path | None = None, *, confirm: bool = False) -> dict`

- **@purpose** Extrai um bundle de resgate para o DATA_DIR (perfis, vault.json) e aplica o `scripts.json` ao banco por merge; ao fim invalida o sentinel.
- **@contract** inputs: caminho do `.tar.gz` de origem; `dest_dir` (default: `DATA_DIR` da configuração); `confirm` (exige `True` quando o `salt_fp` do manifest diverge do vault local); outputs: resumo `{aes_manager, aes_real, salt_fp, confirmed}`; errors: `BundleSaltMismatch` (divergência sem confirmação), erros de leitura do tar / IO propagam; membro fora do destino levanta `ValueError` via `safe_extractall`.
- **@sideEffects** Escreve arquivos no `dest_dir` (perfis, vault.json); membros `addons/<id>.json` extraídos para `addon-envelopes/` (inventário do selo, v3 D12 — nunca palco solto em `data/addons/`), importam scripts (merge por id, best-effort — erro neles é logado como warning e o resto segue) e removem o sentinel (`invalidate_sentinel`) porque a chave do cofre pode ter mudado.
- **@constraints** `scripts.json` é lido do tar antes de qualquer extração e nunca é escrito no disco de `DATA_DIR` (skip via `safe_extractall`); a ausência dele é tratada como `None` silencioso (o import segue sem scripts).

### `validate_bundle_key(src: Path, vault_key: bytes) -> bool`

- **@purpose** Prova que a chave abre TODOS os `.aes` DENTRO do bundle, sem extrair para o disco.
- **@contract** inputs: caminho do bundle, chave candidata; outputs: `bool`; errors: tar inválido propaga (chamador → 400).
- **@constraints** Streaming do membro do tar direto para verificação GCM (`decrypt_check_stream`); exigência "todos, não os 3 menores" do plano v1 §4.6/D7 — o restore sobrescreve o destino só depois de abrir tudo.

### `read_vault_state() -> dict | None` / `record_vault_state(mode: str, **extra) -> dict` / `clear_vault_state() -> None`

- **@purpose** Estado durável do domínio do cofre sob `runtime_state["vault"]` (namespace R5): leitura, gravação de fase (`password_switch` + `stage`) e encerramento.
- **@contract** outputs: `record_vault_state` mescla campos no MESMO objeto; novo modo reseta `started_at`; `clear_vault_state` grava `{}` (fases completas transicionais terminam sem estado).
- **@sideEffects** Escrita em `runtime_state` via helper único — nenhuma outra chave `vault*` pode nascer.

### `run_password_switch(old_key: bytes, new_key: bytes) -> dict`

- **@purpose** Troca de senha mestra por fases (v1 D5 + v3 D9): decrypt-all (perfis **e selo de metadados**, com `meta_key_old`) → reconfirm (sentinela nova) → reencrypt-all (perfis **e re-selo do inventário** com `meta_key_new`), retomável pelo estado do disco.
- **@contract** inputs: chave antiga e nova (32 B, derivadas pelo chamador); outputs: relatório `{stage, complete, decrypted|reencrypted, skipped, failed, decrypt?, reconfirm?…}`; errors: `RuntimeError` se `vault.mode == "db_migration"` ativo; `VaultKeyMismatch` em `_switch_reconfirm` com `.aes` restantes.
- **@constraints** Precondições (perfis em uso, pendências, reconciliação, **conflito de selo D4**) são do chamador (CLI); idempotência por fase: `.aes`/dirs presentes decidem a ação; fase 1 falha com dir+`.aes` coexistindo (resolução manual obrigatória) **ou com qualquer `.aes` de metadado não deselável (v3: viraria perda após o reconfirm)**; fase 3 re-cifra perfis reais via `lock_profile` (in-use → `skipped`, retomável) e re-sela TO-DO plaintext do inventário via `meta.seal_all(meta_key_new)`. Sucesso: sentinela = nova chave, 0 diretórios de perfil, todos os `.aes` (perfis + selo) sob a nova chave, estado `vault` limpo.

### `safe_extractall(tar: tarfile.TarFile, dest_dir: Path, skip: set[str] | None = None) -> None`

- **@purpose** Extração segura de um tar sem path traversal: rejeita membros absolutos ou que escapem de `dest_dir` via `..`.
- **@contract** inputs: objeto tar aberto, destino, membros a pular; outputs: `None`; errors: `ValueError` (`Membro fora do destino: <name>`) quando algum membro resolve fora de `dest_dir`; erros de extração do tarfile propagam.
- **@constraints** A conferência é por membro (`resolve` + checagem de `dest_root not in target.parents`), antes de qualquer escrita; membros em `skip` são filtrados e não tocam o disco; usa o filtro `data` do tarfile na extração final.
