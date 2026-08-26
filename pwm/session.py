import base64
import os
import shutil
import time
from collections.abc import Callable
from pathlib import Path

from pwm.config import PROFILES_DIR
from pwm.crypto import encrypt_profile
from pwm.db import get_runtime_state, set_runtime_state
from pwm.logging_config import get_logger
from pwm.profiles import clean_cache

log = get_logger("session")

ProgressCallback = Callable[[int, int, str], None]  # current, total, message


def _pack_profile(profile_dir: Path) -> bytes:
    """Empacota arquivos do perfil em blob determinístico rel\x00content."""
    blob = b""
    for f in sorted(profile_dir.rglob("*")):
        if f.is_file():
            rel = f.relative_to(profile_dir)
            blob += f"{rel}\x00".encode() + f.read_bytes()
    return blob


def archive_profile(profile_id: str, master_password: bytes) -> Path | None:
    """Criptografa UM perfil descriptografado específico e remove o dir.

    Usado pela resolução de anomalias 'unmanaged_decrypted -> archive'.
    Retorna o caminho do .aes gerado, ou None se o perfil não existe.
    """
    profile_dir = PROFILES_DIR / profile_id
    if not profile_dir.is_dir():
        return None

    aes_path = PROFILES_DIR / f"{profile_id}.aes"
    encrypt_profile(_pack_profile(profile_dir), master_password, aes_path)
    shutil.rmtree(profile_dir)
    return aes_path


def get_session_salt() -> bytes:
    """Salt estável da sessão (persistido em runtime_state).

    Garante que a chave derivada no browser seja a mesma entre boots —
    pilar de re-derivação determinística. Gerado uma única vez.
    """
    state = get_runtime_state("crypto_salt")
    if state and "salt_b64" in state:
        return base64.b64decode(state["salt_b64"])

    salt = os.urandom(16)
    set_runtime_state("crypto_salt", {"salt_b64": base64.b64encode(salt).decode()})
    return salt


def secure_lock(
    master_password: bytes,
    progress_cb: ProgressCallback | None = None,
    force: bool = False,
    deadline_seconds: float | None = None,
) -> dict:
    """Criptografa todos os perfis descriptografados e limpa estado.

    master_password aqui é na prática a CHAVE AES da sessão (bytes) —
    nunca é logada ou impressa. deadline_seconds: limite global de
    wall-clock; perfis não iniciados viram skipped ("deadline").
    """
    start = time.monotonic()
    results: dict[str, list] = {"encrypted": [], "failed": [], "skipped": []}

    # Lista perfis descriptografados
    decrypted_dirs = []
    if PROFILES_DIR.exists():
        decrypted_dirs = [
            d for d in PROFILES_DIR.iterdir()
            if d.is_dir() and not d.name.startswith('.')
        ]

    total = len(decrypted_dirs)
    log.info("Secure lock iniciado: %d perfis a criptografar", total)
    for i, profile_dir in enumerate(decrypted_dirs):
        profile_id = profile_dir.name

        if deadline_seconds is not None and time.monotonic() - start > deadline_seconds:
            if progress_cb:
                progress_cb(i, total, f"Deadline atingido — pulando {profile_id}")
            results["skipped"].append({
                "id": profile_id,
                "reason": "deadline",
            })
            continue

        msg = f"Criptografando {profile_id}..."
        if progress_cb:
            progress_cb(i, total, msg)

        try:
            # Verifica se perfil está em uso (lock file)
            lock_file = profile_dir / ".lock"
            if lock_file.exists() and not force:
                results["skipped"].append({
                    "id": profile_id,
                    "reason": "Perfil em uso (.lock presente)",
                })
                continue

            # Empacota dados do perfil em blob determinístico
            profile_data = _pack_profile(profile_dir)

            # Criptografa atomicamente (garantia da Fase 1)
            aes_path = PROFILES_DIR / f"{profile_id}.aes"
            encrypt_profile(profile_data, master_password, aes_path)

            # Limpa cache e remove dir descriptografado
            clean_cache(profile_id)
            shutil.rmtree(profile_dir)

            log.debug("Locked %s (%d/%d)", profile_id, i + 1, total)
            results["encrypted"].append(profile_id)

        except Exception as e:  # noqa: BLE001 — batch: um perfil falho não derruba os demais
            results["failed"].append({"id": profile_id, "error": str(e)})

    # Runtime state honesto: só locked se nada falhou E nada ficou pendente
    log.info(
        "Secure lock: %d ok, %d failed, %d skipped (deadline=%s)",
        len(results["encrypted"]), len(results["failed"]),
        len(results["skipped"]), deadline_seconds,
    )
    locked = not results["failed"] and not results["skipped"]
    set_runtime_state("session_status", {
        "locked": locked,
        "encrypted_count": len(results["encrypted"]),
        "failed_count": len(results["failed"]),
        "skipped_count": len(results["skipped"]),
    })

    return results
