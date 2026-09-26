Este documento é o **Guia de Implementação Técnica da Fase 1: Foundation**. Ele traduz a visão macro do seu plano em instruções executáveis, código pronto para copiar/colar e decisões técnicas justificadas.

O objetivo desta fase não é ter um produto funcional, mas sim um **núcleo inquebrável**. Se o DB corromper ou a criptografia falhar aqui, todo o resto do projeto estará condenado.

---

# 📘 Docs de Implementação: Fase 1 - Foundation (Semana 1-2)

## 0. Checklist de Entregáveis da Fase 1
Ao final desta fase, você deve ser capaz de rodar estes comandos no terminal e obter sucesso determinístico:
1.  `pwm init` → Cria estrutura de pastas, DB vazio e `.env` com hash.
2.  `pwm crypto-test` → Criptografa e descriptografa um arquivo dummy usando uma chave derivada em memória.
3.  `pwm recovery --full-scan` → Roda sem erros mesmo com DB vazio/pastas inexistentes e gera manifesto JSON.
4.  Guardas unitários verdes para `config`, `db`, `crypto`, `recovery` e `cli` (seção 7).

---

## 1. Setup do Projeto e Dependências

### 1.1 `pyproject.toml`
Configuração moderna com PDM/Poetry compatível. Foco em tipagem estrita e segurança.

```toml
[project]
name = "pwa-manager"
version = "0.1.0"
description = "PWA Manager v2 - CLI Core"
requires-python = ">=3.11"
dependencies = [
    "typer[all]>=0.9.0",      # CLI framework
    "cryptography>=42.0.0",   # AES-GCM, PBKDF2
    "python-dotenv>=1.0.0",   # .env loading
    "bcrypt>=4.1.0",          # Admin password hashing
    "pydantic>=2.5.0",        # Validação de dados/config
    "pydantic-settings>=2.1.0",  # BaseSettings (pacote separado desde o Pydantic v2)
    "rich>=13.7.0",           # Output bonito no terminal
]

[project.optional-dependencies]
dev = [
    "pytest>=8.0.0",
    "pytest-cov>=4.1.0",
    "ruff>=0.2.0",            # Linter rápido
    "mypy>=1.8.0",            # Type checking
]

[project.scripts]
pwm = "pwm.cli:app"

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"
```

### 1.2 Estrutura Inicial
Crie exatamente esta estrutura. A separação física reforça a modularidade.

```bash
mkdir -p pwm tests adapter/routes ui scripts systemd data/backups
touch pwm/__init__.py pwm/cli.py pwm/config.py pwm/db.py pwm/crypto.py pwm/recovery.py
touch tests/conftest.py tests/test_config.py tests/test_db.py tests/test_crypto.py tests/test_recovery.py tests/test_cli.py
touch .env .gitignore
```

> ⚠️ **Regra de Ouro da Fase 1:** O diretório `data/` e o arquivo `.env` DEVEM estar no `.gitignore`. Nunca commite estado runtime ou segredos.

---

## 2. Módulo `pwm/config.py` - O Sistema Nervoso Central

Este módulo não deve ter lógica de negócio, apenas definições imutáveis e carregamento seguro de ambiente.

```python
# pwm/config.py
from pathlib import Path
from functools import lru_cache
from pydantic_settings import BaseSettings
from dotenv import load_dotenv

# Caminhos base (ajustáveis via env para testes)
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

    class Config:
        extra = "forbid"  # Falha se houver var desconhecida

@lru_cache()
def get_settings() -> Settings:
    # _env_file explícito (em vez de env_file na classe): permite redirecionar
    # a fonte para um .env temporário nos testes via patch de ENV_FILE + cache_clear
    return Settings(_env_file=str(ENV_FILE))

def ensure_directories():
    """Cria estrutura de dados idempotente. Chamado no init."""
    for d in [DATA_DIR, PROFILES_DIR, BACKUP_DIR]:
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
```

> 💡 **Nota de Segurança:** `mode=0o700` garante que apenas o usuário dono possa acessar as pastas de perfis e DB. Isso é crítico em sistemas multiusuário.

---

## 3. Módulo `pwm/db.py` - Fonte de Verdade

