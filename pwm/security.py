"""Segredos server-side (Fase 6, hardening).

O JWT passa a usar um segredo dedicado, gerado aleatoriamente e persistido
no `runtime_state` do DB (nunca no `vault.json`, que é exportado em bundles
de rescue e por definição não guarda segredos).
"""
import base64
import os

from pwm.db import get_runtime_state, initialize_db, set_runtime_state
from pwm.logging_config import get_logger

log = get_logger("security")

JWT_SECRET_KEY = "jwt_secret"


def get_jwt_secret() -> str:
    """Retorna (criando na primeira vez) o segredo de assinatura do JWT."""
    from pwm.config import get_settings
    from pwm.db import DatabaseLockedError

    try:
        initialize_db()  # idempotente: garante a tabela runtime_state
        state = get_runtime_state(JWT_SECRET_KEY)
    except DatabaseLockedError:
        # FS-mode: DB cifrado em repouso sem chave na RAM. Assina/valida com
        # o hash admin (segredo pré-Fase-6) — o candidato legacy de
        # get_session_id já o aceita. Nunca cria/grava no DB fechado.
        settings = get_settings()
        if not settings.admin_password_hash:
            raise
        log.debug("DB em repouso: JWT usa hash admin (pré-unlock)")
        return settings.admin_password_hash

    if state and state.get("value"):
        return str(state["value"])

    secret = base64.b64encode(os.urandom(32)).decode()
    set_runtime_state(JWT_SECRET_KEY, {"value": secret})
    log.info("Novo segredo JWT gerado")
    return secret
