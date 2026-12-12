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

_STRENGTH_MESSAGE = (
    "Senha fraca: use pelo menos 10 caracteres misturando tipos "
    "(letras, números, símbolos), sem partes óbvias."
)


def check_master_strength(pwd: bytes) -> str | None:
    """Razão legível quando a senha é recusada; None quando aceita."""
    try:
        text = pwd.decode("utf-8")
    except UnicodeDecodeError:
        return _STRENGTH_MESSAGE
    if len(text) < MIN_LENGTH:
        return f"Use pelo menos {MIN_LENGTH} caracteres."
    classes = sum(
        bool(re.search(pattern, text))
        for pattern in (r"[a-z]", r"[A-Z]", r"[0-9]", r"[^A-Za-z0-9]")
    )
    if classes < MIN_CLASSES:
        return "Misture tipos de caractere (letras, números, símbolos)."
    lower = text.lower()
    if any(common in lower for common in COMMON):
        return "Evite senhas comuns ou partes óbvias (ex.: senha, 123456)."
    return None
