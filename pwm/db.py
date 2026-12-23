"""SQLite como verdade do relacionamento — DUAS superfícies de driver:

- **Cipher (estado final, Fase 2 do plano mestre)**: `sqlcipher3` — páginas
  nunca plaintext em repouso; a chave de página (`db_key`) é derivada da
  vault key por HKDF (label `pwm-db`) no unlock e vive só na RAM do processo.
- **Plain (transição)**: `sqlite3` — base legada pré-migração e sandboxes de
  teste. R7 (mestre): nada de SECRETO mora aqui; a migração para cipher é
  executada no primeiro unlock pós-upgrade (F2.1), receita `sqlcipher_export`.

Ambos os caminhos de conexão preservam os PRAGAs (WAL, FK, busy_timeout).
"""
import json
import os
import sqlite3
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from sqlcipher3 import dbapi2 as cipher3

from pwm.config import DB_PATH, ensure_directories
from pwm.errors import PwmError
from pwm.logging_config import get_logger

log = get_logger("db")

# Header mágico do SQLite plaintext (offset 0). Arquivo SQLCipher tem bytes
# aleatórios aqui — este teste barato distingue os estados em disco.
SQLITE_MAGIC = b"SQLite format 3\x00"

# ---------------------------------------------------------------------------
# Guard global do ciclo de conexão (plano docs/plans/fix-abba.md, Fase 1)
# ---------------------------------------------------------------------------
# Ordem de locks documentada: _migration_lock -> _conn_guard -> _db_key_lock.
#
# `get_connection()` e TODA conexão crua do persona_manager.db passam por
# `_conn_guard`: nunca dois ciclos open/close coexistem entre threads. O ABBA
# interno do VFS do SQLCipher (close: inode-lock -> mutex-global via
# `unixIsSharingShmNode`; open: mutex-global -> inode-lock via
# `findReusableFd`) deixa de ser alcançável, independente da ordem interna.
#
# Convenção: NUNCA chamar `profile_ops()` dentro de um bloco de conexão
# (manteria `*_lock -> _conn_guard` e exigiria a ordem inversa em outro
# caminho); o aninhamento legítimo é `profile_ops -> get_connection`.
# RLock: o mesmo thread pode aninhar (ex.: `managed_persona_ids()` dentro de
# um bloco maior) sem auto-bloqueio.
_conn_guard = threading.RLock()
# Espera > isso vira WARNING pós-aquisição (observabilidade da Fase 3/F4;
# parametrizável nos testes).
_CONN_WAIT_WARN_S = 2.0

# ---------------------------------------------------------------------------
# Chave do banco (P4): subchave HKDF da vault key — nunca em disco.
# ---------------------------------------------------------------------------

_database_key: bytes | None = None
_db_key_lock = threading.RLock()


class DatabaseLockedError(PwmError, PermissionError):
    """DB cifrado em repouso e sem chave na RAM (pré-unlock).

    Herda de `PermissionError`. Superfície HTTP: 403 "unlock required"
    (contrato do FS-mode, mestre §4).
    """

    code = "vault.db_locked"
    default_message = "Encrypted database at rest: unlock required before use."

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message, code=type(self).code)