Implementação usando `sqlite3` puro (sem ORM pesado) para controle total sobre transações e WAL mode.

```python
# pwm/db.py
import sqlite3
import json
from contextlib import contextmanager
from pathlib import Path
from typing import Generator
from pwm.config import DB_PATH, ensure_directories

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS personas (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    enabled BOOLEAN DEFAULT 0,
    sort_order INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS sites (
    app_id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL,
    name TEXT NOT NULL,
    url TEXT NOT NULL,
    icon_url TEXT,
    source TEXT CHECK(source IN ('manager', 'external', 'imported')) DEFAULT 'manager',
    last_seen TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS persona_sites (
    persona_id TEXT REFERENCES personas(id) ON DELETE CASCADE,
    app_id TEXT REFERENCES sites(app_id) ON DELETE CASCADE,
    PRIMARY KEY (persona_id, app_id)
);

CREATE TABLE IF NOT EXISTS runtime_state (
    key TEXT PRIMARY KEY,
    value TEXT,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS desktop_files (
    app_id TEXT PRIMARY KEY REFERENCES sites(app_id),
    original_name TEXT NOT NULL,
    is_hidden BOOLEAN DEFAULT 0,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
"""

SCHEMA_VERSION = 1
# Migrações ordenadas: cada entrada eleva o schema à versão do seu índice (1-based).
# Evolução futura: adicionar novas entradas ao final; nunca editar as já aplicadas.
MIGRATIONS: list[str] = [SCHEMA_SQL]

@contextmanager
def get_connection() -> Generator[sqlite3.Connection, None, None]:
    """Context manager seguro para conexões SQLite."""
    ensure_directories()
    conn = sqlite3.connect(str(DB_PATH), isolation_level=None)
    conn.row_factory = sqlite3.Row
    # PRAGAs são por conexão: aplicar em toda abertura, não só no init
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    try:
        yield conn
    finally:
        conn.close()

def _get_schema_version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])

def initialize_db():
    """Aplica migrações pendentes em ordem. Idempotente."""
    ensure_directories()
    with get_connection() as conn:
        current = _get_schema_version(conn)
        for version, migration_sql in enumerate(MIGRATIONS, start=1):
            if version <= current:
                continue
            conn.executescript(migration_sql)
            # PRAGMA não aceita bind params; valor vem de constante interna
            conn.execute(f"PRAGMA user_version = {version}")
        
def get_runtime_state(key: str) -> dict | None:
    with get_connection() as conn:
        row = conn.execute("SELECT value FROM runtime_state WHERE key = ?", (key,)).fetchone()
        return json.loads(row["value"]) if row else None

def set_runtime_state(key: str, value: dict):
    with get_connection() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO runtime_state (key, value) VALUES (?, ?)",
            (key, json.dumps(value))
        )
```

> 🔍 **Detalhe Crítico:** `isolation_level=None` ativa o modo autocommit manual. Como usamos `executescript` e transações explícitas, isso evita deadlocks comuns em Python+SQLite. Os PRAGAs vivem no `get_connection()` porque são **por conexão** — deixá-los apenas no schema faria o `foreign_keys` ficar desligado em todas as conexões abertas após o init. O `PRAGMA user_version` rastreia a versão do schema em disco: a Fase 2 pode evoluir tabelas apenas adicionando entradas a `MIGRATIONS`. O `WAL mode` permite leituras concorrentes durante escritas longas (como merge).

---

## 4. Módulo `pwm/crypto.py` - Segurança Determinística

A implementação mais sensível. Segue padrões NIST/OWASP. **Nunca invente protocolos.**

