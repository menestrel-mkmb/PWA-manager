import os
from pathlib import Path
from functools import lru_cache

from dotenv import load_dotenv
from pydantic_settings import BaseSettings, SettingsConfigDict

# Caminhos base (ajustáveis via patch nos testes)
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
PROFILES_DIR = DATA_DIR / "profiles"
BACKUP_DIR = DATA_DIR / "backups"
DB_PATH = DATA_DIR / "persona_manager.db"
ENV_FILE = BASE_DIR / ".env"

# Carrega .env explicitamente
load_dotenv(ENV_FILE)


class Settings(BaseSettings):
    """Configurações carregadas de variáveis de ambiente/.env"""

    admin_password_hash: str = ""
    pbkdf2_iterations: int = 600_000  # OWASP 2024 recommendation
    aes_key_size: int = 32            # 256 bits
    session_ttl_seconds: int = 900    # 15 min

    model_config = SettingsConfigDict(extra="forbid")  # Falha se houver var desconhecida


@lru_cache()
def get_settings() -> Settings:
    # _env_file explícito (em vez de env_file na classe): permite redirecionar
    # a fonte para um .env temporário nos testes via patch de ENV_FILE + cache_clear
    return Settings(_env_file=str(ENV_FILE))


def ensure_directories():
    """Cria estrutura de dados idempotente. Chamado no init."""
    for d in [DATA_DIR, PROFILES_DIR, BACKUP_DIR]:
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(d, 0o700)  # Endurece pastas pré-existentes com permissão frouxa
