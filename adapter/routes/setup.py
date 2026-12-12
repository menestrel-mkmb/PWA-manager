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

from fastapi import APIRouter, Depends, Form, Response, UploadFile
from pydantic import BaseModel, Field

from adapter.dependencies import get_session_id
from adapter.errors import ApiError
from adapter.routes.auth import issue_session
from pwm.logging_config import get_logger

log = get_logger("setup")

router = APIRouter(prefix="/api/setup", tags=["setup"])

VAULT_MISMATCH = "salt ou senha mestra incorreta ou ausente"


def _setup_state() -> dict:
    """Snapshot do estado do cofre — única fonte da visão de saúde (P1)."""
    from pwm.config import PROFILES_DIR, REAL_ARCHIVE_DIR, get_settings
    from pwm.vault import load_vault, read_vault_state, sentinel_exists

    try:
        vault_state = read_vault_state()
    except Exception:  # noqa: BLE001 — virgem (sem tabela) ou DB cifrado
        # em repouso (pré-unlock, DatabaseLockedError): a fase `vault.*` não é
        # legível sem chave — S9 (retomada do switch) só é consultada
        # pós-unlock, quando o DB está aberto.
        vault_state = None

    return {
        "vault_present": load_vault() is not None,
        "sentinel_present": sentinel_exists(),
        "admin_hash_present": bool(get_settings().admin_password_hash),
        "archives": {
            "manager": len(list(PROFILES_DIR.glob("*.aes")))
            if PROFILES_DIR.exists() else 0,
            "real": len(list(REAL_ARCHIVE_DIR.glob("*.aes")))
            if REAL_ARCHIVE_DIR.exists() else 0,
        },
        "vault_state": vault_state,
    }


def _aes_total(state: dict) -> int:
    return state["archives"]["manager"] + state["archives"]["real"]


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
            raise ValueError("bundle has no vault.json") from e
        fh = tar.extractfile(member)
        if fh is None:
            raise ValueError("vault.json is unreadable in the bundle")
        vault = json.loads(fh.read().decode("utf-8"))
    return {
        "salt_b64": vault["salt_b64"],
        "iterations": vault.get("iterations", 600_000),
        "format": manifest.get("format"),
        "version": manifest.get("version"),
        "aes_manager": manifest.get("aes_manager", 0),
        "aes_real": manifest.get("aes_real", 0),
    }


async def _spool_upload(bundle: UploadFile, dest: Path) -> None:
    """Grava o upload em disco por chunks (nunca o bundle inteiro na RAM)."""
    with dest.open("wb") as out:
        while chunk := await bundle.read(1024 * 1024):
            out.write(chunk)


@router.post("/inspect")
async def setup_inspect(
    bundle: UploadFile,
    session_id: str = Depends(get_session_id),
) -> dict:
    """Lê manifest/vault do bundle e devolve os parâmetros de derivação."""
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "bundle.tar.gz"
        await _spool_upload(bundle, src)
        try:
            payload = await asyncio.to_thread(_peek_bundle, src)
        except (tarfile.TarError, ValueError, KeyError, OSError) as e:
            log.warning("setup/inspect recusado: %s", e)
            raise ApiError(
                400, "setup.bundle_invalid", params={"error": str(e)}
            ) from e
    return payload


def _restore_bundle(src: Path, aes_key: bytes) -> dict:
    """Prova TODOS os `.aes` e importa; erro → ValueError com motivo."""
    from pwm import db, meta
    from pwm.vault import (
        archived_profiles,
        import_bundle,
        key_opens_any_archive,
        validate_bundle_key,
    )

    # PA-12: o bundle traz vault.json, mas NUNCA o DB local nem os `.aes`
    # locais que ele não substitui. A chave postada precisa abrir o que fica.
    local_archives = archived_profiles()
    if local_archives and not key_opens_any_archive(aes_key, local_archives):
        raise PermissionError(VAULT_MISMATCH)
    if db.db_file_encrypted() and not db.key_opens_database(
        db.derive_db_key(aes_key)
    ):
        raise PermissionError(VAULT_MISMATCH)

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
        raise ApiError(400, "setup.aes_key_invalid") from e

    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "bundle.tar.gz"
        await _spool_upload(bundle, src)
        try:
            summary = await asyncio.to_thread(_restore_bundle, src, aes_key)
        except PermissionError as e:
            raise ApiError(409, "setup.vault_mismatch") from e
        except (tarfile.TarError, ValueError, OSError) as e:
            log.warning("setup/restore-backup recusado: %s", e)
            raise ApiError(
                400, "setup.restore_failed", params={"error": str(e)}
            ) from e
    log.info(
        "Backup restaurado via setup: aes_manager=%s aes_real=%s",
        summary.get("aes_manager"), summary.get("aes_real"),
    )


# ---------------------------------------------------------------------------
# Onboarding (web-first-run, plano web-first-run Fase B): o login não existe
# ANTES de uma senha (cookie JWT só nascia no /auth/login) — o bootstrap
# resolve o ovo-e-galinha autorizado APENAS nos estados não-logáveis.
# ---------------------------------------------------------------------------


