"""On-board v1 (plano vault-n-backup §4.6/D7): first-run e restauração de
backup via bundle, com atestação de senha ANTES de sobrescrever o destino.

Acesso: JWT válido (get_session_id) — o fluxo roda pré-unlock: o cliente
deriva a chave com o salt DO BUNDLE (retornado pelo inspect) e envia os
32 bytes derivados na etapa de restauração.
"""
import asyncio
import base64
import tarfile
import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile

from adapter.dependencies import get_session_id
from pwm.logging_config import get_logger

log = get_logger("setup")

router = APIRouter(prefix="/api/setup", tags=["setup"])

VAULT_MISMATCH = "salt ou senha mestra incorreta ou ausente"


def _setup_state() -> dict:
    """Snapshot do estado do cofre — única fonte da visão de saúde (P1)."""
    from pwm.config import PROFILES_DIR, REAL_ARCHIVE_DIR
    from pwm.vault import load_vault, read_vault_state, sentinel_exists

    return {
        "vault_present": load_vault() is not None,
        "sentinel_present": sentinel_exists(),
        "archives": {
            "manager": len(list(PROFILES_DIR.glob("*.aes")))
            if PROFILES_DIR.exists() else 0,
            "real": len(list(REAL_ARCHIVE_DIR.glob("*.aes")))
            if REAL_ARCHIVE_DIR.exists() else 0,
        },
        "vault_state": read_vault_state(),
    }


@router.get("/state")
async def setup_state(session_id: str = Depends(get_session_id)) -> dict:
    return await asyncio.to_thread(_setup_state)


def _peek_bundle(src: Path) -> dict:
    """Salt + iterações + contagens do bundle: base para o cliente derivar."""
    import json

    from pwm.vault import read_bundle_manifest

    manifest = read_bundle_manifest(src)
    with tarfile.open(src, "r:gz") as tar:
        try:
            member = tar.getmember("vault.json")
        except KeyError as e:
            raise ValueError("Bundle sem vault.json — salt não acompanhável") from e
        fh = tar.extractfile(member)
        if fh is None:
            raise ValueError("vault.json ilegível no bundle")
        vault = json.loads(fh.read().decode("utf-8"))
    return {
        "salt_b64": vault["salt_b64"],
        "iterations": vault.get("iterations", 600_000),
        "format": manifest.get("format"),
        "version": manifest.get("version"),
        "aes_manager": manifest.get("aes_manager", 0),
        "aes_real": manifest.get("aes_real", 0),
    }


@router.post("/inspect")
async def setup_inspect(
    bundle: UploadFile,
    session_id: str = Depends(get_session_id),
) -> dict:
    """Lê manifest/vault do bundle e devolve os parâmetros de derivação."""
    data = await bundle.read()
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "bundle.tar.gz"
        src.write_bytes(data)
        try:
            payload = await asyncio.to_thread(_peek_bundle, src)
        except (tarfile.TarError, ValueError, KeyError, OSError) as e:
            log.warning("setup/inspect recusado: %s", e)
            raise HTTPException(400, f"Bundle inválido: {e}")
    return payload


def _restore_bundle(src: Path, aes_key: bytes) -> dict:
    """Prova TODOS os `.aes` e importa; erro → ValueError com motivo."""
    from pwm import meta
    from pwm.vault import import_bundle, validate_bundle_key

    # v3/D12: com metadado SELADO local, o unseal com a chave postada vem
    # ANTES da extração — extrair sobre `.json.aes` criaria coexistência em
    # que o unseal (D4) sobrescreveria o envelope recém-importado. Chave
    # postada não abre o selo local → recusa genérica (R2).
    if meta.sealed_any():
        report = meta.unseal_all(aes_key)
        if report["failed"]:
            raise PermissionError(VAULT_MISMATCH)

    if not validate_bundle_key(src, aes_key):
        # Mensagem GENÉRICA (R2 do mestre): não discrimina salt/senha/fase
        raise PermissionError(VAULT_MISMATCH)
    return import_bundle(src, None, confirm=True)


@router.post("/restore-backup", status_code=204)
async def setup_restore(
    bundle: UploadFile,
    aes_key_b64: str = Form(...),
    session_id: str = Depends(get_session_id),
):
    """Valida manifest + prova TODOS os `.aes` + restaura.

    A sentinela fica INVALIDADA no fim (`import_bundle`): a chave importada
    pode divergir — o reconfirm padrão do unlock nasce no próximo login, e
    aí sim, setup terminado, o comportamento 409/401 padrão reassume.
    """
    try:
        aes_key = base64.b64decode(aes_key_b64, validate=True)
        if len(aes_key) != 32:
            raise ValueError
    except Exception as e:
        raise HTTPException(400, "Chave AES inválida: deve ser base64 de 32 bytes") from e

    data = await bundle.read()
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "bundle.tar.gz"
        src.write_bytes(data)
        try:
            summary = await asyncio.to_thread(_restore_bundle, src, aes_key)
        except PermissionError as e:
            raise HTTPException(409, str(e))
        except (tarfile.TarError, ValueError, OSError) as e:
            log.warning("setup/restore-backup recusado: %s", e)
            raise HTTPException(400, f"Falha na restauração: {e}")
    log.info(
        "Backup restaurado via setup: aes_manager=%s aes_real=%s",
        summary.get("aes_manager"), summary.get("aes_real"),
    )
