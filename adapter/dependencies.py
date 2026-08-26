"""Extração e validação de sessão centralizada.

Hierarquia de dependências (corrige o deadlock do fluxo original):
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


def get_session_id(token: str = Depends(cookie_scheme)) -> str:
    """Valida apenas o JWT e retorna o session id (sub)."""
    if not token:
        raise HTTPException(401, "Não autenticado")

    settings = get_settings()
    try:
        payload = jwt.decode(token, settings.admin_password_hash, algorithms=["HS256"])
    except jwt.ExpiredSignatureError:
        raise HTTPException(401, "Sessão expirada")
    except jwt.InvalidTokenError:
        raise HTTPException(401, "Token inválido")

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
