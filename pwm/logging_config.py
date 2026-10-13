"""Logging estruturado centralizado (CLI + adapter).

Regra de ouro: NUNCA logar senhas, chaves AES ou conteúdo de perfis —
apenas metadados (IDs, tamanhos, timestamps, status).
"""
import logging
import os
import sys
from logging.handlers import RotatingFileHandler


def setup_logging(level: str | None = None) -> None:
    """Configura root+pwm loggers. Idempotente (force=True).

    - stderr sempre; arquivo rotacionado (3x1MB) em DATA_DIR quando existir.
    - nível via argumento ou env PWM_LOG_LEVEL (padrão INFO).
    """
    from pwm.config import DATA_DIR

    level = (level or os.environ.get("PWM_LOG_LEVEL", "INFO")).upper()

    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]

    # Lazy: só anexa file handler se o diretório de dados já existir
    # (evita criar data/ como efeito colateral de --help)
    log_file = DATA_DIR / "pwm.log"
    if DATA_DIR.exists():
        handlers.append(
            RotatingFileHandler(
                log_file, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
            )
        )

    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
        handlers=handlers,
        force=True,
    )

    # Bibliotecas verbosas em nível de WARNING
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("cryptography").setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    """Logger de módulo padronizado (pwm.crypto, pwm.session, ...)."""
    return logging.getLogger(f"pwm.{name}" if not name.startswith("pwm") else name)