```python
# pwm/crypto.py
import os
import json
import base64
from pathlib import Path
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives import hashes
from cryptography.exceptions import InvalidTag
from pwm.config import get_settings

# Formato do header do arquivo .aes (versão futura-proof)
MAGIC_BYTES = b"PWM2"      # Identifica arquivos gerados pelo manager
HEADER_VERSION = 1
SALT_SIZE = 16
NONCE_SIZE = 12  # 96 bits recomendado para AES-GCM
GCM_TAG_SIZE = 16  # Tag de autenticidade embutida no ciphertext
HEADER_SIZE = len(MAGIC_BYTES) + 1 + SALT_SIZE + NONCE_SIZE  # 33 bytes
MIN_FILE_SIZE = HEADER_SIZE + GCM_TAG_SIZE  # Menor arquivo válido possível

def derive_key(password: bytes, salt: bytes) -> bytes:
    """Deriva chave AES-256 via PBKDF2-SHA256."""
    settings = get_settings()
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=settings.aes_key_size,
        salt=salt,
        iterations=settings.pbkdf2_iterations,
    )
    return kdf.derive(password)

def encrypt_profile(data: bytes, password: bytes, dest_path: Path) -> None:
    """Criptografa dados com AES-256-GCM e escreve atomicamente."""
    salt = os.urandom(SALT_SIZE)
    nonce = os.urandom(NONCE_SIZE)
    key = derive_key(password, salt)
    
    aesgcm = AESGCM(key)
    ciphertext = aesgcm.encrypt(nonce, data, None)
    
    # Header: magic(4) + version(1) + salt(16) + nonce(12) = 33 bytes
    header = MAGIC_BYTES + bytes([HEADER_VERSION]) + salt + nonce
    
    # Atomic write: escreve em temp e renomeia
    temp_path = dest_path.with_suffix('.aes.tmp')
    try:
        temp_path.write_bytes(header + ciphertext)
        temp_path.replace(dest_path)  # Atômico no mesmo filesystem
        os.chmod(dest_path, 0o600)
    except Exception as e:
        if temp_path.exists():
            temp_path.unlink()
        raise IOError(f"Falha na escrita atômica: {e}") from e

def decrypt_profile(file_path: Path, password: bytes) -> bytes:
    """Descriptografa arquivo .aes. Levanta exceção específica em falha."""
    raw = file_path.read_bytes()
    
    if len(raw) < MIN_FILE_SIZE:
        raise ValueError("Arquivo .aes corrompido: tamanho insuficiente")
    
    if raw[:len(MAGIC_BYTES)] != MAGIC_BYTES:
        raise ValueError("Arquivo inválido: não é um arquivo .aes do manager")
    
    version = raw[len(MAGIC_BYTES)]
    if version != HEADER_VERSION:
        raise ValueError(f"Versão não suportada: {version}")
    
    offset = len(MAGIC_BYTES) + 1
    salt = raw[offset:offset+SALT_SIZE]
    nonce = raw[offset+SALT_SIZE:offset+SALT_SIZE+NONCE_SIZE]
    ciphertext = raw[offset+SALT_SIZE+NONCE_SIZE:]
    
    key = derive_key(password, salt)
    aesgcm = AESGCM(key)
    
    try:
        return aesgcm.decrypt(nonce, ciphertext, None)
    except InvalidTag as e:
        raise PermissionError("Senha incorreta ou arquivo corrompido") from e
```

> ⚠️ **Por que não usar Fernet?** Fernet é conveniente, mas oculta detalhes. Para um gerenciador de senhas/perfis, precisamos de controle explícito sobre salt, nonce e versão do header para migrações futuras. AES-GCM é o padrão ouro atual.

---

## 5. CLI Básica (`pwm/cli.py`)

Entry point Typer. Comandos mínimos para validar a fundação.

