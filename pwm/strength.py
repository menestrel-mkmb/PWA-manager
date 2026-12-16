"""Teste de força de senha mestra no CLI (plano change-master-password-cycle §3).

Espelho mínimo de `ui/lib/strength.js` (web-first-run Fase C.3): a mesma
exigência mínima (≥ 10 chars, ≥ 2 classes de caractere, sem palavra comum),
sem scoring/barra — o CLI só precisa aceitar/recusar com razão legível.
"""
import re

COMMON = (
    "password", "senha", "123456", "12345678", "qwerty", "admin", "letmein",
    "welcome", "abc123", "iloveyou", "monkey", "dragon", "master", "login",
    "pwa", "manager", "firefox", "unlock", "secret", "football", "baseball",
)

MIN_LENGTH = 10
MIN_CLASSES = 2


def check_master_strength(pwd: bytes) -> str | None:
    """Código da razão quando a senha é recusada; None quando aceita."""
    try:
        text = pwd.decode("utf-8")
    except UnicodeDecodeError:
        return "strength.invalid"
    if len(text) < MIN_LENGTH:
        return "strength.too_short"
    classes = sum(
        bool(re.search(pattern, text))
        for pattern in (r"[a-z]", r"[A-Z]", r"[0-9]", r"[^A-Za-z0-9]")
    )
    if classes < MIN_CLASSES:
        return "strength.too_simple"
    lower = text.lower()
    if any(common in lower for common in COMMON):
        return "strength.common"
    return None
