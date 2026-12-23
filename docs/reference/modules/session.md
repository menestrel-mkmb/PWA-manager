# pwm/session

- **@purpose** Ciclo de vida (lock/unlock/restore) dos perfis de Firefox: no profile real, selo parcial dos dados sensíveis em `.lock.aes` (o diretório permanece com prefs/histórico/caches); nas cópias gerenciadas, TAR cifrado do diretório inteiro. Empacotamento determinístico, verificação de integridade pack↔disco, journal atômico e conflitos visíveis sob `profile_ops`.

## Erros

### `class ProfileIntegrityError(RuntimeError)`

- **@purpose** Exceção de bloqueio: pack/unpack não bate com o disco — perda de dados evitada a tempo.
- **@contract** errors: subclasse de `RuntimeError` levantada por verificação de manifesto (pack vs disco / restore vs archive) ou detecção de mutação do perfil durante a operação.
- **@constraints** Nunca indica falha de senha (isso é `PermissionError` de `pwm.crypto`) — indica inconsistência de conteúdo.

## Constantes e tipos

### `LOCK_MARKERS`

- **@purpose** Tupla de nomes de arquivo que indicam perfil Firefox em uso: `".parentlock"` (marcador real do Firefox), além de `"lock"` e `".lock"`.
- **@contract** outputs: `tuple[str, ...]`.

### `ProgressCallback`

- **@purpose** Alias de tipo para callbacks de progresso com assinatura `(current, total, message)`.
- **@contract** outputs: `Callable[[int, int, str], None]`.

### `class ProfileActionResult` (dataclass)

- **@purpose** Resultado de uma operação de lock/unlock sobre um perfil.
- **@contract** outputs: campos `status: str`, `profile_id: str`, `reason: str = ""`. Variantes de `status`:
  - `"locked"` — perfil criptografado e plaintext removido.
  - `"unlocked"` — perfil descriptografado e `.aes` removido.
  - `"pending"` — operação adiada: perfil em uso e `force=False` (reason típico `"in_use"`); entra na lista de retry.
  - `"conflict"` — recusa para resolução explícita: `.aes` já existente (reason `"archive_exists"`) ou falha ao remover o plaintext após o `.aes` conferido (reason `"cleanup_failed"`).
  - `"noop"` — nada a fazer: sem diretório, sem `.aes` ou destino já existente (não é erro nem pendência).
- **@constraints** `reason` é uma string legível não-tipada (pode ser vazia em `locked`/`unlocked`); a interpretação dos motivos específicos está em `lock_profile`/`unlock_profile` abaixo.

## Funções

### `restore_profile(profile_id: str, vault_key: bytes) -> Path`

- **@purpose** Descriptografa o `.aes` de `data/profiles/<id>.aes` (namespace do manager) e reconstrói o diretório do perfil via rename atômico.
- **@contract** inputs: id do perfil, chave; outputs: `Path` do diretório restaurado; errors: `FileNotFoundError` (`Arquivo <path> não encontrado`) se o `.aes` não existe; `FileExistsError` (`Destino <path> já existe`) se o diretório já existe; `ProfileIntegrityError` quando o conteúdo extraído não bate com o manifesto do TAR.
- **@sideEffects** Opera sob `profile_ops()`; cria diretório temporário (`.restore-<id>`) e TAR de plaintext temporário (`.unpack-<id>.tar`), ambos removidos em falha/always no finally; o `.aes` de origem é somente leitura — nunca é apagado aqui.
- **@constraints** O diretório final só é promovido (rename atômico) se a conferência contra o manifesto do blob passar.

### `restore_one(profile_id: str, vault_key: bytes) -> str`

- **@purpose** Restaura um perfil escolhendo a origem: namespace real do firefoxpwa se houver `.aes` nele, senão cópia do manager.
- **@contract** inputs: id do perfil, chave; outputs: `"real"` quando existe archive no namespace real — nesse ramo o restore vai por `unlock_profile` e o retorno é sempre `"real"`, inclusive quando o perfil já estava restaurado ou falha o unlock (o desfecho é reportado pelo erro propagado); `"manager"` quando a origem é a cópia do manager (via `restore_profile`); errors: os dos caminhos de restauração (`PermissionError` de chave, `ProfileIntegrityError`, `FileNotFoundError`/`FileExistsError`) propagam.
- **@constraints** A ordem de preferência é: archive real > cópia do manager.

### `restore_all(vault_key: bytes) -> dict`

- **@purpose** Restaura TODOS os archives dos dois namespaces (resgate pós-formatação): profiles reais por `unlock_profile` (`.lock.aes`), cópias do manager por `restore_profile`.
- **@contract** inputs: chave; outputs: `{"restored": list[str], "failed": list[dict]}` consolidado dos dois caminhos; errors: nenhum tipado — cada perfil falho entra em `failed` com `{"id", "error"}`.
- **@constraints** Percorre primeiro o namespace real, depois o do manager; dentro de cada um, em ordem alfabética de id.

### `restore_many(profile_ids: Iterable[str], vault_key: bytes) -> dict`

- **@purpose** Restaura uma lista de ids resolvendo cada um no namespace correto via `restore_one` (prioriza a origem que possui `.aes`).
- **@contract** inputs: lista de ids; chave; outputs: `{"restored": list[str], "failed": list[dict]}` — nos `restored` há apenas os ids (a origem do `restore_one` não é propagada aqui); errors: nenhum tipado — por perfil, exceção vira entrada em `failed`.

### `archive_profile(profile_id: str, master_password: bytes) -> Path | None`

