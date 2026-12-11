import os
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from pydantic_settings import BaseSettings, SettingsConfigDict

from pwm import external

# Caminhos base — override por env permite sandbox de subprocessos
# (testes de caos) sem monkeypatch: PWM_DATA_DIR/PWM_PROFILES_DIR/PWM_DB_PATH
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("PWM_DATA_DIR", str(BASE_DIR / "data")))
PROFILES_DIR = Path(os.environ.get("PWM_PROFILES_DIR", str(DATA_DIR / "profiles")))
BACKUP_DIR = Path(os.environ.get("PWM_BACKUP_DIR", str(DATA_DIR / "backups")))
DB_PATH = Path(os.environ.get("PWM_DB_PATH", str(DATA_DIR / "persona_manager.db")))
ENV_FILE = Path(os.environ.get("PWM_ENV_FILE", str(BASE_DIR / ".env")))
# Descritor NÃO-secreto do cofre (salt/KDF). Co-locado aos profiles para
# permitir recuperação em outra máquina apenas com senha + arquivos. Fase 6.
VAULT_PATH = Path(os.environ.get("PWM_VAULT_PATH", str(DATA_DIR / "vault.json")))
# Sentinel da chave (canário de verificação do unlock — senha única).
# Ciphertext AES-GCM minúsculo sob a vault key: permite verificar a chave
# derivada sem guardar a senha. docs/misc-one-pass-tp-rule-them-all.md §2.1.
SENTINEL_PATH = Path(
    os.environ.get("PWM_SENTINEL_PATH", str(DATA_DIR / "key-sentinel.aes"))
)
# Fase 7: arquivos (.aes) dos profiles REAIS do firefoxpwa, mantidos sob
# data/ para entrarem no bundle de rescue (desacoplados do firefoxpwa).
REAL_ARCHIVE_DIR = Path(
    os.environ.get("PWM_REAL_ARCHIVE_DIR", str(DATA_DIR / "real-profiles"))
)

# Config viva do FFPWA, comparada pelo sync. Raiz única dos stores de host
# (`PWM_EXTERNAL_HOME`) + override fino (`PWM_LIVE_CONFIG`) resolvidos em
# pwm.external (ES-D1/ES-D2); re-export aqui preserva os binds
# `from pwm.config import LIVE_CONFIG_PATH` (sync/recovery) — E2.
LIVE_CONFIG_PATH = external.live_config_path()

# Carrega .env explicitamente
load_dotenv(ENV_FILE)


class Settings(BaseSettings):
    """Configurações carregadas de variáveis de ambiente/.env"""

    admin_password_hash: str = ""
    pbkdf2_iterations: int = 600_000  # OWASP 2024 recommendation
    aes_key_size: int = 32            # 256 bits
    session_ttl_seconds: int = 900    # 15 min

    model_config = SettingsConfigDict(extra="forbid")  # Falha se houver var desconhecida


@lru_cache
def get_settings() -> Settings:
    # _env_file explícito (em vez de env_file na classe): permite redirecionar
    # a fonte para um .env temporário nos testes via patch de ENV_FILE + cache_clear
    return Settings(_env_file=str(ENV_FILE))


# --------------------------------------------------------------- admin hash
# Ciclo v3 (plano change-master-password-cycle-v2 §3.3): a troca da senha de
# administrador vive aqui para servir CLI e rotas com o MESMO código (a
# escrita é o .env inteiro — arquivo de propósito único, já era assim no
# primeiro-run `_write_admin_hash`).


def _persist_admin_hash(hashed: str) -> None:
    """Escrita única do ADMIN_PASSWORD_HASH (0600) + cache-clear."""
    ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
    ENV_FILE.write_text(f"ADMIN_PASSWORD_HASH={hashed}\n")
    os.chmod(ENV_FILE, 0o600)
    # load_dotenv já exportou o hash antigo para o processo: sem atualizar o
    # ambiente, Settings (que lê env antes do .env) devolveria o hash velho
    # até o restart.
    os.environ["ADMIN_PASSWORD_HASH"] = hashed
    get_settings.cache_clear()


MAX_BCRYPT_BYTES = 72


def validate_admin_password(password: str) -> None:
    """bcrypt só aceita 72 BYTES (não caracteres); multibyte estoura."""
    if len(password.encode("utf-8")) > MAX_BCRYPT_BYTES:
        raise ValueError(
            "Senha muito longa: o máximo é 72 bytes (não caracteres)."
        )


def overwrite_admin_hash(password: str) -> None:
    """Sobrescreve ADMIN_PASSWORD_HASH (0600). A prova da senha admin ATUAL
    é responsabilidade do chamador (bcrypt.checkpw antes de chamar)."""
    import bcrypt

    validate_admin_password(password)
    hashed = bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()
    _persist_admin_hash(hashed)


def restore_admin_hash(hashed: str) -> None:
    """Restaura um hash bcrypt já calculado (env.bak do backup pré-troca).

    Preserva outras linhas do `.env` (se existirem); grava 0600 e atualiza o
    ambiente/cache para o processo atual.
    """
    if not hashed or not hashed.startswith(("$2a$", "$2b$", "$2y$")):
        raise ValueError("Hash de admin inválido no env.bak.")
    lines: list[str] = []
    if ENV_FILE.exists():
        try:
            lines = [
                line
                for line in ENV_FILE.read_text(encoding="utf-8").splitlines()
                if not line.startswith("ADMIN_PASSWORD_HASH=")
            ]
        except OSError:
            lines = []
    lines.append(f"ADMIN_PASSWORD_HASH={hashed}")
    ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.chmod(ENV_FILE, 0o600)
    os.environ["ADMIN_PASSWORD_HASH"] = hashed
    get_settings.cache_clear()


def ensure_directories():
    """Cria estrutura de dados idempotente. Chamado no init."""
    for d in [DATA_DIR, PROFILES_DIR, BACKUP_DIR, REAL_ARCHIVE_DIR]:
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(d, 0o700)  # Endurece pastas pré-existentes com permissão frouxa
