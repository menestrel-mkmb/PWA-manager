import os
import time
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from pwm.config import get_settings
from pwm.logging_config import get_logger

log = get_logger("crypto")

# Formato do header do arquivo .aes (versão futura-proof)
MAGIC_BYTES = b"PWM2"      # Identifica arquivos gerados pelo manager
HEADER_VERSION = 1
SALT_SIZE = 16
NONCE_SIZE = 12  # 96 bits recomendado para AES-GCM
GCM_TAG_SIZE = 16  # Tag de autenticidade embutida no ciphertext
HEADER_SIZE = len(MAGIC_BYTES) + 1 + SALT_SIZE + NONCE_SIZE  # 33 bytes
MIN_FILE_SIZE = HEADER_SIZE + GCM_TAG_SIZE  # Menor arquivo válido possível
# Bloco do streaming: perfil de 4 GB nunca fica inteiro em RAM (fix do
# OOM de 2026-10-01 — ver docs/fix-oom-crypt.md). Pico cai de ~3x o
# tamanho do arquivo para ~1 MB.
CHUNK_SIZE = 1024 * 1024


def derive_key(
    password: bytes, salt: bytes, iterations: int | None = None
) -> bytes:
    """Deriva chave AES-256 via PBKDF2-SHA256.

    `iterations` explícito (vindo do vault.json) garante que arquivos
    antigos continuem legíveis mesmo se o default do settings mudar.
    """
    settings = get_settings()
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=settings.aes_key_size,
        salt=salt,
        iterations=iterations or settings.pbkdf2_iterations,
    )
    return kdf.derive(password)


def _parse_header(raw: bytes) -> tuple[bytes, bytes]:
    """Valida o header PWM2 e devolve `(salt, nonce)`.

    `raw` são os `HEADER_SIZE` bytes iniciais; o tamanho mínimo do ARQUIVO
    (`MIN_FILE_SIZE`) é checado pelo chamador, antes.
    """
    if len(raw) < HEADER_SIZE:
        raise ValueError("Arquivo .aes corrompido: tamanho insuficiente")

    if raw[:len(MAGIC_BYTES)] != MAGIC_BYTES:
        raise ValueError("Arquivo .aes inválido: magic bytes não reconhecidos")

    version = raw[len(MAGIC_BYTES)]
    if version != HEADER_VERSION:
        raise ValueError(f"Versão não suportada: {version}")

    offset = len(MAGIC_BYTES) + 1
    salt = raw[offset:offset+SALT_SIZE]
    nonce = raw[offset+SALT_SIZE:offset+SALT_SIZE+NONCE_SIZE]
    return salt, nonce


def encrypt_profile(data: bytes, password: bytes, dest_path: Path) -> None:
    """Criptografa dados com AES-256-GCM e escreve atomicamente.

    API `bytes` (one-shot) — para payloads pequenos (`pwm crypto-test`,
    testes). Perfis reais usam `encrypt_profile_from_file`, que não carrega
    o arquivo inteiro em RAM.
    """
    salt = os.urandom(SALT_SIZE)
    nonce = os.urandom(NONCE_SIZE)
    key = derive_key(password, salt)

    aesgcm = AESGCM(key)
    # Header: magic(4) + version(1) + salt(16) + nonce(12) = 33 bytes
    header = MAGIC_BYTES + bytes([HEADER_VERSION]) + salt + nonce

    # Atomic write: escreve em temp e renomeia
    temp_path = dest_path.with_suffix('.aes.tmp')
    started = time.monotonic()
    log.info("Encrypting -> %s (%d bytes)", dest_path.name, len(data))
    try:
        ciphertext = aesgcm.encrypt(nonce, data, None)
        temp_path.write_bytes(header + ciphertext)
        temp_path.replace(dest_path)  # Atômico no mesmo filesystem
        os.chmod(dest_path, 0o600)
        log.info("Encrypted %s in %.0fms",
                 dest_path.name, (time.monotonic() - started) * 1000)
    except Exception as e:
        if temp_path.exists():
            temp_path.unlink()
        raise OSError(f"Falha na escrita atômica: {e}") from e


def encrypt_profile_from_file(src: Path, password: bytes, dest_path: Path) -> None:
    """Cifra `src` → `dest_path` em streaming (arquivo→arquivo), atômico.

    Mesmo formato PWM2 que `encrypt_profile` (header + ciphertext‖tag, bytes
    idênticos aos do one-shot) — só que com memória constante: AES-GCM
    incremental (`update()` por bloco) em vez de `AESGCM.encrypt` sobre o
    arquivo inteiro. Pico de RAM ≈ CHUNK_SIZE em vez de ~3× o arquivo
    (OOM de 2026-10-01: perfil de 1,17 GB ≈ 3,5 GB de pico).
    """
    salt = os.urandom(SALT_SIZE)
    nonce = os.urandom(NONCE_SIZE)
    key = derive_key(password, salt)
    header = MAGIC_BYTES + bytes([HEADER_VERSION]) + salt + nonce

    temp_path = dest_path.with_suffix('.aes.tmp')
    started = time.monotonic()
    total = src.stat().st_size
    log.info("Encrypting -> %s (%d bytes, stream)", dest_path.name, total)
    encryptor = Cipher(algorithms.AES(key), modes.GCM(nonce)).encryptor()
    try:
        with src.open('rb') as fin, temp_path.open('wb') as fout:
            fout.write(header)
            while chunk := fin.read(CHUNK_SIZE):
                fout.write(encryptor.update(chunk))
            fout.write(encryptor.finalize())
            fout.write(encryptor.tag)
        temp_path.replace(dest_path)  # Atômico no mesmo filesystem
        os.chmod(dest_path, 0o600)
        log.info("Encrypted %s in %.0fms",
                 dest_path.name, (time.monotonic() - started) * 1000)
    except Exception as e:
        if temp_path.exists():
            temp_path.unlink()
        raise OSError(f"Falha na escrita atômica: {e}") from e


