import base64
from datetime import UTC, datetime, timedelta

import bcrypt
import jwt
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, field_validator

from adapter.dependencies import get_session_id, get_session_store
from adapter.session_store import SecureSessionStore
from pwm.config import get_settings

router = APIRouter(prefix="/api/auth", tags=["auth"])

SESSION_COOKIE = "pwm_session"
JWT_TTL_MINUTES = 15
COOKIE_MAX_AGE_SECONDS = JWT_TTL_MINUTES * 60


class LoginRequest(BaseModel):
    password: str


class UnlockRequest(BaseModel):
    aes_key_b64: str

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


@router.post("/login")
async def login(body: LoginRequest, response: Response):
    settings = get_settings()

    if not settings.admin_password_hash:
        raise HTTPException(500, "ADMIN_PASSWORD_HASH não configurado. Rode 'pwm init'.")

    try:
        valid = bcrypt.checkpw(
            body.password.encode(),
            settings.admin_password_hash.encode(),
        )
    except Exception:  # noqa: BLE001 — hash malformado nunca deve derrubar o server
        valid = False

    if not valid:
        raise HTTPException(401, "Senha incorreta")

    store = get_session_store()
    session_id = store.create_session()

    # Fase 6: segredo dedicado (aleatório, no runtime_state) em vez do hash admin
    from pwm.security import get_jwt_secret

    token = jwt.encode(
        {
            "sub": session_id,
            "exp": datetime.now(UTC) + timedelta(minutes=JWT_TTL_MINUTES),
        },
        get_jwt_secret(),
        algorithm="HS256",
    )

    response.set_cookie(
        SESSION_COOKIE,
        token,
        httponly=True,
        samesite="strict",
        secure=False,  # secure=True em prod com HTTPS
        max_age=COOKIE_MAX_AGE_SECONDS,
        path="/",
    )
    return {"status": "ok"}


@router.post("/unlock")
async def unlock(
    body: UnlockRequest,
    session_id: str = Depends(get_session_id),
    store: SecureSessionStore = Depends(get_session_store),
):
    """Armazena chave AES derivada no browser. Usa get_session_id (JWT only):
    neste ponto a chave AINDA não existe no store."""
    aes_key = base64.b64decode(body.aes_key_b64)
    store.set_key(session_id, aes_key)
    return Response(status_code=204)
