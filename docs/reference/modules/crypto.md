# pwm/crypto

- **@purpose** Primitivas de criptografia dos perfis: derivação de chave PBKDF2 + AES-256-GCM nos formatos one-shot (`bytes`) e streaming (arquivo→arquivo), ambos sobre o formato de arquivo `.aes` (header PWM2).

## Constantes exportadas

### `MAGIC_BYTES`

- **@purpose** Assinatura (`b"PWM2"`) que identifica um arquivo `.aes` gerado pelo manager.
- **@constraints** Arquivos que não comecem com esses 4 bytes são rejeitados na leitura.

### `HEADER_VERSION`

- **@purpose** Versão do header PWM2 usada na escrita e esperada na leitura (valor inteiro 1).
- **@constraints** A leitura levanta `ValueError` para qualquer versão diferente.

### `SALT_SIZE` / `NONCE_SIZE` / `GCM_TAG_SIZE` / `HEADER_SIZE` / `MIN_FILE_SIZE` / `CHUNK_SIZE`

- **@purpose** Parâmetros fixos do formato: salt de 16 bytes, nonce de 12 bytes, tag GCM de 16 bytes, header de 33 bytes (`MAGIC + version + salt + nonce`), tamanho mínimo de arquivo válido (`HEADER_SIZE + GCM_TAG_SIZE`) e bloco de streaming de 1 MiB.
- **@constraints** Com o streaming de 1 MiB o pico de RAM é proporcional ao bloco, não ao tamanho do arquivo; o nonce é um GCM de 96 bits gerado aleatoriamente a cada cifragem.

## Funções

### `derive_key(password: bytes, salt: bytes, iterations: int | None = None) -> bytes`

- **@purpose** Deriva uma chave AES-256 a partir de senha + salt com PBKDF2-SHA256.
- **@contract** inputs: senha em `bytes`, salt, e número de iterações do KDF; outputs: chave simétrica em `bytes` (tamanho vindo das configurações, `aes_key_size`); errors: os do KDF padrão da biblioteca.
- **@constraints** Sem `iterations`, usa o valor das configurações (`pbkdf2_iterations`); com `iterations` explícito (vindo do vault.json), a derivação é determinística independente do default das configurações — é isso que mantém arquivos legíveis cuja derivação usou iterações diferentes do default em vigor.

### `encrypt_profile(data: bytes, password: bytes, dest_path: Path) -> None`

- **@purpose** Cifra um payload em memória com AES-256-GCM e escreve um arquivo `.aes` válido (header PWM2 + ciphertext‖tag), atomicamente.
- **@contract** inputs: payload completo em `bytes`, senha (derivação interna com salt e nonce gerados na chamada), caminho de saída; outputs: `None`; errors: `OSError` com mensagem `Falha na escrita atômica` quando a escrita falha — o `.tmp` parcial é removido.
- **@sideEffects** Cria `dest_path.with_suffix('.aes.tmp')`, promove-o por `replace` (atômico no mesmo filesystem) e aplica permissão `0o600` no arquivo final.
- **@constraints** Salt e nonce são gerados aleatoriamente por chamada, não reaproveitados. Uso indicado: payloads pequenos (testes, `pwm crypto-test`); perfis reais usam `encrypt_profile_from_file`.

### `encrypt_profile_from_file(src: Path, password: bytes, dest_path: Path) -> None`

- **@purpose** Cifra um arquivo em streaming (arquivo → arquivo) com AES-GCM incremental, produzindo bytes idênticos ao formato de `encrypt_profile` com memória constante.
- **@contract** inputs: arquivo de origem, senha, caminho do `.aes` de destino; outputs: `None`; errors: `OSError` (`Falha na escrita atômica`) quando a escrita falha — `.tmp` é removido.
- **@sideEffects** Idem `encrypt_profile`: escrita em `.aes.tmp`, rename atômico, `chmod 0o600`.
- **@constraints** Pico de RAM ≈ `CHUNK_SIZE` em vez de ~3× o tamanho do arquivo. A tag GCM é escrita após `finalize`, no fim do arquivo — mesmo layout do one-shot.

### `decrypt_profile(file_path: Path, password: bytes) -> bytes`

- **@purpose** Lê e decifra um arquivo `.aes` inteiro em memória.
- **@contract** inputs: caminho do `.aes`, senha; outputs: plaintext em `bytes`; errors: `ValueError` (`Arquivo .aes corrompido: tamanho insuficiente` — arquivo menor que `MIN_FILE_SIZE`; `Arquivo .aes inválido: magic bytes não reconhecidos`; `Versão não suportada: <n>`) para header inválido; `PermissionError` (`Senha incorreta ou arquivo corrompido`) para `InvalidTag` — senha errada ou arquivo adulterado.
- **@constraints** A saída de falha com senha é `PermissionError`, não exceção genérica de cifra — o chamador pode distinguir.

### `decrypt_profile_to_file(file_path: Path, password: bytes, dest_path: Path) -> None`

- **@purpose** Decifra um `.aes` em streaming para um arquivo de destino, segurando a tag GCM (os últimos 16 bytes) até o EOF para autenticar antes de considerar o plaintext completo.
- **@contract** inputs: caminho do `.aes`, senha, caminho de plaintext de saída; outputs: `None`; errors: mesmos do one-shot — `ValueError` para header inválido/tamanho insuficiente/tag ausente, `PermissionError` para `InvalidTag` (senha errada ou arquivo adulterado).
- **@sideEffects** Grava `dest_path` (`chmod 0o600`) em streaming; em qualquer falha de autenticação ou exceção anterior, `dest_path` é apagado (`unlink(missing_ok=True)`) — escrita parcial nunca é promovida como válida.
- **@constraints** Memória proporcional a `CHUNK_SIZE`; a tag vai no fim do arquivo; o stream nunca promove plaintext parcial a válido.

### `decrypt_check(file_path: Path, password: bytes) -> None`

- **@purpose** Valida a autenticidade do `.aes` SEM materializar plaintext em disco — o ciclo de decrypt é o mesmo, com saída em `/dev/null`.
- **@contract** inputs: caminho do `.aes`, senha; outputs: `None` na autenticação bem-sucedida; errors: mesmos contratos de `decrypt_profile_to_file` (`ValueError` header/tamanho/tag, `PermissionError` para `InvalidTag`).
- **@constraints** Uso: prova de chave em lote sobre arquivos grandes (`vault.key_opens_all_archives`), onde decodificar em RAM estouraria memória. Perfis reais continuam usando `decrypt_profile_to_file` — a existência de plaintext não é simulada.

### `decrypt_check_stream(fin, password: bytes, label: str) -> None`

- **@purpose** Mesma validação de `decrypt_check` sobre um file-like qualquer — membros `.aes` DENTRO de um tar (bundle), sem extração prévia no disco.
- **@contract** inputs: file-like legível, senha, rótulo para mensagens de erro; outputs: `None`; errors: idênticos às demais funções de decrypt.
- **@constraints** Complemento do streaming para bundles: a leitura não sai do tar; nenhum plaintext é materializado.
