Este documento é o **Guia de Implementação Técnica da Fase 1: Foundation**. Ele traduz a visão macro do seu plano em instruções executáveis, código pronto para copiar/colar e decisões técnicas justificadas.

O objetivo desta fase não é ter um produto funcional, mas sim um **núcleo inquebrável**. Se o DB corromper ou a criptografia falhar aqui, todo o resto do projeto estará condenado.

---

# 📘 Docs de Implementação: Fase 1 - Foundation (Semana 1-2)

## 0. Checklist de Entregáveis da Fase 1
Ao final desta fase, você deve ser capaz de rodar estes comandos no terminal e obter sucesso determinístico:
1.  `pwm init` → Cria estrutura de pastas, DB vazio e `.env` com hash.
2.  `pwm crypto test` → Criptografa e descriptografa um arquivo dummy usando uma chave derivada em memória.
3.  `pwm recovery --full-scan` → Roda sem erros mesmo com DB vazio/pastas inexistentes e gera manifesto JSON.
4.  Testes unitários passando para `db`, `crypto` e `config`.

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
mkdir -p pwm/{tests} adapter routes ui scripts systemd data/backups
touch pwm/__init__.py pwm/cli.py pwm/config.py pwm/db.py pwm/crypto.py pwm/recovery.py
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
        env_file = str(ENV_FILE)
        extra = "forbid"  # Falha se houver var desconhecida

@lru_cache()
def get_settings() -> Settings:
    return Settings()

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
    manifest_path = Path("/tmp/pwm-recovery-manifest.json")
    manifest_path.write_text(json.dumps(manifest, indent=2))
    
    return manifest
```

---

## 7. Critérios de Aceite e Testes da Fase 1

Não avance para a Fase 2 sem validar estes pontos:

| Teste | Comando/Ação | Resultado Esperado |
| :--- | :--- | :--- |
| Init limpo | `rm -rf data .env && pwm init` | Cria tudo, pede senha, gera hash |
| Init idempotente | `pwm init` (segunda vez) | Não sobrescreve .env, confirma DB existente |
| Crypto válido | `pwm crypto test` | Exit code 0, mensagem verde |
| Crypto inválido | Corromper byte do ciphertext no .aes | `PermissionError` (senha/tag); magic ou version inválidos levantam `ValueError` |
| Recovery vazio | `pwm recovery --full-scan` | JSON válido, `requires_auth: false` se data/ vazio |
| Permissões | `ls -la data/profiles` | Drwx------ (700) |
| DB WAL | `ls data/` | Arquivos `-wal` e `-shm` presentes após escrita |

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
pwm crypto test

echo "🔍 Testando recovery..."
pwm recovery --full-scan | jq '.integrity.db_ok' | grep true

echo "✅ Fase 1 VALIDADA!"
```

---

## 8. Armadilhas Comuns na Fase 1 (Evite!)

1.  **Usar ORM prematuro:** SQLAlchemy adiciona complexidade desnecessária nesta fase. SQLite puro + context managers são mais transparentes e fáceis de debugar.
2.  **Esquecer atomic writes:** Em criptografia, um crash durante escrita = perda total. Sempre use `temp + rename`.
3.  **Hardcoded paths:** Tudo deve vir de `config.py`. Testes precisam poder apontar para dirs temporários.
4.  **Ignorar permissões UNIX:** `0o700` não é opcional. Perfis descriptografados são alvos fáceis.
5.  **PBKDF2 com poucas iterações:** 600k é o mínimo atual. Menos que isso é vulnerável a GPU cracking.
6.  **Não testar o caminho infeliz:** Teste crypto com senha errada, arquivo truncado, header inválido. O happy path é fácil; a resiliência está nas bordas.

---

## Próximo Passo Pós-Fase 1

Quando todos os testes acima passarem consistentemente:
1.  Faça commit taggeado como `v0.1.0-foundation`
2.  Revise este doc e marque checkboxes concluídos
3.  Inicie **Fase 2: Core Logic** começando por `merge.py` (depende diretamente do DB e crypto validados aqui)

Esta fundação é deliberadamente minimalista mas robusta. Cada linha de código aqui será exercitada milhares de vezes nas fases subsequentes. **Não tenha pressa nesta fase.**