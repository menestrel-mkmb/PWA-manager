import shutil
from collections.abc import Callable

from pwm.config import PROFILES_DIR
from pwm.crypto import encrypt_profile
from pwm.db import set_runtime_state
from pwm.profiles import clean_cache

ProgressCallback = Callable[[int, int, str], None]  # current, total, message


def secure_lock(
    master_password: bytes,
    progress_cb: ProgressCallback | None = None,
    force: bool = False,
) -> dict:
    """Criptografa todos os perfis descriptografados e limpa estado.

    master_password é bytes e NUNCA é logada ou impressa aqui.
    Retorna relatório de sucesso/falha por perfil.
    """
    results: dict[str, list] = {"encrypted": [], "failed": [], "skipped": []}

    # Lista perfis descriptografados
    decrypted_dirs = []
    if PROFILES_DIR.exists():
        decrypted_dirs = [
            d for d in PROFILES_DIR.iterdir()
            if d.is_dir() and not d.name.startswith('.')
        ]

    total = len(decrypted_dirs)
    for i, profile_dir in enumerate(decrypted_dirs):
        profile_id = profile_dir.name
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
            profile_data = b""
            for f in sorted(profile_dir.rglob("*")):
                if f.is_file():
                    rel = f.relative_to(profile_dir)
                    header = f"{rel}\x00".encode()
                    profile_data += header + f.read_bytes()

            # Criptografa atomicamente (garantia da Fase 1)
            aes_path = PROFILES_DIR / f"{profile_id}.aes"
            encrypt_profile(profile_data, master_password, aes_path)

            # Limpa cache e remove dir descriptografado
            clean_cache(profile_id)
            shutil.rmtree(profile_dir)

            results["encrypted"].append(profile_id)

        except Exception as e:  # noqa: BLE001 — batch: um perfil falho não derruba os demais
            results["failed"].append({"id": profile_id, "error": str(e)})

    # Runtime state honesto: só locked se nada falhou E nada ficou pendente
    locked = not results["failed"] and not results["skipped"]
    set_runtime_state("session_status", {
        "locked": locked,
        "encrypted_count": len(results["encrypted"]),
        "failed_count": len(results["failed"]),
        "skipped_count": len(results["skipped"]),
    })

    return results
