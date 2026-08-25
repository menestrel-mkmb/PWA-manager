import pytest
from pathlib import Path

import pwm.crypto as crypto
from pwm.crypto import (
    MAGIC_BYTES,
    HEADER_VERSION,
    HEADER_SIZE,
    MIN_FILE_SIZE,
    encrypt_profile,
    decrypt_profile,
)


@pytest.fixture
def aes_file(tmp_path: Path) -> Path:
    return tmp_path / "profile.aes"


def test_round_trip(aes_file):
    secret = b"dados do perfil 0123456789"
    encrypt_profile(secret, b"master-pass", aes_file)
    assert decrypt_profile(aes_file, b"master-pass") == secret


def test_on_disk_format_locked(aes_file):
    """Qualquer mudança de formato exige nova HEADER_VERSION + migração."""
    encrypt_profile(b"data", b"pw", aes_file)
    raw = aes_file.read_bytes()
    assert raw[:4] == MAGIC_BYTES
    assert raw[4] == HEADER_VERSION
    assert len(raw) >= MIN_FILE_SIZE


def test_salt_and_nonce_never_repeat(aes_file):
    encrypt_profile(b"data", b"pw", aes_file)
    first = aes_file.read_bytes()
    encrypt_profile(b"data", b"pw", aes_file)
    assert aes_file.read_bytes()[6:] != first[6:]  # salt+nonce+ciphertext


def test_wrong_password_denied(aes_file):
    encrypt_profile(b"data", b"right", aes_file)
    with pytest.raises(PermissionError):
        decrypt_profile(aes_file, b"wrong")


def test_bad_magic_rejected(aes_file):
    encrypt_profile(b"data", b"pw", aes_file)
    raw = bytearray(aes_file.read_bytes())
    raw[0] ^= 0xFF
    aes_file.write_bytes(bytes(raw))
    with pytest.raises(ValueError, match="magic"):
        decrypt_profile(aes_file, b"pw")


def test_bad_version_rejected(aes_file):
    encrypt_profile(b"data", b"pw", aes_file)
    raw = bytearray(aes_file.read_bytes())
    raw[4] = 99
    aes_file.write_bytes(bytes(raw))
    with pytest.raises(ValueError, match="Versão"):
        decrypt_profile(aes_file, b"pw")


def test_flipped_ciphertext_bit_detected(aes_file):
    encrypt_profile(b"data", b"pw", aes_file)
    raw = bytearray(aes_file.read_bytes())
    raw[-1] ^= 0x01  # último byte = região da tag GCM
    aes_file.write_bytes(bytes(raw))
    with pytest.raises(PermissionError):
        decrypt_profile(aes_file, b"pw")


def test_truncated_file_rejected(aes_file):
    encrypt_profile(b"data", b"pw", aes_file)
    aes_file.write_bytes(aes_file.read_bytes()[:HEADER_SIZE])
    with pytest.raises(ValueError, match="tamanho"):
        decrypt_profile(aes_file, b"pw")


def test_failed_write_leaves_no_debris(aes_file, monkeypatch):
    """Simula crash no meio da escrita: destino e .tmp não podem sobrar."""
    class Boom:
        def __init__(self, key): ...
        def encrypt(self, nonce, data, aad): raise RuntimeError("crash simulado")

    monkeypatch.setattr(crypto, "AESGCM", Boom)
    with pytest.raises(IOError):
        encrypt_profile(b"data", b"pw", aes_file)
    assert not aes_file.exists()
    assert not aes_file.with_suffix(".aes.tmp").exists()
