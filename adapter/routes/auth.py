import asyncio
import base64
import math
import time
from datetime import UTC, datetime, timedelta

import bcrypt
import jwt
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, field_validator

from adapter.dependencies import (
    get_current_session,
    get_session_id,
    get_session_payload,
    get_session_store,
)
from adapter.session_store import SecureSessionStore
from pwm.config import get_settings

router = APIRouter(prefix="/api/auth", tags=["auth"])

SESSION_COOKIE = "pwm_session"

# 409 do /unlock no fluxo automático (auto-unlock pós-login) quando ainda não
# existe sentinel: o usuário confirma a senha mestre UMA vez na tela dedicada
# e o canário nasce com a chave certa. Texto aprovado pelo usuário —
# docs/misc-one-pass-tp-rule-them-all.md §3.3.
FIRST_RUN_CONFIRM_MESSAGE = (
    "Por favor, reinsira a senha para teste de criptografia. Antes de "
    "criptografar os arquivos de configuração e seus dados de navegação."
    "OBS.: isso garante que você não perca seus dados, e só será "
    "requisitada nessa primeira execução."
)

# Throttle do login (PA-09): o bind é loopback, mas qualquer processo/usuário
# local alcança a porta. "Consecutivas" = reset no sucesso; o bloqueio dobra
# até o teto. Estado em RAM: um restart zera (serviço single-user).
LOGIN_MAX_FAILURES = 5
LOGIN_BLOCK_BASE_SECONDS = 30
LOGIN_BLOCK_MAX_SECONDS = 900
_login_failures = 0
_login_blocked_until = 0.0
_login_block_seconds = float(LOGIN_BLOCK_BASE_SECONDS)


def _now() -> float:
    return time.monotonic()


def _reset_login_throttle() -> None:
    global _login_failures, _login_blocked_until, _login_block_seconds
    _login_failures = 0
    _login_blocked_until = 0.0
    _login_block_seconds = float(LOGIN_BLOCK_BASE_SECONDS)


def _record_login_failure() -> None:
    global _login_failures, _login_blocked_until, _login_block_seconds
    _login_failures += 1
    if _login_failures >= LOGIN_MAX_FAILURES:
        _login_blocked_until = _now() + _login_block_seconds
        _login_block_seconds = min(
            _login_block_seconds * 2, LOGIN_BLOCK_MAX_SECONDS
        )


class LoginRequest(BaseModel):
    password: str


def _key_is_replaceable(aes_key: bytes) -> bool:
    """Sentinela substituível só quando NADA depende da chave de pages do DB."""
    from pwm import db

    if not db.db_file_encrypted():
        return True
    return db.key_opens_database(db.derive_db_key(aes_key))


def _local_db_rejects_key(aes_key: bytes) -> bool:
    """True quando o DB em repouso é cifrado e a chave NÃO o abre."""
    from pwm import db

    if not db.db_file_encrypted():
        return False
    return not db.key_opens_database(db.derive_db_key(aes_key))


class UnlockRequest(BaseModel):
    aes_key_b64: str
    # false = fluxo automático pós-login (senha única); true = confirmação
    # explícita na tela de unlock (é o que pode criar o sentinel).
    confirmed: bool = True
    # Confirmação para substituir sentinela órfã (plano v1 §4.3/D3): sentinel
    # divergente com 0 `.aes` — a sentinela não protege nada efetivo, então
    # pode nascer de novo em segunda tentativa explícita.
    replace_sentinel: bool = False

    @field_validator("aes_key_b64")
    @classmethod
    def validate_key(cls, v: str) -> str:
        try:
            key = base64.b64decode(v, validate=True)
            if len(key) != 32:
                raise ValueError
        except Exception:  # noqa: BLE001 — qualquer falha de b64/tamanho = chave inválida
            raise ValueError("Chave AES inválida: deve ser base64 de 32 bytes")
        return v


def _session_token(session_id: str, ttl_seconds: int) -> str:
    """JWT HS256 para a sessão; `exp` é a janela atual (v4: 15 min)."""
    from pwm.security import get_jwt_secret

    return jwt.encode(
        {
            "sub": session_id,
            "exp": datetime.now(UTC) + timedelta(seconds=ttl_seconds),
        },
        get_jwt_secret(),
        algorithm="HS256",
    )


