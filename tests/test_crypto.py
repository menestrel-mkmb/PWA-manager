import os
from pathlib import Path

import pytest

from pwm import crypto
from pwm.crypto import (
    CHUNK_SIZE,
    HEADER_SIZE,
    HEADER_VERSION,
    MAGIC_BYTES,
    MIN_FILE_SIZE,
    decrypt_profile,
    decrypt_profile_to_file,
    encrypt_profile,
    encrypt_profile_from_file,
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
    with pytest.raises(ValueError, match="Unsupported version"):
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
    with pytest.raises(ValueError, match="insufficient size"):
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


# ------------------------------------------------------------------
# Streaming (fix OOM de 2026-10-01): interop e contrato de erros
# ------------------------------------------------------------------


def _multi_chunk_payload() -> bytes:
    """Payload > CHUNK_SIZE para exercitar o loop de blocos."""
    return os.urandom(CHUNK_SIZE * 2 + 12345)


def test_stream_decrypt_reads_one_shot_output(tmp_path: Path, aes_file: Path):
    """Cifra one-shot → descifra em streaming: mesmo PWM2, bytes iguais."""
    secret = _multi_chunk_payload()
    encrypt_profile(secret, b"master-pass", aes_file)

    out = tmp_path / "plain.bin"
    decrypt_profile_to_file(aes_file, b"master-pass", out)

    assert out.read_bytes() == secret


def test_one_shot_decrypt_reads_stream_output(tmp_path: Path, aes_file: Path):
    """Cifra em streaming → descifra one-shot: interoperabilidade reversa."""
    src = tmp_path / "profile.tar"
    src.write_bytes(_multi_chunk_payload())
    encrypt_profile_from_file(src, b"master-pass", aes_file)

    assert decrypt_profile(aes_file, b"master-pass") == src.read_bytes()
    assert not aes_file.with_suffix(".aes.tmp").exists()  # temp sempre limpo


def test_stream_output_keeps_pwm2_format(tmp_path: Path, aes_file: Path):
    """Formato idêntico ao one-shot: header PWM2 + ciphertext‖tag."""
    src = tmp_path / "in.bin"
    src.write_bytes(b"data")
    encrypt_profile_from_file(src, b"pw", aes_file)

    raw = aes_file.read_bytes()
    assert raw[:4] == MAGIC_BYTES
    assert raw[4] == HEADER_VERSION
    assert len(raw) == MIN_FILE_SIZE + len(b"data")


def test_stream_wrong_password_denied_and_dest_removed(
    tmp_path: Path, aes_file: Path
):
    encrypt_profile(b"data", b"right", aes_file)
    out = tmp_path / "plain.bin"
    with pytest.raises(PermissionError):
        decrypt_profile_to_file(aes_file, b"wrong", out)
    assert not out.exists()  # plaintext parcial nunca fica


def test_stream_truncated_file_rejected(tmp_path: Path, aes_file: Path):
    encrypt_profile(_multi_chunk_payload(), b"pw", aes_file)
    aes_file.write_bytes(aes_file.read_bytes()[:HEADER_SIZE])
    out = tmp_path / "plain.bin"
    with pytest.raises(ValueError, match="insufficient size"):
        decrypt_profile_to_file(aes_file, b"pw", out)
    assert not out.exists()


def test_stream_flipped_tag_detected_and_dest_removed(
    tmp_path: Path, aes_file: Path
):
    encrypt_profile(b"data", b"pw", aes_file)
    raw = bytearray(aes_file.read_bytes())
    raw[-1] ^= 0x01  # último byte = tag GCM
    aes_file.write_bytes(bytes(raw))
    out = tmp_path / "plain.bin"
    with pytest.raises(PermissionError):
        decrypt_profile_to_file(aes_file, b"pw", out)
    assert not out.exists()