def derive_db_key(vault_key: bytes) -> bytes:
    """Subchave HKDF da vault key com domínio dedicado (`pwm-db`)."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    from pwm.config import get_settings

    return HKDF(
        algorithm=hashes.SHA256(),
        length=get_settings().aes_key_size,
        salt=None,
        info=b"pwm-db",
    ).derive(vault_key)


def set_database_key(db_key: bytes) -> None:
    """Sobrescreve a chave de páginas na RAM (pós-unlock)."""
    global _database_key
    with _db_key_lock:
        _database_key = db_key


def get_database_key() -> bytes | None:
    with _db_key_lock:
        return _database_key


def clear_database_key() -> None:
    """Wipe da RAM no lock/shutdown (o arquivo em repouso segue cifrado)."""
    global _database_key
    with _db_key_lock:
        _database_key = None


def db_file_encrypted(path: Path | None = None) -> bool:
    """True quando o arquivo do banco em disco NÃO tem header SQLite plaintext."""
    path = path or DB_PATH
    if not path.exists() or path.stat().st_size < len(SQLITE_MAGIC):
        return False
    return path.open("rb").read(len(SQLITE_MAGIC)) != SQLITE_MAGIC


def key_opens_database(db_key: bytes) -> bool:
    """True se a db_key candidata abre o DB em repouso (cursor em sqlite_master).

    Uso: sentinela órfã (plano v1 D3) — com 0 `.aes`, o DB cifrado é o resto
    do conteúdo; uma chave que não o abre NÃO é substituível pela sentinela.
    """
    with _conn_guard:
        conn = cipher3.connect(str(DB_PATH))
        try:
            conn.execute(f'PRAGMA key = "x\'{db_key.hex()}\'"')
            conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
            return True
        except Exception:  # noqa: BLE001 — binário: abre ou não
            return False
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# Schema (v1 + v2 — inalterado; a superfície de driver é a única diferença)
# ---------------------------------------------------------------------------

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

SCHEMA_VERSION = 5
# Migrações ordenadas: cada entrada eleva o schema à versão do seu índice (1-based).
# Evolução futura: adicionar novas entradas ao final; nunca editar as já aplicadas.
MIGRATIONS: list[str] = [
    SCHEMA_SQL,
    # v2 — aba Scripts (docs/plans/scripts-tab.md): catálogo de prefs declarativas.
    # Seeds aqui (INSERT OR IGNORE): rodam UMA vez — apagados pelo usuário,
    # não voltam no boot (só num restore de DB anterior à v2).
    """