def _set_session_cookie(response: Response, token: str, ttl_seconds: int) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        token,
        httponly=True,
        samesite="strict",
        secure=False,  # secure=True em prod com HTTPS
        max_age=ttl_seconds,
        path="/",
    )


def issue_session(response: Response) -> str:
    """Cria sessão + cookie JWT — usada pelo login e pelo bootstrap do
    onboarding (web-first-run: /api/setup/initialize precisa de sessão
    ANTES de existir hash para logar)."""
    store = get_session_store()
    session_id = store.create_session()
    # ES-D4: prazo único (JWT + cookie + chave no store) vem das Settings.
    ttl_seconds = get_settings().session_ttl_seconds
    _set_session_cookie(response, _session_token(session_id, ttl_seconds), ttl_seconds)
    return session_id


@router.get("/session")
async def session_info(payload: dict = Depends(get_session_payload)):
    """Tempo restante da sessão, relativo (ES-D5).

    A UI agenda a expiração proativa com `expires_in` — sem depender do
    relógio do browser nem de polling. `ceil` garante >= 1 em token vivo
    (zero aqui viraria loop de checagem no cliente).
    """
    exp = payload.get("exp")
    if not isinstance(exp, (int, float)):
        raise HTTPException(401, "Token inválido")
    remaining = math.ceil(exp - datetime.now(UTC).timestamp())
    return {"expires_in": max(1, remaining)}


class RenewRequest(BaseModel):
    # O mínimo é informativo (UI mostra "faltam X min"); a renovação v4
    # sempre abre uma nova janela de 15 min. Sem teto absoluto entre janelas.
    min_remaining_seconds: int = Field(600, ge=1, le=3600)


@router.post("/renew")
async def renew_session(
    body: RenewRequest,
    response: Response,
    session_id: str = Depends(get_current_session),
    store: SecureSessionStore = Depends(get_session_store),
) -> dict:
    """Renova a janela da sessão sem trocar a chave (v4).

    Mesmo `sub`/chave; novo JWT/cookie e TTL no store. Se a sessão já
    expirou, 401 e a UI pede re-login. O gate de atenção de 10 min é do
    cliente ("Continuar"); o POST da troca chama este endpoint em silêncio.
    """
    ttl = int(get_settings().session_ttl_seconds)
    if not store.renew(session_id, ttl):
        raise HTTPException(401, "Sessão expirada — entre novamente.")
    _set_session_cookie(response, _session_token(session_id, ttl), ttl)
    return {
        "expires_in": ttl,
        "extended": True,
        "min_remaining_seconds": body.min_remaining_seconds,
    }


@router.post("/login")
async def login(body: LoginRequest, response: Response):
    settings = get_settings()

    if not settings.admin_password_hash:
        raise HTTPException(500, "ADMIN_PASSWORD_HASH não configurado. Rode 'pwm init'.")

    now = _now()
    if now < _login_blocked_until:
        retry = max(1, math.ceil(_login_blocked_until - now))
        raise HTTPException(
            429,
            "Muitas tentativas de login. Aguarde e tente de novo.",
            headers={"Retry-After": str(retry)},
        )

    try:
        # bcrypt é CPU-bound: fora do event loop (uma tentativa bloqueava o
        # loop por ~0,3 s, inclusive o SSE do apply).
        valid = await asyncio.to_thread(
            bcrypt.checkpw,
            body.password.encode(),
            settings.admin_password_hash.encode(),
        )
    except Exception:  # noqa: BLE001 — hash malformado nunca deve derrubar o server
        valid = False

    if not valid:
        _record_login_failure()
        raise HTTPException(401, "Senha incorreta")

    _reset_login_throttle()
    issue_session(response)
    return {"status": "ok"}