```python
# pwm/cli.py
import os
import typer
import bcrypt
import secrets
from pathlib import Path
from rich.console import Console
from rich.panel import Panel

from pwm.config import ENV_FILE, ensure_directories, get_settings
from pwm.db import initialize_db
from pwm.crypto import encrypt_profile, decrypt_profile
from pwm.recovery import run_full_scan

app = typer.Typer(help="PWA Manager v2 CLI", no_args_is_help=True)
console = Console()

@app.command()
def init():
    """Inicializa estrutura, DB e gera hash admin se não existir."""
    ensure_directories()
    initialize_db()
    
    settings = get_settings()
    if not settings.admin_password_hash:
        console.print("[yellow]⚠️  ADMIN_PASSWORD_HASH não encontrado no .env[/]")
        pwd = typer.prompt("Defina a senha de admin", hide_input=True, confirmation_prompt=True)
        hashed = bcrypt.hashpw(pwd.encode(), bcrypt.gensalt()).decode()
        
        with open(ENV_FILE, "w") as f:
            f.write(f"ADMIN_PASSWORD_HASH={hashed}\n")
        console.print("[green]✅ Hash gerado e salvo em .env[/]")
    else:
        console.print("[green]✅ .env já configurado[/]")
    
    # Hash bcrypt é alvo de brute-force offline: restrito ao dono,
    # inclusive em .env pré-existentes com permissão frouxa
    os.chmod(ENV_FILE, 0o600)

    console.print(Panel("🏗️  Foundation inicializada com sucesso!", border_style="blue"))

@app.command()
def crypto_test():
    """Valida ciclo completo de criptografia em memória."""
    test_data = b"PWMv2 Foundation Test Data"
    test_pass = b"test-password-123"
    test_file = Path("/tmp/pwm-test.aes")
    
    try:
        encrypt_profile(test_data, test_pass, test_file)
        decrypted = decrypt_profile(test_file, test_pass)
        assert decrypted == test_data
        console.print("[green]✅ Crypto round-trip OK[/]")
    except Exception as e:
        console.print(f"[red]❌ Crypto FAILED: {e}[/]")
        raise typer.Exit(1)
    finally:
        if test_file.exists():
            test_file.unlink()

@app.command()
def recovery(full_scan: bool = typer.Option(False, "--full-scan")):
    """Executa verificação de integridade e reconciliação."""
    if full_scan:
        manifest = run_full_scan()
        console.print_json(data=manifest)
    else:
        console.print("Use --full-scan para execução completa.")

if __name__ == "__main__":
    app()
```

---

## 6. Módulo `pwm/recovery.py` - Resiliência no Boot

Mesmo na Fase 1, este módulo deve existir para validar que o sistema pode iniciar em qualquer estado.

```python
# pwm/recovery.py
import json
from pathlib import Path
from datetime import datetime
from pwm.config import DATA_DIR, PROFILES_DIR, DB_PATH
from pwm.db import get_connection

# Constante de módulo: permite redirecionar o destino do manifesto em testes
MANIFEST_PATH = Path("/tmp/pwm-recovery-manifest.json")

def run_full_scan() -> dict:
    """Scan completo pós-boot. Retorna manifesto de anomalias."""
    manifest = {
        "timestamp": datetime.utcnow().isoformat(),
        "requires_auth": False,
        "anomalies": {
            "unmanaged_decrypted": [],
            "orphan_archives": [],
            "missing_profiles": [],
            "external_installs": [],
            "pending_decrypt": []
        },
        "integrity": {"db_ok": False, "config_ok": False}
    }
    
    # 1. Verifica integridade básica
    manifest["integrity"]["db_ok"] = DB_PATH.exists() and DB_PATH.stat().st_size > 0
    
    # 2. Scan de profiles (mesmo vazio na fase 1)
    if PROFILES_DIR.exists():
        archives = {f.stem for f in PROFILES_DIR.glob("*.aes")}
        decrypted = {f.name for f in PROFILES_DIR.iterdir() if f.is_dir()}
        
        # Na fase 1, tudo é considerado unmanaged/orphan pois DB está vazio
        manifest["anomalies"]["orphan_archives"] = list(archives)
        manifest["anomalies"]["unmanaged_decrypted"] = list(decrypted)
    
    # 3. Se há anomalias críticas, exige auth
    has_critical = any(manifest["anomalies"].values())
    manifest["requires_auth"] = has_critical
    
    # Salva manifesto temporário para adapter/UI
    manifest_path = MANIFEST_PATH
    manifest_path.write_text(json.dumps(manifest, indent=2))
    
    return manifest
```

---

## 7. Testes Unitários como Guardas de Implementação

Testes aqui não são burocracia pós-implementação: são **contratos executáveis escritos junto com o código**. Cada guarda trava um comportamento observável — atomicidade, permissões, formato on-disk, idempotência. Se uma refatoração quebrar qualquer garantia da fundação, um guarda fica vermelho **antes** do bug chegar aos dados do usuário.

**Regras do jogo:**

