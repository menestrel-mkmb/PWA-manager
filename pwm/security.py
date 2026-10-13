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
    initialize_db()  # idempotente: garante a tabela runtime_state
    state = get_runtime_state(JWT_SECRET_KEY)
    if state and state.get("value"):
        return str(state["value"])

    secret = base64.b64encode(os.urandom(32)).decode()
    set_runtime_state(JWT_SECRET_KEY, {"value": secret})
    log.info("Novo segredo JWT gerado")
    return secret