@router.post("/unlock")
async def unlock(
    body: UnlockRequest,
    session_id: str = Depends(get_session_id),
    store: SecureSessionStore = Depends(get_session_store),
):
    """Armazena a chave AES derivada no browser (senha única — §2.2 do doc).

    Usa get_session_id (JWT only): neste ponto a chave AINDA não existe no
    store. A chave só é gravada após passar pelo sentinel:

    - sentinel existe  → verify ok: grava/204; falha: 401 (não grava);
    - sem sentinel     → confirmed: PROVA a chave contra os `.aes` existentes
                         (ou contra o DB cifrado quando não há `.aes`) e só
                         então cria o sentinel + grava/204;
                         automático: 409 com a mensagem de primeira execução.

    docs/fix-vault-key-mismatch.md §2: o sentinel se valida contra ele mesmo,
    então a confirmação explícita é o único momento em que dá para recusar
    uma senha que não abre o cofre — e ela recusa ANTES de `create_sentinel`
    e ANTES de `store.set_key` (nem sentinel envenenado, nem chave errada
    na RAM). Sem `.aes` (instalação nova) o fluxo é o de sempre.
    """
    from pwm.vault import (
        ARCHIVE_KEY_MISMATCH,
        SENTINEL_MISMATCH,
        archived_profiles,
        create_sentinel,
        invalidate_sentinel,
        key_opens_any_archive,
        sentinel_exists,
        verify_sentinel,
    )

    aes_key = base64.b64decode(body.aes_key_b64)
    if await asyncio.to_thread(sentinel_exists):
        if not await asyncio.to_thread(verify_sentinel, aes_key):
            archives = await asyncio.to_thread(archived_profiles)
            if not archives:
                # Sentinela órfã (plano v1 §4.3/D3): 0 `.aes` — mas com DB
                # cifrado em repouso, a chave precisa ABRIR O DB (Fase 2 do
                # mestre: a sentinela não substitui a chave do cofre). Só
                # quando NADA protegido por aquela chave existe (0 `.aes` E
                # DB ausente/plaintext) a sentinela é órfã de verdade.
                if not _key_is_replaceable(aes_key):
                    raise HTTPException(401, "Senha mestre incorreta.")
                if not body.replace_sentinel:
                    raise HTTPException(
                        status_code=409,
                        detail={"message": SENTINEL_MISMATCH, "replacable": True},
                    )
                await asyncio.to_thread(invalidate_sentinel)
                await asyncio.to_thread(create_sentinel, aes_key)
            else:
                raise HTTPException(401, "Senha mestre incorreta.")
    elif body.confirmed:
        archives = await asyncio.to_thread(archived_profiles)
        if archives:
            if not await asyncio.to_thread(
                key_opens_any_archive, aes_key, archives
            ):
                raise HTTPException(409, ARCHIVE_KEY_MISMATCH)
        elif await asyncio.to_thread(_local_db_rejects_key, aes_key):
            # 0 `.aes` não significa "qualquer chave serve": o DB cifrado é
            # a única prova restante. Sem isto um typo criaria um sentinel
            # envenenado e a senha correta seria recusada depois.
            raise HTTPException(401, "Senha mestre incorreta.")
        await asyncio.to_thread(create_sentinel, aes_key)
    else:
        # v4: sentinel ausente pode ser uma manutenção interrompida (o
        # switch remove o sentinel antes do rekey). A mensagem genérica de
        # first-run confundiria; o DB decide qual mestra abre o cofre.
        from pwm import maintenance

        marker = maintenance.read_marker() or {}
        if marker.get("state") in maintenance.RECOVERY_STATES:
            raise HTTPException(
                409,
                "Manutenção interrompida. Informe a senha mestra que abre o "
                "banco: se o rekey já concluiu, é a mestra NOVA; se não, é a "
                "anterior. O sentinel será recriado para essa chave.",
            )
        raise HTTPException(409, FIRST_RUN_CONFIRM_MESSAGE)

    store.set_key(session_id, aes_key)
    # F2.2: com a chave na RAM, roda o warm-up que o boot FS-mode adiou —
    # deriva db_key (HKDF), migra o DB para cipher (F2.1) e executa
    # imports/sync/flags/watcher. Nunca derruba o unlock em si.
    from adapter.warmup import post_unlock_warmup

    await asyncio.to_thread(post_unlock_warmup, aes_key)
    return Response(status_code=204)