def decrypt_profile(file_path: Path, password: bytes) -> bytes:
    """Descriptografa arquivo .aes. Levanta exceção específica em falha.

    API `bytes` (one-shot) — payloads pequenos. Perfis reais usam
    `decrypt_profile_to_file`.
    """
    raw = file_path.read_bytes()

    if len(raw) < MIN_FILE_SIZE:
        raise ValueError("Arquivo .aes corrompido: tamanho insuficiente")

    salt, nonce = _parse_header(raw[:HEADER_SIZE])
    ciphertext = raw[HEADER_SIZE:]

    key = derive_key(password, salt)
    aesgcm = AESGCM(key)

    try:
        return aesgcm.decrypt(nonce, ciphertext, None)
    except InvalidTag as e:
        log.warning("Decrypt failed for %s: incorrect password or corrupted data",
                    file_path.name)
        raise PermissionError("Senha incorreta ou arquivo corrompido") from e


def decrypt_profile_to_file(file_path: Path, password: bytes, dest_path: Path) -> None:
    """Descifra `.aes` → `dest_path` em streaming (arquivo→arquivo).

    Mesmos erros do one-shot (`decrypt_profile`): `ValueError` para header
    inválido/tamanho insuficiente, `PermissionError` para senha errada ou
    arquivo adulterado. A tag GCM vem NO FIM do arquivo — o stream segura os
    últimos `GCM_TAG_SIZE` bytes e só autentica no EOF (`finalize_with_tag`),
    então uma escrita parcial de plaintext nunca é promovida como válida:
    em falha o `dest_path` é apagado.
    """
    size = file_path.stat().st_size
    if size < MIN_FILE_SIZE:
        raise ValueError("Arquivo .aes corrompido: tamanho insuficiente")

    with file_path.open('rb') as fin:
        salt, nonce = _parse_header(fin.read(HEADER_SIZE))

        key = derive_key(password, salt)
        decryptor = Cipher(algorithms.AES(key), modes.GCM(nonce)).decryptor()

        try:
            with dest_path.open('wb') as fout:
                os.chmod(dest_path, 0o600)
                tail = b""  # mantém os últimos 16 bytes (a tag) até o EOF
                while chunk := fin.read(CHUNK_SIZE):
                    buf = tail + chunk
                    cut = len(buf) - GCM_TAG_SIZE
                    if cut > 0:
                        fout.write(decryptor.update(buf[:cut]))
                        tail = buf[cut:]
                    else:
                        tail = buf
                if len(tail) != GCM_TAG_SIZE:
                    raise ValueError("Arquivo .aes corrompido: tag ausente")
                fout.write(decryptor.finalize_with_tag(tail))
        except InvalidTag as e:
            dest_path.unlink(missing_ok=True)
            log.warning("Decrypt failed for %s: incorrect password or corrupted data",
                        file_path.name)
            raise PermissionError("Senha incorreta ou arquivo corrompido") from e
        except Exception:
            dest_path.unlink(missing_ok=True)
            raise


def decrypt_check(file_path: Path, password: bytes) -> None:
    """Valida autenticidade do `.aes` SEM materializar plaintext em disco.

    Mesmo ciclo de `decrypt_profile_to_file`, mas o plaintext vai para
    `/dev/null`: só a tag GCM importa. Uso: prova de chave em lote sobre
    arquivos grandes (`key_opens_all_archives`), onde decodificar em RAM
    (`decrypt_profile`) estouraria o limite de memória.
    """
    size = file_path.stat().st_size
    if size < MIN_FILE_SIZE:
        raise ValueError("Arquivo .aes corrompido: tamanho insuficiente")

    with file_path.open('rb') as fin, open(os.devnull, 'wb') as sink:
        _stream_decrypt(fin, password, sink, file_path.name)


def decrypt_check_stream(fin, password: bytes, label: str) -> None:
    """Mesma validação de `decrypt_check` sobre um file-like qualquer.

    Uso: membros `.aes` DENTRO de um tar (bundle de resgate) — o fluxo de
    leitura não sai do tar, sem extração prévia para o disco. Erros idênticos
    aos das outras funções de decrypt.
    """
    with open(os.devnull, 'wb') as sink:
        _stream_decrypt(fin, password, sink, label)


def _stream_decrypt(fin, password: bytes, sink, label: str) -> None:
    """Núcleo do streaming de decrypt compartilhado pelas três variações."""
    header = fin.read(HEADER_SIZE)
    if len(header) < HEADER_SIZE:
        raise ValueError(f"Arquivo .aes corrompido: tamanho insuficiente ({label})")

    salt, nonce = _parse_header(header)
    key = derive_key(password, salt)
    decryptor = Cipher(algorithms.AES(key), modes.GCM(nonce)).decryptor()

    try:
        tail = b""  # mantém os últimos 16 bytes (a tag) até o EOF
        while chunk := fin.read(CHUNK_SIZE):
            buf = tail + chunk
            cut = len(buf) - GCM_TAG_SIZE
            if cut > 0:
                sink.write(decryptor.update(buf[:cut]))
                tail = buf[cut:]
            else:
                tail = buf
        if len(tail) != GCM_TAG_SIZE:
            raise ValueError(f"Arquivo .aes corrompido: tag ausente ({label})")
        sink.write(decryptor.finalize_with_tag(tail))
    except InvalidTag as e:
        log.warning("Decrypt failed for %s: incorrect password or corrupted data", label)
        raise PermissionError("Senha incorreta ou arquivo corrompido") from e