class PasswordBody(BaseModel):
    # Medidor de força roda no cliente; no servidor: piso + teto bcrypt (72 B).
    admin_password: str = Field(..., min_length=8, max_length=72)


def _validate_password(password: str) -> None:
    """Piso/teto do bcrypt (72 BYTES) antes de criar cofre/gravar hash."""
    from pwm.config import validate_admin_password

    try:
        validate_admin_password(password)
    except ValueError as e:
        raise ApiError(400, "setup.password_too_long") from e


def _write_admin_hash(password: str) -> None:
    """Grava ADMIN_PASSWORD_HASH (0600) — nunca sobrescreve hash existente."""
    from pwm.config import get_settings

    if get_settings().admin_password_hash:
        raise ApiError(409, "setup.admin_already_set")
    _validate_password(password)
    try:
        from pwm.config import overwrite_admin_hash

        overwrite_admin_hash(password)
    except ValueError as e:
        raise ApiError(
            400, "setup.password_invalid", params={"error": str(e)}
        ) from e


def _classify_bootstrap(state: dict) -> str:
    """Matriz §2 do plano: onboarding | admin_reset | blocked (ou 401)."""
    if state["admin_hash_present"]:
        # S2/S7/S8: config existe (ou é só o hash) — login normal, stateless.
        raise ApiError(401, "setup.password_already_set")
    aes = _aes_total(state)
    if state["vault_present"]:
        # S3 (sentinela = cripto íntegra) ou S4 (0 `.aes`, sentinela nasce
        # no unlock confirmado) → reset de admin; S5 (sentinela faltando com
        # `.aes`) → bloqueado (nunca avançar sobre dado criptografado).
        if state["sentinel_present"] or aes == 0:
            return "admin_reset"
        return "blocked"
    # S1 (virgem) → onboarding; S6 (`.aes` sem cofre) → bloqueado.
    return "onboarding" if aes == 0 else "blocked"


@router.post("/bootstrap")
async def setup_bootstrap(response: Response) -> dict:
    """Primeiro acesso sem senha: classifica o estado e (quando acionável)
    emite a sessão JWT — o cliente nunca deriva/senha sem ela.

    `blocked` sai SEM cookie: o guia é exibido, mas nada é autorizado.
    """
    state = await asyncio.to_thread(_setup_state)
    mode = _classify_bootstrap(state)
    if mode != "blocked":
        issue_session(response)
        log.info("bootstrap onboarding: modo=%s", mode)
    return {"mode": mode, "state": state}


@router.post("/initialize")
async def setup_initialize(
    body: PasswordBody,
    response: Response,
    session_id: str = Depends(get_session_id),
) -> dict:
    """S1: cria cofre (salt) + hash admin + sessão — a senha mestra NUNCA
    sai do browser: o cliente deriva localmente e chama /auth/unlock
    (confirmed) para nascer a sentinela.

    Ordem cofre→hash: falha parcial deixa estado recuperável via
    `admin_reset` (S4), nunca hash órfão com cofre faltando.
    """
    state = await asyncio.to_thread(_setup_state)
    if state["admin_hash_present"]:
        raise ApiError(409, "setup.already_initialized")
    if state["vault_present"]:
        raise ApiError(409, "setup.vault_already_exists")
    if _aes_total(state) > 0:
        # Nunca gerar salt novo sob `.aes` (invariante v1 F1/F2).
        raise ApiError(409, "setup.vault_mismatch")

    # Antes de criar o cofre: senha inválida não pode deixar estado parcial.
    _validate_password(body.admin_password)

    from pwm.config import get_settings
    from pwm.vault import VaultMissingError, load_or_create_vault

    try:
        created = await asyncio.to_thread(load_or_create_vault)
    except VaultMissingError as e:
        raise ApiError(409, "setup.vault_mismatch") from e
    _write_admin_hash(body.admin_password)
    issue_session(response)
    log.info("first-run initialize: vault + admin hash criados")
    return {
        "status": "ok",
        "state": await asyncio.to_thread(_setup_state),
        "crypto_params": {
            "iterations": int(created.get("iterations", 600_000)),
            "hash": "SHA-256",
            "key_size": get_settings().aes_key_size,
            "salt_b64": created["salt_b64"],
        },
    }


@router.post("/admin-password")
async def setup_admin_password(
    body: PasswordBody,
    session_id: str = Depends(get_session_id),
) -> dict:
    """S3/S4: só o hash admin (cofre já existe; cripto íntegra ou 0 `.aes`).
    A senha mestra continua sendo a antiga — zero-knowledge preservado.
    """
    state = await asyncio.to_thread(_setup_state)
    if state["admin_hash_present"]:
        raise ApiError(409, "setup.admin_already_set")
    if not state["vault_present"]:
        raise ApiError(409, "setup.no_vault")
    if not state["sentinel_present"] and _aes_total(state) > 0:
        # S5: `.aes` sem sentinela = estado de restore incompleto.
        raise ApiError(409, "setup.vault_mismatch")
    _write_admin_hash(body.admin_password)
    log.info("admin password bootstrap (vault já existente)")
    return {"status": "ok"}
