"""Helpers de teste para empacotar/desempacotar perfis em TAR com chave."""
from __future__ import annotations

import io
import shutil
import tarfile
from pathlib import Path

from pwm.crypto import encrypt_profile
from pwm.profiles import CACHE_DIRS


def pack_profile(profile_dir: Path) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for f in sorted(profile_dir.rglob("*")):
            rel_parts = f.relative_to(profile_dir).parts
            if rel_parts and rel_parts[0] in CACHE_DIRS:
                continue
            if f.is_file() or f.is_symlink():
                tar.add(
                    f,
                    arcname=str(f.relative_to(profile_dir)),
                    recursive=False,
                )
    return buf.getvalue()


def tar_manifest(blob: bytes) -> tuple[int, int]:
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r") as tar:
        members = tar.getmembers()
    return len(members), sum(m.size for m in members if m.isreg())


def unpack_profile(blob: bytes, dest_dir: Path) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    with io.BytesIO(blob) as buffer:
        if tarfile.is_tarfile(buffer):
            buffer.seek(0)
            from pwm.vault import safe_extractall

            with tarfile.open(fileobj=buffer, mode="r") as tar:
                safe_extractall(tar, dest_dir)
            return
    raise ValueError(
        "Legacy .aes format (pre-Phase 6) cannot be safely reconstructed. "
        "Re-encrypt the profile with the current version."
    )


def lock_manager_profiles(base: Path, key: bytes) -> None:
    """Cifra cada diretório de `base` em `<nome>.aes` (fixtures de restore)."""
    for d in sorted(base.iterdir()):
        if d.is_dir() and not d.name.startswith("."):
            encrypt_profile(pack_profile(d), key, base / f"{d.name}.aes")
            shutil.rmtree(d)