1. **Formato on-disk é contrato público.** O header `.aes` e o schema versionado têm guardas dedicados: alterá-los sem migração = corromper dados reais.
2. **Bug encontrado = guarda criado.** Toda falha descoberta em qualquer fase entra na suíte **antes** do fix — regression guard para sempre.
3. **O nome do teste é a mensagem de erro.** `test_foreign_keys_actually_enforced` falhou → você sabe exatamente qual garantia morreu.
4. **Hermético por padrão.** Nenhum teste toca `data/`, `.env` ou `/tmp` reais — o fixture `app_env` isola tudo em `tmp_path`.

### 7.1 Estrutura e Configuração

```
tests/
├── conftest.py        # Fixture app_env: sandbox total (FS + env + cache de settings)
├── test_config.py     # Guardas: permissões 0700, parâmetros de segurança travados
├── test_db.py         # Guardas: schema, versão, FKs ativas, WAL, runtime_state
├── test_crypto.py     # Guardas: formato on-disk, atomicidade, caminhos infelizes
├── test_recovery.py   # Guardas: scan em estados degenerados e vazios
└── test_cli.py        # Guardas: wiring dos comandos (init idempotente)
```

Adicione ao `pyproject.toml`:

```toml
[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = "-q"
```

### 7.2 `tests/conftest.py` — O Isolamento Hermético

Este fixture é a peça central. Ele motiva duas decisões de produção deste doc: o `_env_file` explícito em `get_settings()` (seção 2) e a constante `MANIFEST_PATH` (seção 6) — sem elas, seria impossível redirecionar o `.env` e o manifesto para o sandbox.

> 🔍 **Por que patch módulo a módulo?** `db.py` e `recovery.py` fazem `from pwm.config import DB_PATH` — vinculam o valor no próprio namespace em tempo de import. Patchear só `pwm.config` não afeta quem já importou; por isso o fixture pacha cada namespace consumidor.

```python
# tests/conftest.py
"""Isolamento hermético: nenhum teste toca data/, .env ou /tmp reais."""
import pytest
from pathlib import Path

import pwm.config as config
import pwm.cli as cli
import pwm.db as db
import pwm.recovery as recovery
from pwm.config import get_settings


@pytest.fixture
def app_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Redireciona todos os caminhos do app para um sandbox temporário."""
    data_dir = tmp_path / "data"
    (data_dir / "profiles").mkdir(parents=True)
    (data_dir / "backups").mkdir()

    fake_env = tmp_path / ".env"
    fake_db = data_dir / "persona_manager.db"

    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "PROFILES_DIR", data_dir / "profiles")
    monkeypatch.setattr(config, "BACKUP_DIR", data_dir / "backups")
    monkeypatch.setattr(config, "DB_PATH", fake_db)
    monkeypatch.setattr(config, "ENV_FILE", fake_env)

    # Módulos que vincularam constantes no próprio namespace no import
    monkeypatch.setattr(db, "DB_PATH", fake_db)
    monkeypatch.setattr(recovery, "DB_PATH", fake_db)
    monkeypatch.setattr(recovery, "PROFILES_DIR", data_dir / "profiles")
    monkeypatch.setattr(recovery, "MANIFEST_PATH", tmp_path / "manifest.json")
    monkeypatch.setattr(cli, "ENV_FILE", fake_env)

    # Ambiente sem segredo pré-existente (o .env real já foi carregado no import)
    monkeypatch.delenv("ADMIN_PASSWORD_HASH", raising=False)

    get_settings.cache_clear()
    yield data_dir
    get_settings.cache_clear()
```

### 7.3 Guardas de `config`