CREATE TABLE IF NOT EXISTS scripts (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT DEFAULT '',
    prefs TEXT NOT NULL,
    sort_order INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

INSERT OR IGNORE INTO scripts (id, title, description, prefs, sort_order) VALUES (
    'seed-permissoes',
    'Bloquear permissões (localização, câmera, microfone, notificações)',
    'Padrão das permissões de site para BLOQUEAR: 2 = DENY_ACTION (nsIPermissionManager); 0 = perguntar. Cobre geolocalização, câmera, microfone, notificações e XR. Para liberar um PWA específico, redefina a permissão nele ou remova o script dele.',
    '[{"key":"permissions.default.geo","value":2},{"key":"permissions.default.camera","value":2},{"key":"permissions.default.microphone","value":2},{"key":"permissions.default.desktop-notification","value":2},{"key":"permissions.default.xr","value":2}]',
    1
);

INSERT OR IGNORE INTO scripts (id, title, description, prefs, sort_order) VALUES (
    'seed-cache-50mb',
    'Cache de disco limitado a 50 MB',
    'PWA de site único guarda pouca mídia: limita browser.cache.disk.capacity a 51200 KB (50 MB) — segura a pasta cache2 que chega a 1 GB.',
    '[{"key":"browser.cache.disk.capacity","value":51200}]',
    2
);
""",
    # v3 — seeds em inglês (default en-US): atualiza apenas os títulos/descrições
    # originais ainda intactos; scripts editados pelo usuário ficam como estão.
    """
UPDATE scripts SET title = 'Block permissions (location, camera, microphone, notifications)'
WHERE id = 'seed-permissoes'
  AND title = 'Bloquear permissões (localização, câmera, microfone, notificações)';
UPDATE scripts SET description = 'Default for site permissions to BLOCK: 2 = DENY_ACTION (nsIPermissionManager); 0 = ask. Covers geolocation, camera, microphone, notifications and XR. To allow a specific PWA, reset its permission or remove its script.'
WHERE id = 'seed-permissoes'
  AND description = 'Padrão das permissões de site para BLOQUEAR: 2 = DENY_ACTION (nsIPermissionManager); 0 = perguntar. Cobre geolocalização, câmera, microfone, notificações e XR. Para liberar um PWA específico, redefina a permissão nele ou remova o script dele.';
UPDATE scripts SET title = 'Disk cache limited to 50 MB'
WHERE id = 'seed-cache-50mb'
  AND title = 'Cache de disco limitado a 50 MB';
UPDATE scripts SET description = 'Single-site PWAs store little media: limits browser.cache.disk.capacity to 51200 KB (50 MB) - keeps the cache2 folder from growing to 1 GB.'
WHERE id = 'seed-cache-50mb'
  AND description = 'PWA de site único guarda pouca mídia: limita browser.cache.disk.capacity a 51200 KB (50 MB) — segura a pasta cache2 que chega a 1 GB.';
""",
    # v4 — `all`/`temp-new` deixam de existir como personas no DB: "sem
    # persona" é visão derivada e sempre ativa; vínculos sintéticos saem.
    """
DELETE FROM persona_sites WHERE persona_id IN ('all', 'temp-new');
DELETE FROM personas WHERE id IN ('all', 'temp-new');
""",
    # v5 — índice das Cópias de Quarentena (docs/plans/recovery-screen-enhance.md).
    """
CREATE TABLE IF NOT EXISTS quarantine_index (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    anomaly_type TEXT NOT NULL,
    action TEXT NOT NULL,
    origin TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    entity_name TEXT DEFAULT '',
    rel_path TEXT NOT NULL,
    key_rel_path TEXT NOT NULL,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    capsule_sha256 TEXT NOT NULL,
    acknowledged_at TEXT,
    restored_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_quarantine_group
    ON quarantine_index (anomaly_type, entity_id, created_at);
""",
]


def _apply_connection_pragmas(conn) -> None:
    """PRAGAs por conexão, iguais nos dois drivers (spike F2.0: WAL ok em SQLCipher)."""
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")


@contextmanager
def get_connection() -> Generator[Any, None, None]:
    """Context manager de conexão — driver decidido pelo estado do DISCO.

    - plaintext em disco (legado pré-F2.1): abre sem chave (leitura/escrita
      normais — Fase de transição; segredos não moram no DB).
    - cipher em disco e chave ausente: `DatabaseLockedError` (→403) — nada
      pode ler DB pré-unlock (R7).
    - cipher em disco com chave: abre com `PRAGMA key` (SQLCipher).
    """
    ensure_directories()
    wait_started = time.monotonic()
    with _conn_guard:
        waited = time.monotonic() - wait_started
        if waited > _CONN_WAIT_WARN_S:
            log.warning(
                "Waiting for _conn_guard for %.1fs (connection obtained)", waited
            )
        key = get_database_key()
        conn: Any
        # DB AUSENTE com chave na RAM (init fresh) nasce CIPHER direto — nunca
        # plaintext só para depois migrar; sem chave o comportamento é o legado.
        fresh_cipher_target = (
            DB_PATH is not None and not DB_PATH.exists() and key is not None
        )
        if db_file_encrypted() or fresh_cipher_target:
            if key is None:
                raise DatabaseLockedError()
            conn = cipher3.connect(str(DB_PATH), isolation_level=None)
            conn.row_factory = cipher3.Row  # Row do PRÓPRIO driver (mista quebra)
            key_hex = key.hex()
            conn.execute(f'PRAGMA key = "x\'{key_hex}\'"')
            _apply_connection_pragmas(conn)
        else:
            conn = sqlite3.connect(str(DB_PATH), isolation_level=None)
            conn.row_factory = sqlite3.Row
            _apply_connection_pragmas(conn)
        try:
            yield conn
        finally:
            conn.close()


def _get_schema_version(conn) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def initialize_db():
    """Aplica migrações pendentes em ordem; idempotente e cipher-aware.

    Cipher em disco sem chave (pré-unlock): levanta `DatabaseLockedError` —
    o boot FS-mode (F2.2) trata como NO-OP e a mesmo idempotente roda
    pós-unlock depois de a chave existir.
    """
    ensure_directories()
    with get_connection() as conn:
        current = _get_schema_version(conn)
        for version, migration_sql in enumerate(MIGRATIONS, start=1):
            if version <= current:
                continue
            conn.executescript(migration_sql)
            # PRAGMA não aceita bind params; valor vem de constante interna
            conn.execute(f"PRAGMA user_version = {version}")


# ---------------------------------------------------------------------------
# F2.1 — migração plaintext → SQLCipher (receita oficial: conexão no
# plaintext, ATTACH do destino cifrado com a db_key, sqlcipher_export).
# ---------------------------------------------------------------------------

_migration_lock = threading.RLock()


def migrate_db_to_cipher(vault_key: bytes) -> bool:
    """Cifra o DB em repouso. Idempotente: True só quando MIGROU de fato.

    Contrato: chamada pós-unlock (chave na RAM). Receita oficial SQLCipher
    (variante B do spike): conexão no plaintext, ATTACH do destino cifrado
    com a db_key, `sqlcipher_export('dest')`. Crash no meio → destino tmp
    removido, plaintext intocado → próximo unlock re-executa. Estado da fase
    em `runtime_state["vault"]` (`mode: "db_migration"` — R5/R6 do mestre).
    """
    with _migration_lock:
        if not DB_PATH.exists() or db_file_encrypted():
            return False

        from pwm.vault import clear_vault_state, record_vault_state

        # Ordem documentada `_migration_lock -> _conn_guard`: as conexões
        # cruas da migração nunca correm com um `get_connection()` de outra
        # thread. O guard cobre a operação inteira (é exatamente o ponto que
        # não pode ser atravessado por outro ciclo open/close).
        with _conn_guard:
            record_vault_state("db_migration", stage="export")
            db_key_hex = derive_db_key(vault_key).hex()
            dest_tmp = Path(str(DB_PATH) + ".cipher-tmp")  # mesmo fs → replace atômico
            leftovers = (
                dest_tmp,
                Path(str(dest_tmp) + "-wal"),
                Path(str(dest_tmp) + "-shm"),
            )

            try:
                for leftover in leftovers:
                    leftover.unlink(missing_ok=True)

                # Flush de WAL/shm do plaintext antes da export (evita dados só no WAL)
                plain = sqlite3.connect(str(DB_PATH))
                plain.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                plain.close()

                conn = cipher3.connect(str(DB_PATH))  # main plaintext (abre sem key)
                try:
                    user_version = conn.execute("PRAGMA user_version").fetchone()[0]
                    conn.execute(
                        f'ATTACH DATABASE ? AS dest KEY "x\'{db_key_hex}\'"',
                        (str(dest_tmp),),
                    )
                    # sqlcipher_export copia schema+dados, mas NÃO o user_version
                    conn.execute("SELECT sqlcipher_export('dest')")
                    conn.execute(f"PRAGMA dest.user_version = {user_version}")
                    conn.commit()
                finally:
                    conn.close()

                # Sanity: o destino precisa abrir como cipher e passar quick_check
                check = cipher3.connect(str(dest_tmp))
                check.execute(f'PRAGMA key = "x\'{db_key_hex}\'"')
                quick = check.execute("PRAGMA quick_check").fetchone()[0]
                check.close()
                if quick != "ok":
                    raise OSError(f"encrypted DB quick_check failed: {quick}")

                # Laterais do plaintext não podem sobreviver ao replace (poderiam
                # ser recolhidos por WAL-recovery sobre o arquivo cifrado)
                for side in (Path(str(DB_PATH) + "-wal"), Path(str(DB_PATH) + "-shm")):
                    side.unlink(missing_ok=True)
                dest_tmp.replace(DB_PATH)
                os.chmod(DB_PATH, 0o600)
                # Estado em runtime_state mora AGORA no arquivo cifrado: para
                # encerrar a fase é preciso a chave (pós-unlock, disponível).
                set_database_key(derive_db_key(vault_key))
                clear_vault_state()
            except Exception:
                for leftover in leftovers:
                    leftover.unlink(missing_ok=True)
                clear_vault_state()
                raise
            log.info("DB migrated to SQLCipher (encrypted at rest)")
            return True


def rekey_database(new_vault_key: bytes) -> bool:
    """Re-chaveia o SQLCipher em repouso com `derive_db_key(new_vault_key)`.

    Fase `rekey` da troca de senha (v1 §4.5/D5 × P4): o DB é o único artefato
    derivado da senha que as fases decrypt/reconfirm/reencrypt não cobrem —
    sem isso, o próximo unlock derive uma db_key nova e não abre o cofre.

    A conexão principal abre com a chave ANTIGA (viva na RAM — warmup/CLI
    `_ensure_db_key`); exporta para `<db>.rekey-tmp` e troca atomicamente
    (mesma receita da migração F2.1 — crash no meio remove o tmp e o original
    fica com a chave velha; o estado `vault.stage="rekey"` retoma a fase).

    Idempotente: chave velha não abre mas a nova abre → o rekey já concluiu
    (crash entre o replace e o registro da próxima fase) → só re-alinha a RAM.
    True quando re-chaveou de fato; False quando não havia o que rekeyar
    (DB plaintext/ausente) ou a RAM já estava na chave nova.
    """
    with _migration_lock:
        if not DB_PATH.exists() or not db_file_encrypted():
            return False
        with _conn_guard:
            new_db_key = derive_db_key(new_vault_key)
            old_key = get_database_key()
            if old_key is None:
                raise DatabaseLockedError()
            if old_key == new_db_key:
                return False
            if not key_opens_database(old_key):
                if key_opens_database(new_db_key):
                    set_database_key(new_db_key)
                    return False
                raise OSError("db_key in RAM does not open the DB (not even the new one)")

            new_key_hex = new_db_key.hex()
            dest_tmp = Path(str(DB_PATH) + ".rekey-tmp")
            leftovers = (
                dest_tmp,
                Path(str(dest_tmp) + "-wal"),
                Path(str(dest_tmp) + "-shm"),
            )
            try:
                for leftover in leftovers:
                    leftover.unlink(missing_ok=True)

                main = cipher3.connect(str(DB_PATH))
                try:
                    main.execute(f'PRAGMA key = "x\'{old_key.hex()}\'"')
                    main.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                    user_version = main.execute("PRAGMA user_version").fetchone()[0]
                    main.execute(
                        f'ATTACH DATABASE ? AS dest KEY "x\'{new_key_hex}\'"',
                        (str(dest_tmp),),
                    )
                    main.execute("SELECT sqlcipher_export('dest')")
                    main.execute(f"PRAGMA dest.user_version = {user_version}")
                    main.commit()
                finally:
                    main.close()

                check = cipher3.connect(str(dest_tmp))
                try:
                    check.execute(f'PRAGMA key = "x\'{new_key_hex}\'"')
                    quick = check.execute("PRAGMA quick_check").fetchone()[0]
                finally:
                    check.close()
                if quick != "ok":
                    raise OSError(f"rekeyed DB quick_check failed: {quick}")

                # Laterais da chave velha não sobrevivem ao replace
                for side in (Path(str(DB_PATH) + "-wal"), Path(str(DB_PATH) + "-shm")):
                    side.unlink(missing_ok=True)
                dest_tmp.replace(DB_PATH)
                os.chmod(DB_PATH, 0o600)
                set_database_key(new_db_key)
                log.info("DB rekeyed to the new password (sqlcipher_export)")
                return True
            except Exception:
                for leftover in leftovers:
                    leftover.unlink(missing_ok=True)
                raise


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


# ------------------------------------------------------------------
# Identidades de profile (Fase 6)
# ------------------------------------------------------------------

def managed_persona_ids() -> set[str]:
    """IDs de persona (namespace do arquivo gerenciado `data/profiles/`).

    O store do manager é keyed por persona (ver data/profiles/<id>.aes);
    é esta a identidade que sync/recovery devem cruzar nesse diretório.
    """
    with get_connection() as conn:
        return {r["id"] for r in conn.execute("SELECT id FROM personas")}


def managed_profile_ids() -> set[str]:
    """IDs de profile REAIS do firefoxpwa referenciados por sites (Fase 6).

    Namespace de `~/.local/share/firefoxpwa/profiles/<profile_id>/`.
    """
    with get_connection() as conn:
        return {
            r["profile_id"]
            for r in conn.execute(
                "SELECT DISTINCT profile_id FROM sites"
                " WHERE profile_id IS NOT NULL AND profile_id != ''"
            )
        }


# ------------------------------------------------------------------
# Integridade e backup (Fase 5 + F2.3)
# ------------------------------------------------------------------

def verify_integrity() -> dict:
    """PRAGMA quick_check + foreign_key_check + versão de schema.

    DB cifrado sem chave (ExecStartPre, F2.2): reporta `db_ok=None` sem
    checagem — a walabel completa roda pós-unlock (adapters warmup).
    """
    ensure_directories()
    report: dict = {"ok": False, "path": str(DB_PATH)}
    if not DB_PATH.exists() or DB_PATH.stat().st_size == 0:
        report.update({"quick_check": "missing", "fk_violations": -1})
        return report

    if db_file_encrypted() and get_database_key() is None:
        report.update({"quick_check": "locked", "fk_violations": -1, "db_ok": None})
        return report

    try:
        with get_connection() as conn:
            quick = conn.execute("PRAGMA quick_check").fetchone()[0]
            fk = 0
            if quick == "ok":
                fk = len(conn.execute("PRAGMA foreign_key_check").fetchall())
            version = _get_schema_version(conn)
    except Exception as e:  # noqa: BLE001 — ambos os drivers usam a mesma família de erro
        log.error("Unreadable DB: %s", e)
        return {"ok": False, "quick_check": f"error: {e}",
                "fk_violations": -1, "path": str(DB_PATH)}

    report.update({
        "quick_check": quick,
        "fk_violations": fk,
        "schema_version": version,
    })
    report["ok"] = (
        quick == "ok"
        and fk == 0
        and 1 <= version <= SCHEMA_VERSION
    )
    if report["ok"]:
        log.info("DB integrity: OK (schema v%d)", version)
    else:
        log.error("DB integrity FAILED: %s", report)
    return report


def backup_db(dest: Path | None = None) -> Path:
    """Cópia consistente do DB para backups/ — SAIDA CIPHER (F2.3).

    DB plaintext (transição): stdlib sqlite backup API, plaintext como hoje.
    DB cipher: ATTACH novo destino com a mesma db_key + `sqlcipher_export` —
    o arquivo de backup nasce cifrado e abre só com a mesma chave.
    """
    import datetime as _dt

    ensure_directories()
    from pwm.config import BACKUP_DIR

    BACKUP_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    ts = _dt.datetime.now(_dt.UTC).strftime("%Y%m%d_%H%M%S")
    dest = dest or (BACKUP_DIR / f"persona_manager.{ts}.db")

    with _conn_guard:
        if db_file_encrypted():
            key = get_database_key()
            if key is None:
                raise DatabaseLockedError()
            key_hex = key.hex()
            dest.unlink(missing_ok=True)
            src_conn = cipher3.connect(str(DB_PATH))
            try:
                src_conn.execute(f'PRAGMA key = "x\'{key_hex}\'"')  # main chaveado antes do ATTACH
                src_conn.execute(
                    f'ATTACH DATABASE ? AS backup KEY "x\'{key_hex}\'"', (str(dest),)
                )
                src_conn.execute("SELECT sqlcipher_export('backup')")
                src_conn.commit()
            finally:
                src_conn.close()
        else:
            src = sqlite3.connect(str(DB_PATH))
            dst = sqlite3.connect(str(dest))
            try:
                src.backup(dst)
            finally:
                dst.close()
                src.close()

    os.chmod(dest, 0o600)  # cipher ou não: acesso restrito ao dono
    return dest
