import os
import tarfile
import io
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives import hashes

def derive_key(password: str, salt: bytes) -> bytes:
    """Derives a 256-bit key from a password using PBKDF2."""
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=480000, # High iteration count for security
    )
    return kdf.derive(password.encode())

def encrypt_profile(folder_path: str, password: str, output_path: str):
    """Compresses a folder to .tar.gz and encrypts it with AES-GCM."""
    # 1. Compress
    tar_buffer = io.BytesIO()
    with tarfile.open(fileobj=tar_buffer, mode="w:gz") as tar:
        tar.add(folder_path, arcname=os.path.basename(folder_path))
    
    tar_data = tar_buffer.getvalue()
    
    # 2. Encrypt
    salt = os.urandom(16)
    key = derive_key(password, salt)
    aesgcm = AESGCM(key)
    nonce = os.urandom(12)
    ct = aesgcm.encrypt(nonce, tar_data, None)
    
    # 3. Save (Salt + Nonce + Ciphertext)
    with open(output_path, 'wb') as f:
        f.write(salt + nonce + ct)

def decrypt_profile(encrypted_path: str, password: str, extract_to: str):
    """Decrypts an archive and extracts it to a temporary folder."""
    with open(encrypted_path, 'rb') as f:
        data = f.read()
        
    salt = data[:16]
    nonce = data[16:28]
    ct = data[28:]
    
    key = derive_key(password, salt)
    aesgcm = AESGCM(key)
    tar_data = aesgcm.decrypt(nonce, ct, None)
    
    # Extract
    tar_buffer = io.BytesIO(tar_data)
    with tarfile.open(fileobj=tar_buffer, mode="r:gz") as tar:
        tar.extractall(path=extract_to)