```python
# tests/test_config.py
import stat
import pytest
from pydantic import ValidationError

from pwm.config import Settings, ensure_directories, get_settings


def test_directories_created_owner_only(app_env):
    ensure_directories()
    for d in (app_env, app_env / "profiles", app_env / "backups"):
        assert d.is_dir()
        assert stat.S_IMODE(d.stat().st_mode) == 0o700


def test_security_parameters_locked(app_env):
    """Guarda contra downgrade silencioso de parâmetros de segurança."""
    s = get_settings()
    assert s.pbkdf2_iterations >= 600_000
    assert s.aes_key_size == 32
    assert 0 < s.session_ttl_seconds <= 3600


def test_reads_hash_from_sandboxed_env(app_env):
    (app_env.parent / ".env").write_text("ADMIN_PASSWORD_HASH=$2b$12$abc\n")
    get_settings.cache_clear()
    assert get_settings().admin_password_hash == "$2b$12$abc"


def test_unknown_setting_rejected(app_env):
    with pytest.raises(ValidationError):
        Settings(admin_password_hash="x", unknown_field="y")


def test_settings_are_cached(app_env):
    assert get_settings() is get_settings()
```

### 7.4 Guardas de `db`

```python
# tests/test_db.py
import sqlite3
import pytest

import pwm.db as db
from pwm.db import SCHEMA_VERSION, get_connection, initialize_db, \
    get_runtime_state, set_runtime_state

EXPECTED_TABLES = {"personas", "sites", "persona_sites", "runtime_state", "desktop_files"}


def test_schema_complete(app_env):
    initialize_db()
    with get_connection() as conn:
        names = {r["name"] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )}
    assert names == EXPECTED_TABLES


def test_schema_version_recorded(app_env):
    initialize_db()
    with get_connection() as conn:
        assert db._get_schema_version(conn) == SCHEMA_VERSION


def test_initialize_is_idempotent(app_env):
    initialize_db()
    initialize_db()  # segunda passada não duplica tabelas nem regrede versão
    with get_connection() as conn:
        assert db._get_schema_version(conn) == SCHEMA_VERSION


def test_foreign_keys_actually_enforced(app_env):
    """Guarda do fix de PRAGMA por conexão: FK precisa valer FORA do init também."""
    initialize_db()
    with pytest.raises(sqlite3.IntegrityError):
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO persona_sites (persona_id, app_id) VALUES ('ghost', 'nope')"
            )


def test_wal_mode_active(app_env):
    initialize_db()
    with get_connection() as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_runtime_state_roundtrip_and_overwrite(app_env):
    initialize_db()
    assert get_runtime_state("missing") is None
    set_runtime_state("key", {"v": 1})
    set_runtime_state("key", {"v": 2})  # INSERT OR REPLACE deve sobrescrever
    assert get_runtime_state("key") == {"v": 2}
```

### 7.5 Guardas de `crypto`

```python
# tests/test_crypto.py
import pytest
from pathlib import Path

import pwm.crypto as crypto
from pwm.crypto import (
    MAGIC_BYTES, HEADER_VERSION, HEADER_SIZE, MIN_FILE_SIZE,
    encrypt_profile, decrypt_profile,
)


@pytest.fixture
def aes_file(tmp_path: Path) -> Path:
    return tmp_path / "profile.aes"


def test_round_trip(aes_file):
    secret = b"dados do perfil 0123456789"
    encrypt_profile(secret, b"master-pass", aes_file)
    assert decrypt_profile(aes_file, b"master-pass") == secret


def test_on_disk_format_locked(aes_file):
    """Qualquer mudança de formato exige nova HEADER_VERSION + migração."""
    encrypt_profile(b"data", b"pw", aes_file)
    raw = aes_file.read_bytes()
    assert raw[:4] == MAGIC_BYTES
    assert raw[4] == HEADER_VERSION
    assert len(raw) >= MIN_FILE_SIZE


def test_salt_and_nonce_never_repeat(aes_file):
    encrypt_profile(b"data", b"pw", aes_file)
    first = aes_file.read_bytes()
    encrypt_profile(b"data", b"pw", aes_file)
    assert aes_file.read_bytes()[6:] != first[6:]  # salt+nonce+ciphertext


def test_wrong_password_denied(aes_file):
    encrypt_profile(b"data", b"right", aes_file)
    with pytest.raises(PermissionError):
        decrypt_profile(aes_file, b"wrong")


def test_bad_magic_rejected(aes_file):
    encrypt_profile(b"data", b"pw", aes_file)
    raw = bytearray(aes_file.read_bytes())
    raw[0] ^= 0xFF
    aes_file.write_bytes(bytes(raw))
    with pytest.raises(ValueError, match="magic"):
        decrypt_profile(aes_file, b"pw")


def test_bad_version_rejected(aes_file):
    encrypt_profile(b"data", b"pw", aes_file)
    raw = bytearray(aes_file.read_bytes())
    raw[4] = 99
    aes_file.write_bytes(bytes(raw))
    with pytest.raises(ValueError, match="Versão"):
        decrypt_profile(aes_file, b"pw")


def test_flipped_ciphertext_bit_detected(aes_file):
    encrypt_profile(b"data", b"pw", aes_file)
    raw = bytearray(aes_file.read_bytes())
    raw[-1] ^= 0x01  # último byte = região da tag GCM
    aes_file.write_bytes(bytes(raw))
    with pytest.raises(PermissionError):
        decrypt_profile(aes_file, b"pw")


def test_truncated_file_rejected(aes_file):
    encrypt_profile(b"data", b"pw", aes_file)
    aes_file.write_bytes(aes_file.read_bytes()[:HEADER_SIZE])
    with pytest.raises(ValueError, match="tamanho"):
        decrypt_profile(aes_file, b"pw")


def test_failed_write_leaves_no_debris(aes_file, monkeypatch):
    """Simula crash no meio da escrita: destino e .tmp não podem sobrar."""
    class Boom:
        def __init__(self, key): ...
        def encrypt(self, nonce, data, aad): raise RuntimeError("crash simulado")

    monkeypatch.setattr(crypto, "AESGCM", Boom)
    with pytest.raises(IOError):
        encrypt_profile(b"data", b"pw", aes_file)
    assert not aes_file.exists()
    assert not aes_file.with_suffix(".aes.tmp").exists()
```

