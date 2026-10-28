"""Extração e validação de sessão centralizada.

Hierarquia de dependências (corrige o deadlock do fluxo original):
  get_session_payload  → valida o JWT e devolve o payload (base das demais)
  get_session_id       → valida APENAS o JWT (usado pelo próprio /unlock,
                         que roda ANTES de qualquer chave existir)
  get_current_session  → JWT válido + chave derivada presente
  get_aes_key          → JWT válido + chave em bytes (endpoints protegidos)
"""
import jwt
from fastapi import Depends, HTTPException
from fastapi.security import APIKeyCookie

from adapter.session_store import SecureSessionStore
from pwm.config import get_settings

# Singleton global (process-level), TTL vem das Settings
_session_store = SecureSessionStore(ttl_seconds=get_settings().session_ttl_seconds)


def get_session_store() -> SecureSessionStore:
    return _session_store


cookie_scheme = APIKeyCookie(name="pwm_session", auto_error=False)


def get_session_payload(token: str = Depends(cookie_scheme)) -> dict:
    """Valida apenas o JWT e devolve o payload decodificado.

    Base de `get_session_id` e do `GET /auth/session`, que precisa do `exp`
    para informar o tempo restante à UI (expiração proativa).
    """
    if not token:
        raise HTTPException(401, "Não autenticado")

    # Fase 6: segredo dedicado; aceita o hash admin apenas como compat de
    # tokens emitidos antes da migração (até expirarem).
    from pwm.security import get_jwt_secret

    settings = get_settings()
    candidates = [get_jwt_secret()]
    if settings.admin_password_hash:
        candidates.append(settings.admin_password_hash)

    payload = None
    for secret in candidates:
        try:
            payload = jwt.decode(token, secret, algorithms=["HS256"])
            break
        except jwt.ExpiredSignatureError:
            raise HTTPException(401, "Sessão expirada")
        except jwt.InvalidTokenError:
            continue
    if payload is None:
        raise HTTPException(401, "Token inválido")
    return payload


def get_session_id(payload: dict = Depends(get_session_payload)) -> str:
    """Valida apenas o JWT e retorna o session id (sub)."""
    session_id = payload.get("sub")
    if not session_id or not isinstance(session_id, str):
        raise HTTPException(401, "Token inválido")
    return session_id


def get_current_session(session_id: str = Depends(get_session_id)) -> str:
    """Sessão válida COM chave derivada já armazenada."""
    if get_session_store().get_key(session_id) is None:
        raise HTTPException(401, "Chave não derivada para esta sessão")
    return session_id


def get_aes_key(session_id: str = Depends(get_session_id)) -> bytes:
    """Dependência para endpoints que precisam da chave AES."""
    key = get_session_store().get_key(session_id)
    if key is None:
        raise HTTPException(403, "Chave mestre não disponível. Faça unlock.")
    return key