- **@purpose** Criptografa UM perfil descriptografado específico do namespace do manager (emanado da resolução de anomalia `unmanaged_decrypted -> archive`), guarda o `.aes` e remove o diretório.
- **@contract** inputs: id do perfil, senha/chave; outputs: `Path` do `.aes` gerado, ou `None` se o diretório do perfil não existe; errors: `ProfileIntegrityError` quando o perfil muda durante o pack ou após a criptografia (nesse caso o `.aes` recém-gerado é descartado); `VaultKeyMismatch` de `assert_key_matches_archives` quando a senha não bate com o cofre existente.
- **@sideEffects** Roda sob `profile_ops()`; a prova de chave (`assert_key_matches_archives`) acontece antes de empacotar qualquer coisa; cria `.pack-<id>.tar` temporário (removido em `finally`); remove o plaintext (`rmtree`) só após o `.aes` conferido.
- **@constraints** O `.aes` é mantido mesmo que o plaintext não tenha sido totalmente removido — a parte que sobrou é limpeza, não perda de dados.

### `get_session_salt() -> bytes`

- **@purpose** Expõe o salt estável e portátil da sessão — alias para `vault.get_vault_salt()`.
- **@contract** inputs: nada; outputs: `bytes` do salt; errors: os de `load_or_create_vault` propagam.
- **@constraints** O salt vive no vault.json (co-locado aos perfis, exportável junto do bundle), não no DB — sobrevive à formatação e permite rederivar a chave em outra máquina.

### `lock_profile(profile_id: str, vault_key: bytes, force: bool = False) -> ProfileActionResult`

- **@purpose** Sela apenas os dados sensíveis de um perfil real em `<id>.lock.aes` e remove esses arquivos do diretório (que permanece com prefs, histórico e caches).
- **@contract** inputs: id do perfil real, chave, `force` (default `False`); outputs: `ProfileActionResult` com um dos status a seguir; errors: `ProfileIntegrityError` quando o perfil muda durante o pack ou entre a criptografia e a conferência final (aí o `.aes` recém-gerado é descartado e o plaintext preservado).
- **@constraints** Status possíveis (um por resultado, definido em `ProfileActionResult.status`):
  - `"noop"` — sem diretório do perfil: nada a cifrar.
  - `"pending"` — perfil em uso (marcador de lock do Firefox presente) e `force=False`: adiado para retry, NÃO criptografado.
  - `"conflict"` — existe `.lock.aes` e há dados sensíveis planos (recusa sem sobrescrever nem fazer merge), ou `cleanup_failed`. O journal `.<id>.lock-journal.json` cobre crash entre selar e remover o plaintext; um lock só remove `profiles_io.sensitive_entries()`.
  - `"locked"` — dados sensíveis selados no `.lock.aes` e removidos do diretório (o diretório do perfil permanece).
- **@sideEffects** Roda sob `profile_ops()` (nenhuma outra operação mexe no mesmo perfil); exige que a pasta de perfis reais seja gravável (`external.assert_writable`); cria/remove `.pack-<id>.tar` temporário; remove o diretório do perfil e deixa o `.aes` com permissão restrita.
- **@constraints** Sem `force`, toda a operação é protegida por snapshot de mtime + conferência contra o manifesto de disco (nº de entradas e bytes), e um `.aes` preexistente é bloqueado; com `force=True`, a conferência é pulada e o comportamento é explicitamente best-effort.

### `unlock_profile(profile_id: str, vault_key: bytes) -> ProfileActionResult`

- **@purpose** Restaura os dados sensíveis do `.lock.aes` no diretório original; se o Firefox recriou plaintext sensível enquanto selado, move o regenerado para `backups/lock-conflicts/` e registra o conflito em `runtime_state.lock_conflicts` (o pacote selado vence, sem merge). Apaga o `.lock.aes` somente após restauração conferida.
- **@contract** inputs: id do perfil real, chave; outputs: `ProfileActionResult`:
  - `"noop"` — sem `.aes` de origem ou com o diretório de destino já existente (com `reason` apropriado).
  - `"unlocked"` — perfil restaurado e `.aes` removido.
- **@constraints** A extração/descriptografia ocorre em diretório temporário e TAR intermediário, sob `profile_ops()`; errors: `ProfileIntegrityError` (`Restore de <id> incompleto`) quando o conteúdo extraído não bate com o manifesto do archive — nesse caso o diretório temporário é removido, o `.aes` fica intacto e a exceção propaga; `PermissionError` (de `decrypt_profile_to_file`) quando a senha não corresponde ou o arquivo foi adulterado.
- **@sideEffects** Roda sob `profile_ops()`; exige pasta de perfis reais gravável; cria/remove `.restore-<id>` e `.unpack-<id>.tar`; remove o `.aes` de origem apenas após sucesso na conferência.
- **@constraints** A extração incompleta nunca custa a única cópia do `.aes`.

### Pack/unpack

- **@constraints** Formato de troca é TAR (`tarfile.PAX_FORMAT`), determinístico pela ordem de empacotamento (arquivos ordenados lexicamente) e excluindo diretórios de cache regeneráveis (`CACHE_DIRS`: `cache2`, `startupCache`, `shader-cache`).
- Streaming em disco (`_pack_profile_to`/`_unpack_profile_from`, pico de RAM ≈ 1 MB).
- Blobs no formato `path\x00content` (sem delimitador de fim de conteúdo) não são reconstruíveis com segurança — o unpack levanta `ValueError` explicitamente para eles em vez de corromper silenciosamente; o formato de produção é TAR.