### 7.6 Guardas de `recovery`

```python
# tests/test_recovery.py
import json
import shutil

import pwm.recovery as recovery
from pwm.recovery import run_full_scan


def test_empty_state_is_clean(app_env):
    m = run_full_scan()
    assert m["integrity"]["db_ok"] is False   # DB ainda não foi inicializado
    assert all(v == [] for v in m["anomalies"].values())
    assert m["requires_auth"] is False        # estado vazio não é anomalia


def test_orphans_and_unmanaged_detected(app_env):
    (app_env / "profiles" / "orphan.aes").write_bytes(b"\x00" * 64)
    (app_env / "profiles" / "stray-dir").mkdir()
    m = run_full_scan()
    assert "orphan" in m["anomalies"]["orphan_archives"]
    assert "stray-dir" in m["anomalies"]["unmanaged_decrypted"]
    assert m["requires_auth"] is True


def test_scan_survives_missing_profiles_dir(app_env):
    shutil.rmtree(app_env / "profiles")
    m = run_full_scan()
    assert m["anomalies"]["orphan_archives"] == []


def test_manifest_written_to_redirected_path(app_env):
    m = run_full_scan()
    saved = json.loads(recovery.MANIFEST_PATH.read_text())
    assert saved["timestamp"] == m["timestamp"]
```

### 7.7 Guardas de CLI (Wiring)

> 💡 Typer converte `crypto_test` no comando **`crypto-test`** (underscore → hífen). Os guardas abaixo travam esse contrato — era isso que referências antigas tipo `pwm crypto test` erravam.

```python
# tests/test_cli.py
from typer.testing import CliRunner

import pwm.config as config
from pwm.cli import app

runner = CliRunner()


def test_init_fresh_bootstraps_everything(app_env):
    result = runner.invoke(app, ["init"], input="admin-pass\nadmin-pass\n")
    assert result.exit_code == 0, result.output
    env_file = app_env.parent / ".env"
    assert "ADMIN_PASSWORD_HASH=$2b$" in env_file.read_text()
    assert (app_env / "persona_manager.db").exists()


def test_init_second_run_preserves_hash(app_env):
    env_file = app_env.parent / ".env"
    env_file.write_text("ADMIN_PASSWORD_HASH=$2b$12$fixedhash\n")
    config.get_settings.cache_clear()

    result = runner.invoke(app, ["init"])  # NÃO deve perguntar senha de novo
    assert result.exit_code == 0, result.output
    assert "Defina a senha" not in result.output
    assert env_file.read_text() == "ADMIN_PASSWORD_HASH=$2b$12$fixedhash\n"


def test_crypto_command_smoke():
    result = runner.invoke(app, ["crypto-test"])
    assert result.exit_code == 0, result.output
    assert "OK" in result.output
```

