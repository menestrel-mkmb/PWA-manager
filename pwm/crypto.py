import os
import time
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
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


def encrypt_profile(data: bytes, password: bytes, dest_path: Path) -> None:
    """Criptografa dados com AES-256-GCM e escreve atomicamente."""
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
        log.info("Encrypted %s em %.0fms",
                 dest_path.name, (time.monotonic() - started) * 1000)
    except Exception as e:
        if temp_path.exists():
            temp_path.unlink()
        raise OSError(f"Falha na escrita atômica: {e}") from e


def decrypt_profile(file_path: Path, password: bytes) -> bytes:
    """Descriptografa arquivo .aes. Levanta exceção específica em falha."""
    raw = file_path.read_bytes()

    if len(raw) < MIN_FILE_SIZE:
        raise ValueError("Arquivo .aes corrompido: tamanho insuficiente")

    if raw[:len(MAGIC_BYTES)] != MAGIC_BYTES:
        raise ValueError("Arquivo .aes inválido: magic bytes não reconhecidos")

    version = raw[len(MAGIC_BYTES)]
    if version != HEADER_VERSION:
        raise ValueError(f"Versão não suportada: {version}")

    offset = len(MAGIC_BYTES) + 1
    salt = raw[offset:offset+SALT_SIZE]
    nonce = raw[offset+SALT_SIZE:offset+SALT_SIZE+NONCE_SIZE]
    ciphertext = raw[offset+SALT_SIZE+NONCE_SIZE:]

    key = derive_key(password, salt)
    aesgcm = AESGCM(key)

    try:
        return aesgcm.decrypt(nonce, ciphertext, None)
    except InvalidTag as e:
        log.warning("Decrypt failed para %s: senha incorreta ou corrompido",
                    file_path.name)
        raise PermissionError("Senha incorreta ou arquivo corrompido") from e