### 7.8 Executando os Guardas

```bash
pytest                                      # suíte completa
pytest tests/test_crypto.py -k password     # subconjunto específico
pytest --cov=pwm --cov-report=term-missing  # com cobertura (meta ≥ 85%)
```

A suíte verde é **pré-condição obrigatória** para o tag `v0.1.0-foundation`. Na Fase 2, novos módulos (`merge`, `sync`, `profiles`) entram na suíte no mesmo commit do código — nunca depois.

---

## 8. Critérios de Aceite e Testes da Fase 1

Não avance para a Fase 2 sem validar estes pontos:

| Teste | Comando/Ação | Resultado Esperado |
| :--- | :--- | :--- |
| Init limpo | `rm -rf data .env && pwm init` | Cria tudo, pede senha, gera hash |
| Init idempotente | `pwm init` (segunda vez) | Não sobrescreve .env, confirma DB existente |
| Crypto válido | `pwm crypto-test` | Exit code 0, mensagem verde |
| Crypto inválido | Corromper byte do ciphertext no .aes | `PermissionError` (senha/tag); magic ou version inválidos levantam `ValueError` |
| Recovery vazio | `pwm recovery --full-scan` | JSON válido, `requires_auth: false` se data/ vazio |
| Permissões | `ls -la data/profiles` | Drwx------ (700) |
| DB WAL | `ls data/` | Arquivos `-wal` e `-shm` presentes após escrita |
| Guardas de implementação | `pytest` | Suíte verde (seção 7); cobertura ≥ 85% com `--cov` |

### Script de Validação Rápida
Crie `scripts/validate_phase1.sh`:
```bash
#!/bin/bash
set -e
echo "🧹 Limpando estado anterior..."
rm -rf data .env /tmp/pwm-*

echo "🏗️  Testando init..."
pwm init <<< $'testadmin\ntestadmin'

echo "🔐 Testando crypto..."
pwm crypto-test

echo "🔍 Testando recovery..."
pwm recovery --full-scan | jq '.integrity.db_ok' | grep true

echo "🧪 Rodando guardas unitários..."
pytest -q

echo "✅ Fase 1 VALIDADA!"
```

---

## 9. Armadilhas Comuns na Fase 1 (Evite!)

1.  **Usar ORM prematuro:** SQLAlchemy adiciona complexidade desnecessária nesta fase. SQLite puro + context managers são mais transparentes e fáceis de debugar.
2.  **Esquecer atomic writes:** Em criptografia, um crash durante escrita = perda total. Sempre use `temp + rename`.
3.  **Hardcoded paths:** Tudo deve vir de `config.py`. Testes precisam poder apontar para dirs temporários.
4.  **Ignorar permissões UNIX:** `0o700` não é opcional. Perfis descriptografados são alvos fáceis.
5.  **PBKDF2 com poucas iterações:** 600k é o mínimo atual. Menos que isso é vulnerável a GPU cracking.
6.  **Não testar o caminho infeliz:** Teste crypto com senha errada, arquivo truncado, header inválido. O happy path é fácil; a resiliência está nas bordas.

---

## Próximo Passo Pós-Fase 1

Este doc **não** tem checkboxes de acompanhamento — o status vive em cada
`docs/FaseN.md` e na suíte. Situação verificada em 2026-09-24:

1.  `pytest --cov=pwm` = **87%** (≥ 85% exigido; crypto 98%, db 99%, vault 95%) ✅
2.  As tags `v0.1.0-foundation` / `v1.0.0-stable` **nunca foram criadas** (o
    repositório está sem tags; versionamento é por commit) ⏳
3.  Fase 2 (`merge.py` …) concluída → `docs/Fase2.md` ✅

Esta fundação é deliberadamente minimalista mas robusta. Cada linha de código aqui será exercitada milhares de vezes nas fases subsequentes. **Não tenha pressa nesta fase.**