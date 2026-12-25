"""Cofre portátil: descritor não-secreto que permite rederivar a chave
mestra em outra máquina apenas com a senha + os arquivos criptografados.

`data/vault.json` guarda somente KDF/salt (público). A chave nunca é salva.
Incluído no `export_bundle` para que o resgate pós-formatação não dependa
do banco SQLite (Fase 6, decisão D1).
"""
import base64
import hashlib
import io
import json
import os
import re
import tarfile
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pwm import config
from pwm.crypto import decrypt_check, decrypt_profile, derive_key, encrypt_profile
from pwm.errors import PwmError
from pwm.logging_config import get_logger

log = get_logger("vault")

VAULT_VERSION = 1
SALT_SIZE = 16
DEFAULT_ITERATIONS = 600_000
_README = """PWA Manager - recovery bundle
==============================

This file contains:
  profiles/*.aes        -> manager copies (persona)
  real-profiles/*.aes   -> REAL firefoxpwa profiles (encrypted)
  vault.json            -> derivation descriptor (salt/KDF, NOT a secret)
  scripts.json          -> declarative scripts list (batch prefs)
  addons/<addon>.json   -> last captured add-on config envelope
                          (docs/addon-tab.md; manual import via
                          `pwm addon import`)

To restore on another machine (or after formatting):
  1. Install PWA Manager and run `pwm init` (sets the admin password).
  2. `pwm vault import <this-file.tar.gz>` (files + scripts, merge by id)
  3. `pwm restore --all`  (prompts for the master password)
  4. `pwm sync` to reconcile the state.

Add-on envelopes (addons/*.json) are exported in plaintext (post-unlock read,
R1) and land in `data/addon-envelopes/` on import; if the vault is sealed,
they are SEALED on the next lock cycle (documented metadata seal transition -
v3).

The master password is NOT in this bundle and is never stored.
"""


def _vault_path() -> Path:
    # Acesso dinâmico ao módulo config: respeita monkeypatch nos testes.
    return config.VAULT_PATH


def _current_iterations() -> int:
    from pwm.config import get_settings

    return int(get_settings().pbkdf2_iterations)


def load_vault() -> dict | None:
    """Lê o vault.json; None se ausente ou ilegível."""
    path = _vault_path()
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except (json.JSONDecodeError, OSError) as e:
        log.error("Unreadable vault.json: %s", e)
        return None


def _write_vault(data: dict) -> None:
    path = _vault_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    tmp.replace(path)
    os.chmod(path, 0o600)


def _migrate_from_db() -> dict | None:
    """Instalações da Fase 5 guardavam o salt em runtime_state.crypto_salt.
    Promove-o para o vault.json para não invalidar a chave já derivada."""
    from pwm import db as db_mod

    if not config.DB_PATH.exists():
        return None
    try:
        state = db_mod.get_runtime_state("crypto_salt")
    except Exception:  # noqa: BLE001 — DB antigo/ausente não deve quebrar o boot
        return None
    if not state or "salt_b64" not in state:
        return None

    data = {
        "version": VAULT_VERSION,
        "kdf": "PBKDF2-SHA256",
        "iterations": _current_iterations(),
        "salt_b64": state["salt_b64"],
        "created_at": datetime.now(UTC).isoformat(),
        "migrated_from": "runtime_state.crypto_salt",
    }
    _write_vault(data)
    log.info("vault.json migrated from runtime_state.crypto_salt")
    return data


def _local_db_is_encrypted() -> bool:
    """True quando o DB em disco é SQLCipher (não tem header SQLite)."""
    from pwm import db

    return config.DB_PATH.exists() and db.db_file_encrypted(config.DB_PATH)


def load_or_create_vault() -> dict:
    """Retorna o vault existente, promove do DB, ou cria um novo.

    Guard (plano v1 §4.2/D2): com `.aes` existentes e cofre ausente/ilegível
    levanta `VaultMissingError` (409 nas superfícies HTTP) — gerar salt novo
    aqui sob escreve a única referência que abre os archives.

    O mesmo vale para o próprio `vault.json` ilegível e para o DB cifrado: o
    salt é a única forma de derivar a `db_key`; sobrescrever o arquivo (ou
    criar outro salt) torna o DB inabrível.
    """
    existing = load_vault()
    if existing:
        return existing
    migrated = _migrate_from_db()
    if migrated:
        return migrated

    if _vault_path().exists():
        raise VaultMissingError(
            f"{VAULT_MISSING} - vault.json exists but is unreadable; "
            "restore it from backup before continuing."
        )
    if _local_db_is_encrypted():
        raise VaultMissingError(
            f"{VAULT_MISSING} - encrypted DB without vault.json; "
            "restore vault.json from backup before continuing."
        )

    if archived_profiles():
        raise VaultMissingError(
            f"{VAULT_MISSING} - restore `vault.json` from the backup "
            "(or `pwm vault import`) before continuing."
        )

    salt = os.urandom(SALT_SIZE)
    data = {
        "version": VAULT_VERSION,
        "kdf": "PBKDF2-SHA256",
        "iterations": _current_iterations(),
        "salt_b64": base64.b64encode(salt).decode(),
        "created_at": datetime.now(UTC).isoformat(),
    }
    _write_vault(data)
    log.info("vault.json created")
    return data


def get_vault_salt() -> bytes:
    return base64.b64decode(load_or_create_vault()["salt_b64"])


def get_vault_iterations() -> int:
    return int(load_or_create_vault().get("iterations", DEFAULT_ITERATIONS))


def derive_vault_key(master_password: bytes) -> bytes:
    """Rederiva a vault key determinística: senha + salt do vault.json."""
    vault = load_or_create_vault()
    salt = base64.b64decode(vault["salt_b64"])
    return derive_key(master_password, salt, iterations=int(vault["iterations"]))


# ------------------------------------------------------------------
# Sentinel da chave (canário de verificação do unlock — senha única)
# docs/misc-one-pass-tp-rule-them-all.md §2.1
# ------------------------------------------------------------------
# Ciphertext minúsculo sob a vault key: permite VERIFICAR a chave derivada
# sem nunca guardar a senha. Nasce apenas em confirmação explícita do
# usuário (`confirmed=true` no /auth/unlock); `import_bundle` o invalida
# porque a chave do cofre pode ter mudado junto com o vault.json.

_SENTINEL_PLAINTEXT = b"pwm-sentinel-v1"


def _sentinel_path() -> Path:
    # Acesso dinâmico ao módulo config: respeita monkeypatch/env nos testes.
    return config.SENTINEL_PATH


def sentinel_exists() -> bool:
    return _sentinel_path().exists()


def create_sentinel(vault_key: bytes) -> None:
    path = _sentinel_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    encrypt_profile(_SENTINEL_PLAINTEXT, vault_key, path)
    log.info("key sentinel created")


def verify_sentinel(vault_key: bytes) -> bool:
    path = _sentinel_path()
    if not path.exists():
        return False
    try:
        return decrypt_profile(path, vault_key) == _SENTINEL_PLAINTEXT
    except Exception:  # noqa: BLE001 — chave errada/corrompido = não confia
        return False


def invalidate_sentinel() -> None:
    try:
        _sentinel_path().unlink(missing_ok=True)
    except OSError as e:
        log.warning("could not remove the sentinel: %s", e)


# ------------------------------------------------------------------
# Prova de abertura: a chave precisa abrir o que já existe
# docs/fix-vault-key-mismatch.md §2/§3
# ------------------------------------------------------------------
# O sentinel prova "é a mesma chave que você confirmou da última vez" — nunca
# "é a chave que abre os seus arquivos". Aqui a pergunta é direta: o `.aes`
# abre? Só roda em dois momentos raros (confirmação explícita do unlock e
# início de uma cifragem em lote), então o custo (PBKDF2 600k + leitura do
# menor arquivo, ~0,35 s) é aceitável.

ARCHIVE_KEY_MISMATCH = (
    "This password does not open the already encrypted profiles. To change "
    "the master password, decrypt all profiles first (enable all personas and "
    "run Sync until no `.aes` file remains) and then confirm the new password."
)

SENTINEL_MISMATCH = (
    "This session key does not match the first-run sentinel. If you did not "
    "change the password, close and reopen the session. If you did, remove "
    "`key-sentinel.aes` from the data directory and confirm the new password "
    "on the next login."
)


class VaultKeyMismatch(PwmError, PermissionError):
    """A chave não corresponde ao cofre existente.

    Herda de PermissionError: `adapter/routes/recovery.py:136` já converte
    essa exceção em 409 na rota de resolução de anomalias.
    """

    code = "vault.key_mismatch"
    default_message = "The key does not match the existing vault."


# Mensagem genérica do guard de vault ausente (plano v1 §4.2, decisão #3 do
# §7): não discrimina a causa (salt novo sob `.aes` órfã vs cofre perdido) —
# a dica de enumeração não deve nascer aqui.
VAULT_MISSING = "incorrect or missing salt or master password"


class VaultMissingError(PwmError, PermissionError):
    """Cofre ausente/ilegível com `.aes` já existentes (plano v1 §4.2).

    Nunca há geração de salt novo sob `.aes` órfãos: o salt antigo é a única
    coisa que abre eles — criar cofre novo não é recuperação, é perda. Herda
    de PermissionError para herdar o mapeamento 409 das superfícies HTTP.
    """

    code = "vault.missing"
    default_message = "incorrect or missing salt or master password"


def archived_profiles() -> list[Path]:
    """Todos os `.aes` dos dois namespaces, do menor para o maior.

    `REAL_ARCHIVE_DIR` (profiles reais do firefoxpwa) e `PROFILES_DIR`
    (cópias do manager) são os dois que `pwm.session.restore_all` restaura.
    `config.*` lido em tempo de chamada para respeitar monkeypatch/env nos
    testes (`tests/conftest.py:38-39`).
    """
    from pwm import profiles_io

    paths: list[Path] = []
    paths.extend(profiles_io.archive_paths(config.REAL_ARCHIVE_DIR))
    if config.PROFILES_DIR.exists():
        paths.extend(config.PROFILES_DIR.glob("*.aes"))
    return sorted(paths, key=lambda p: p.stat().st_size)


def key_opens_any_archive(
    vault_key: bytes, paths: list[Path], *, limit: int = 3
) -> bool:
    """True se a chave abrir ao menos um `.aes`; False se todos falharem.

    Pergunta binária: qualquer exceção (`PermissionError` = senha,
    `ValueError` = header inválido) conta como "não abriu" e tenta o
    próximo. `paths` vem ordenado por tamanho, então `limit` só muda o
    custo do caminho de rejeição — e aí queremos certeza.

    Fase 5 do plano fix-abba: prova em STREAMING (`decrypt_check` escreve no
    `/dev/null`) — nunca materializa o plaintext em RAM (`decrypt_profile`
    seria ~3×N no arquivo).
    """
    for path in paths[:limit]:
        try:
            decrypt_check(path, vault_key)
            return True
        except Exception as e:  # noqa: BLE001 — prova binária: abre ou não
            log.debug("Open proof failed for %s: %s", path.name, e)
    return False


def assert_key_matches_archives(vault_key: bytes) -> None:
    """Aborta antes de cifrar se a chave não corresponder ao cofre existente.

    Nunca deixa um vault com duas chaves (`docs/fix-vault-key-mismatch.md` §3):
    - há `.aes` → a chave precisa abrir ao menos um;
    - sem `.aes` mas com sentinel → precisa ser a chave do sentinel: com zero
      arquivos ele é a única referência da chave já confirmada;
    - sem nenhum dos dois → instalação nova, qualquer chave vale.
    """
    archives = archived_profiles()
    if archives:
        if not key_opens_any_archive(vault_key, archives):
            raise VaultKeyMismatch(
                ARCHIVE_KEY_MISMATCH, code="vault.archive_key_mismatch"
            )
        return
    if sentinel_exists() and not verify_sentinel(vault_key):
        raise VaultKeyMismatch(
            SENTINEL_MISMATCH, code="vault.sentinel_mismatch"
        )


def key_opens_all_archives(vault_key: bytes, paths: list[Path]) -> bool:
    """True se a chave abrir TODOS os `.aes` da lista (plano v1 §4.6).

    Contraparte completa de `key_opens_any_archive` (que para no primeiro
    sucesso com limit=3): aqui a pergunta é "nenhum arquivo fica por fora",
    exigência do restore-backup antes de sobrescrever o destino. Exceção em
    qualquer arquivo = False. Custo: streaming de todos os arquivos (sem
    materializar plaintext — `pwm/crypto.py decrypt_check`).
    """
    from pwm.crypto import decrypt_check

    for path in paths:
        try:
            decrypt_check(path, vault_key)
        except Exception as e:  # noqa: BLE001 — binário: todos abrem ou não
            log.debug("Full proof failed for %s: %s", path.name, e)
            return False
    return True


# ------------------------------------------------------------------
# Namespace do estado do cofre — `runtime_state["vault"]` (R5/R6 do
# plano mestre v2): única chave do domínio; helper único de escrita.
# ------------------------------------------------------------------

VAULT_STATE_KEY = "vault"


def read_vault_state() -> dict | None:
    """Estado corrente do cofre (`vault.mode`); None quando ausente/vazio."""
    from pwm.db import get_runtime_state

    state = get_runtime_state(VAULT_STATE_KEY)
    return state if state else None


def record_vault_state(mode: str, **extra: object) -> dict:
    """Grava/atualiza o objeto `vault.*` (R5): modo + campos na MESMA chave.

    `started_at` é fixo na primeira gravação do modo (retomadas não o remetem);
    chamadas com o MESMO modo mescam campos; novo modo reseta `started_at`.
    """
    from datetime import UTC, datetime

    from pwm.db import set_runtime_state

    current = dict(read_vault_state() or {})
    if current.get("mode") != mode:
        current = {"mode": mode, "started_at": datetime.now(UTC).isoformat()}
    current.update(extra)
    set_runtime_state(VAULT_STATE_KEY, current)
    return current


def clear_vault_state() -> None:
    """Encerra a transição corrente do cofre (fases completas)."""
    from pwm.db import set_runtime_state

    set_runtime_state(VAULT_STATE_KEY, {})


# ------------------------------------------------------------------
# Pré-troca: precondição única + backup forçado (plano
# change-master-password-cycle §3; saga D2/D3/D5, guard D1)
# ------------------------------------------------------------------

_PRE_SWITCH_PREFIX = "pre-switch-"
_BACKUP_ID_RE = re.compile(r"[A-Za-z0-9-]+")


def switch_precondition(
    *, allow_resume: bool = False
) -> tuple[str | None, str | None]:
    """Primeira precondição que impede a troca: (reason, hint); ok = (None, None).

    Fonte única de paridade CLI/API (D1): a troca NÃO roda com perfis
    criptografados — nem iniciando, nem retomando. O guard vale nos
    chamadores (CLI/API); `run_password_switch` segue assumindo o contrato
    já validado.

    v4: `allow_resume=True` permite sentinel ausente quando o cofre já está
    em `password_switch` (crash entre a remoção do sentinel e o rekey). Uma
    troca NOVA continua exigindo sentinel.
    """
    from pwm import effective, meta, profiles_io

    if archived_profiles():
        return (
            "encrypted_profiles",
            (
                "There are encrypted profiles (.aes) - unlock/restore all "
                "profiles (the real firefoxpwa ones and the manager copies, "
                "back to directories) before changing the password."
            ),
        )
    if profiles_io.running_profile_dirs():
        return (
            "profiles_in_use",
            "Close the apps (PWAs/Firefox) using profiles and try again.",
        )
    if effective.reconcile_pending() or effective.get_pending():
        return (
            "pending",
            "Run 'pwm sync' and make sure 'pwm pending' is empty before the change.",
        )
    try:
        state = read_vault_state() or {}
    except Exception:  # noqa: BLE001 — DB cifrado sem chave na RAM: sem fase
        state = {}
    if not sentinel_exists():
        if allow_resume and state.get("mode") == "password_switch":
            pass  # retomada: o DB decide qual mestra abre o cofre
        else:
            return (
                "no_sentinel",
                (
                    "The vault has never been confirmed in this installation - "
                    "unlock on the unlock screen."
                ),
            )
    if state.get("mode") == "db_migration":
        return (
            "db_migration",
            "Vault migration in progress - finish it first.",
        )
    if meta.conflicts():
        return (
            "meta_conflict",
            (
                "Metadata plaintext and .aes coexist - unlock the vault "
                "to resolve."
            ),
        )
    return None, None


def remediation_state() -> dict:
    """Remédios disponíveis para o guard `encrypted_profiles` (plano §11.2).

    Fonte única ao lado de `switch_precondition`: a UI do check da aba
    Segurança usa isto para habilitar/desabilitar os DOIS botões de
    remediação — "Descriptografar tudo" (persona desativada sela o site;
    ativar tudo + apply descriptografa) e "Restaurar AES legados" (o apply
    nunca toca no namespace manager; só `restore_all` consome).

    `can_decrypt_all` exige site de fato selado (`sites_sealed > 0`) — sem
    isso o botão reativaria personas à toa num bloqueio só-de-legados.
    `can_restore_legacy` só abre com os sites já descriptografados: a
    sequência A → B impede re-selo no meio do caminho.
    """
    from pwm import profiles_io
    from pwm.db import managed_profile_ids

    sealed_real = len(profiles_io.archive_paths(config.REAL_ARCHIVE_DIR))
    sealed_manager = (
        len(list(config.PROFILES_DIR.glob("*.aes")))
        if config.PROFILES_DIR.exists()
        else 0
    )
    sites_sealed = sum(
        1
        for pid in managed_profile_ids()
        if profiles_io.archive_path(pid).exists()
    )
    sites_decrypted = sites_sealed == 0
    total_sealed = sealed_real + sealed_manager
    return {
        "sealed_real": sealed_real,
        "sealed_manager": sealed_manager,
        "sites_sealed": sites_sealed,
        "sites_decrypted": sites_decrypted,
        "can_decrypt_all": sites_sealed > 0,
        "can_restore_legacy": sites_decrypted and total_sealed > 0,
    }


def password_switch_backup_path(backup_id: str) -> Path:
    """Resolve o dir do backup pré-troca; ValueError = id inválido (traversal)."""
    name = backup_id.removeprefix(_PRE_SWITCH_PREFIX)
    if backup_id == name or not _BACKUP_ID_RE.fullmatch(name):
        raise ValueError(f"invalid backup_id: {backup_id!r}")
    return config.BACKUP_DIR / backup_id


LATEST_BACKUP_NAME = "pre-switch-latest.json"
_BACKUP_REQUIRED_FILES = ("personas.json", "scripts.json")


def _profile_state(profile_id: str) -> str:
    from pwm import profiles_io

    if profiles_io.archive_path(profile_id).exists():
        return "locked"
    if profiles_io.profile_path(profile_id).is_dir():
        return "decrypted"
    return "missing"


def _snapshot_from_conn(conn: Any) -> dict:
    """Snapshot canônico numa única conexão (v4).

    Inclui personas reais, sites vinculados, vínculo de profiles e scripts.
    Exclui `all`/`temp-new`/`unassigned` e sites sem persona (warning separado).
    """
    persona_rows = conn.execute(
        "SELECT id, name, enabled, sort_order FROM personas"
        " WHERE id NOT IN ('all', 'temp-new', 'unassigned') ORDER BY sort_order, name"
    ).fetchall()

    personas: list[dict] = []
    linked_site_ids: set[str] = set()
    for row in persona_rows:
        links = conn.execute(
            "SELECT app_id FROM persona_sites WHERE persona_id = ?"
            " ORDER BY app_id",
            (row["id"],),
        ).fetchall()
        site_ids = sorted(link["app_id"] for link in links)
        linked_site_ids.update(site_ids)
        personas.append({
            "id": row["id"],
            "name": row["name"],
            "enabled": bool(row["enabled"]),
            "sort_order": row["sort_order"],
            "site_ids": site_ids,
        })

    sites: list[dict] = []
    profiles: list[dict] = []
    if linked_site_ids:
        placeholders = ",".join("?" * len(linked_site_ids))
        site_rows = conn.execute(
            f"SELECT app_id, name, url, icon_url, profile_id FROM sites"
            f" WHERE app_id IN ({placeholders}) ORDER BY app_id",
            sorted(linked_site_ids),
        ).fetchall()
        for row in site_rows:
            sites.append({
                "app_id": row["app_id"],
                "name": row["name"],
                "url": row["url"],
                "icon_url": row["icon_url"],
            })
            if row["profile_id"]:
                profiles.append({
                    "app_id": row["app_id"],
                    "profile_id": row["profile_id"],
                    "state": _profile_state(row["profile_id"]),
                })

    scripts = []
    for row in conn.execute(
        "SELECT id, title, description, prefs, sort_order FROM scripts"
        " ORDER BY title COLLATE NOCASE, sort_order"
    ).fetchall():
        scripts.append({
            "id": row["id"],
            "title": row["title"],
            "description": row["description"],
            "prefs": json.loads(row["prefs"]),
            "sort_order": row["sort_order"],
        })

    return {
        "personas": personas,
        "sites": sites,
        "profiles": profiles,
        "scripts": scripts,
    }


def _canonical_snapshot(snapshot: dict) -> dict:
    """Remove campos voláteis para o hash de comparação."""
    return {
        "personas": snapshot.get("personas", []),
        "sites": snapshot.get("sites", []),
        "profiles": [
            {"app_id": p.get("app_id"), "profile_id": p.get("profile_id")}
            for p in snapshot.get("profiles", [])
        ],
        "scripts": snapshot.get("scripts", []),
    }


def snapshot_hash(snapshot: dict) -> str:
    canonical = _canonical_snapshot(snapshot)
    blob = json.dumps(
        canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def snapshot_counts(snapshot: dict) -> dict:
    return {
        "personas": len(snapshot.get("personas", [])),
        "sites": len(snapshot.get("sites", [])),
        "profiles": len(snapshot.get("profiles", [])),
        "scripts": len(snapshot.get("scripts", [])),
    }


def unlinked_sites(*, conn: Any | None = None) -> list[dict]:
    """Sites sem vínculo com persona além de `all` (warning do backup)."""
    from pwm.db import get_connection

    def _query(c: Any) -> list[dict]:
        rows = c.execute(
            "SELECT s.app_id, s.name, s.url FROM sites s"
            " WHERE NOT EXISTS ("
            "   SELECT 1 FROM persona_sites ps"
            "   WHERE ps.app_id = s.app_id AND ps.persona_id NOT IN ('all', 'temp-new', 'unassigned')"
            " ) ORDER BY s.name COLLATE NOCASE, s.app_id"
        ).fetchall()
        return [
            {"app_id": r["app_id"], "name": r["name"], "url": r["url"]}
            for r in rows
        ]

    if conn is not None:
        return _query(conn)
    with get_connection() as c:
        return _query(c)


def _salt_fp_current() -> str:
    vault = load_vault()
    if not vault or not vault.get("salt_b64"):
        return ""
    try:
        return _salt_fp(base64.b64decode(vault["salt_b64"]))
    except Exception:  # noqa: BLE001 — descritor ilegível não quebra backup
        return ""


def _latest_path() -> Path:
    return config.BACKUP_DIR / LATEST_BACKUP_NAME


def latest_backup() -> dict | None:
    """Ponteiro do backup mais recente criado (latest da operação)."""
    path = _latest_path()
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    return data if isinstance(data, dict) else None


def is_latest_backup(backup_id: str) -> bool:
    latest = latest_backup()
    return bool(latest and latest.get("backup_id") == backup_id)


def _write_latest(backup_id: str, operation_id: str, created_at: str) -> None:
    path = _latest_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(
        json.dumps(
            {
                "backup_id": backup_id,
                "operation_id": operation_id,
                "created_at": created_at,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def _write_backup_file(path: Path, payload: dict) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.chmod(path, 0o600)


def _write_env_bak(backup_dir: Path) -> str | None:
    """Copia só a linha ADMIN_PASSWORD_HASH do .env para env.bak 0600."""
    env = config.ENV_FILE
    if not env.is_file():
        return None
    try:
        lines = env.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    hash_line = next(
        (line.strip() for line in lines if line.startswith("ADMIN_PASSWORD_HASH=")),
        None,
    )
    if not hash_line or hash_line == "ADMIN_PASSWORD_HASH=":
        return None
    target = backup_dir / "env.bak"
    target.write_text(hash_line + "\n", encoding="utf-8")
    os.chmod(target, 0o600)
    return str(target)


def backup_personas_scripts(
    *,
    operation_id: str | None = None,
    acknowledge_unlinked: bool = False,
) -> dict:
    """Saga step 1 (v4): snapshot canônico de personas/sites/scripts.

    Plaintext por contrato. Grava manifest com `state_sha256`, contagens,
    `salt_fp`, `operation_id`, `unlinked_sites` e `env.bak` (0600). Atualiza
    o ponteiro `pre-switch-latest`. Falha de escrita aborta a saga.
    """
    from pwm.db import get_connection

    operation_id = operation_id or uuid.uuid4().hex
    created_at = datetime.now(UTC).isoformat(timespec="seconds")
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")

    with get_connection() as conn:
        snapshot = _snapshot_from_conn(conn)
        unlinked = unlinked_sites(conn=conn)

    backup_dir: Path | None = None
    backup_id = ""
    for _ in range(3):
        candidate = f"{_PRE_SWITCH_PREFIX}{stamp}-{os.urandom(4).hex()}"
        target = config.BACKUP_DIR / candidate
        try:
            target.mkdir(parents=True, exist_ok=False, mode=0o700)
        except FileExistsError:
            continue
        backup_dir = target
        backup_id = candidate
        break
    if backup_dir is None:
        raise RuntimeError("Could not reserve the backup directory.")
    os.chmod(backup_dir, 0o700)

    personas_payload = {
        "format": "pwm-personas",
        "version": 1,
        "exported_at": created_at,
        "personas": snapshot["personas"],
        "sites": snapshot["sites"],
        "profiles": snapshot["profiles"],
    }
    scripts_payload = {
        "format": "pwm-scripts",
        "version": 1,
        "exported_at": created_at,
        "scripts": snapshot["scripts"],
    }
    payloads = {
        "personas.json": personas_payload,
        "scripts.json": scripts_payload,
    }
    manifest: dict = {
        "backup_id": backup_id,
        "operation_id": operation_id,
        "created_at": created_at,
        "salt_fp": _salt_fp_current(),
        "state_sha256": snapshot_hash(snapshot),
        "counts": snapshot_counts(snapshot),
        "acknowledge_unlinked": bool(acknowledge_unlinked),
        "unlinked_sites": unlinked,
        "files": {},
    }
    for filename, payload in payloads.items():
        target = backup_dir / filename
        _write_backup_file(target, payload)
        manifest["files"][filename] = {
            "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
            "count": len(payload.get(filename.removesuffix(".json"), [])),
        }
    env_bak = _write_env_bak(backup_dir)
    if env_bak:
        manifest["env_bak"] = env_bak
    _write_backup_file(backup_dir / "manifest.json", manifest)
    _write_latest(backup_id, operation_id, created_at)
    log.info("pre-switch backup created: %s", backup_dir)
    return {
        "backup_id": backup_id,
        "operation_id": operation_id,
        "dir": str(backup_dir),
        "created_at": created_at,
        "personas": manifest["counts"]["personas"],
        "sites": manifest["counts"]["sites"],
        "profiles": manifest["counts"]["profiles"],
        "scripts": manifest["counts"]["scripts"],
        "unlinked_sites": unlinked,
    }


def _load_backup_payloads(backup_dir: Path) -> tuple[dict, dict]:
    personas_payload = json.loads(
        (backup_dir / "personas.json").read_text(encoding="utf-8")
    )
    scripts_payload = json.loads(
        (backup_dir / "scripts.json").read_text(encoding="utf-8")
    )
    if not isinstance(personas_payload, dict) or not isinstance(
        scripts_payload, dict
    ):
        raise TypeError("Invalid backup payload.")
    return personas_payload, scripts_payload


def _snapshot_from_backup(personas_payload: dict, scripts_payload: dict) -> dict:
    return {
        "personas": personas_payload.get("personas", []),
        "sites": personas_payload.get("sites", []),
        "profiles": personas_payload.get("profiles", []),
        "scripts": scripts_payload.get("scripts", []),
    }


def verify_pre_switch_backup(backup_id: str) -> dict:
    """Saga step 2 (v4): valida manifest/arquivos/estrutura do backup.

    FileNotFoundError = id inexistente; RuntimeError = corrompido. A
    comparação com o estado atual é feita por `compare_backup_to_current`.
    """
    backup_dir = password_switch_backup_path(backup_id)
    manifest_path = backup_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Backup not found: {backup_id}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise TypeError("Invalid backup manifest.")
    if manifest.get("backup_id") not in (None, backup_id):
        raise RuntimeError("Manifest belongs to another backup.")
    files = manifest.get("files")
    if not isinstance(files, dict):
        raise TypeError("Manifest has no file map.")
    missing = [name for name in _BACKUP_REQUIRED_FILES if name not in files]
    if missing:
        raise RuntimeError(f"Manifest missing required file: {missing[0]}")
    report: dict = {
        "backup_id": backup_id,
        "operation_id": manifest.get("operation_id"),
        "created_at": manifest.get("created_at"),
        "salt_fp": manifest.get("salt_fp"),
        "state_sha256": manifest.get("state_sha256"),
        "counts": manifest.get("counts", {}),
        "unlinked_sites": manifest.get("unlinked_sites", []),
        "dir": str(backup_dir),
        "files": {},
    }
    for filename in _BACKUP_REQUIRED_FILES:
        entry = files.get(filename)
        if not isinstance(entry, dict):
            raise TypeError(f"Invalid file entry: {filename}")
        target = backup_dir / filename
        if not target.is_file():
            raise RuntimeError(f"File missing from backup: {filename}")
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        if digest != entry.get("sha256"):
            raise RuntimeError(f"Checksum mismatch: {filename}")
        payload = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise TypeError(f"Invalid payload: {filename}")
        key = filename.removesuffix(".json")
        items = payload.get(key)
        if not isinstance(items, list):
            raise TypeError(f"Invalid list: {filename}")
        if len(items) != entry.get("count"):
            raise RuntimeError(f"Count mismatch: {filename}")
        report["files"][filename] = {"count": len(items)}
    personas_payload, scripts_payload = _load_backup_payloads(backup_dir)
    snapshot = _snapshot_from_backup(personas_payload, scripts_payload)
    expected = manifest.get("state_sha256")
    if expected and snapshot_hash(snapshot) != expected:
        raise RuntimeError("Backup snapshot hash mismatch.")
    report["snapshot"] = snapshot
    return report


def _diff_snapshot(backup: dict, current: dict) -> dict:
    def by_id(items: list[dict], key: str) -> dict:
        return {str(item.get(key)): item for item in items if item.get(key)}

    diffs: dict[str, Any] = {
        "personas_added": [],
        "personas_removed": [],
        "personas_changed": [],
        "sites_added": [],
        "sites_removed": [],
        "sites_changed": [],
        "scripts_added": [],
        "scripts_removed": [],
        "scripts_changed": [],
        "profiles_changed": [],
    }
    b_personas = by_id(backup.get("personas", []), "id")
    c_personas = by_id(current.get("personas", []), "id")
    diffs["personas_added"] = sorted(set(c_personas) - set(b_personas))
    diffs["personas_removed"] = sorted(set(b_personas) - set(c_personas))
    for pid in sorted(set(b_personas) & set(c_personas)):
        if b_personas[pid] != c_personas[pid]:
            diffs["personas_changed"].append(pid)

    b_sites = by_id(backup.get("sites", []), "app_id")
    c_sites = by_id(current.get("sites", []), "app_id")
    diffs["sites_added"] = sorted(set(c_sites) - set(b_sites))
    diffs["sites_removed"] = sorted(set(b_sites) - set(c_sites))
    for app_id in sorted(set(b_sites) & set(c_sites)):
        if b_sites[app_id] != c_sites[app_id]:
            diffs["sites_changed"].append(app_id)

    b_scripts = by_id(backup.get("scripts", []), "id")
    c_scripts = by_id(current.get("scripts", []), "id")
    diffs["scripts_added"] = sorted(set(c_scripts) - set(b_scripts))
    diffs["scripts_removed"] = sorted(set(b_scripts) - set(c_scripts))
    for sid in sorted(set(b_scripts) & set(c_scripts)):
        if b_scripts[sid] != c_scripts[sid]:
            diffs["scripts_changed"].append(sid)

    b_profiles = {
        (p.get("app_id"), p.get("profile_id"))
        for p in backup.get("profiles", [])
    }
    c_profiles = {
        (p.get("app_id"), p.get("profile_id"))
        for p in current.get("profiles", [])
    }
    diffs["profiles_changed"] = sorted(
        [list(x) for x in b_profiles ^ c_profiles]
    )
    return diffs


def compare_backup_to_current(
    backup_id: str,
    *,
    require_latest: bool = True,
) -> dict:
    """Compara o backup C com o estado atual (v4).

    Retorna `{ok, reason, differences, backup_counts, current_counts,
    unlinked_sites, ...}`. Não levanta para stale/latest: o chamador mapeia
    em 409. Levanta para backup inexistente/corrompido.
    """
    from pwm.db import get_connection

    report = verify_pre_switch_backup(backup_id)
    if require_latest and not is_latest_backup(backup_id):
        return {
            "ok": False,
            "reason": "backup_not_current",
            "hint": "This backup is not the latest; check the latest one.",
            "latest": latest_backup(),
            **{k: report[k] for k in (
                "backup_id", "operation_id", "created_at", "salt_fp",
                "counts", "unlinked_sites",
            )},
        }
    with get_connection() as conn:
        current = _snapshot_from_conn(conn)
        current_unlinked = unlinked_sites(conn=conn)
    backup_snapshot = report.pop("snapshot")
    backup_hash = snapshot_hash(backup_snapshot)
    current_hash = snapshot_hash(current)
    manifest_salt = report.get("salt_fp")
    current_salt = _salt_fp_current()
    if manifest_salt and current_salt and manifest_salt != current_salt:
        return {
            "ok": False,
            "reason": "backup_wrong_installation",
            "hint": "The backup came from another installation (salt mismatch).",
            "backup_counts": snapshot_counts(backup_snapshot),
            "current_counts": snapshot_counts(current),
            "unlinked_sites": current_unlinked,
            **{k: report[k] for k in (
                "backup_id", "operation_id", "created_at", "salt_fp", "counts",
            )},
        }
    if backup_hash == current_hash:
        return {
            "ok": True,
            "backup_counts": snapshot_counts(backup_snapshot),
            "current_counts": snapshot_counts(current),
            "unlinked_sites": current_unlinked,
            **{k: report[k] for k in (
                "backup_id", "operation_id", "created_at", "salt_fp", "counts",
            )},
        }
    return {
        "ok": False,
        "reason": "backup_stale",
        "hint": "The current state changed after the backup; create a new backup.",
        "backup_counts": snapshot_counts(backup_snapshot),
        "current_counts": snapshot_counts(current),
        "differences": _diff_snapshot(backup_snapshot, current),
        "unlinked_sites": current_unlinked,
        **{k: report[k] for k in (
            "backup_id", "operation_id", "created_at", "salt_fp", "counts",
        )},
    }


def restore_admin_from_backup(backup_id: str) -> bool:
    """Restaura só o hash da admin do env.bak (rollback de falha tratada)."""
    from pwm.config import restore_admin_hash

    env_bak = password_switch_backup_path(backup_id) / "env.bak"
    if not env_bak.is_file():
        return False
    line = env_bak.read_text(encoding="utf-8").strip()
    if not line.startswith("ADMIN_PASSWORD_HASH="):
        return False
    restore_admin_hash(line.split("=", 1)[1])
    return True


def restore_pre_switch_backup(
    backup_id: str,
    *,
    restore_admin: bool = True,
    key: bytes | None = None,
) -> dict:
    """One-click restore (v4): replace personas/scripts + env.bak.

    Não exige igualdade com o estado atual (o restore é para o estado
    pré-troca). Não apaga sites, `all`/`temp-new`, `desktop_files` nem o DB.
    """
    from pwm import personas
    from pwm import scripts as scripts_mod
    from pwm.config import restore_admin_hash

    report = verify_pre_switch_backup(backup_id)
    backup_dir = Path(report["dir"])
    personas_payload, scripts_payload = _load_backup_payloads(backup_dir)
    p_report = personas.import_personas(
        personas_payload,
        replace=True,
        key=key,
    )
    s_report = scripts_mod.import_scripts(scripts_payload, replace=True)
    admin_restored = False
    env_bak = backup_dir / "env.bak"
    if restore_admin and env_bak.is_file():
        line = env_bak.read_text(encoding="utf-8").strip()
        if line.startswith("ADMIN_PASSWORD_HASH="):
            restore_admin_hash(line.split("=", 1)[1])
            admin_restored = True
    from pwm.effective import set_reconcile_pending
    from pwm.merge import publish_config

    set_reconcile_pending(True)
    publish_config()
    return {
        "backup_id": backup_id,
        "personas": p_report,
        "scripts": s_report,
        "admin_restored": admin_restored,
    }


def run_password_switch(
    old_key: bytes,
    new_key: bytes,
    *,
    lock: Any | None = None,
) -> dict:
    """Troca de senha mestra por fases monotônicas retomáveis (v1 §4.5/D5;
    ciclo v2 do plano change-master-password-cycle §10: SEM re-encrypt).

    Fases: decrypt (chave velha; no-op — o guard do chamador já exige
    0 `.aes`) → **rekey do SQLCipher** (banco cifrado NOVO; chave velha
    ainda na RAM — P4) → reconfirm (sentinela nova). Os perfis NÃO são
    re-cifrados (decisão do dono, 2026-10-18): o guard garante tudo
    descriptografado antes e o ciclo segue o fresh-start pós-first-run —
    tudo continua aberto; o lock normal re-sela com a chave nova quando o
    dono quiser (o selo dos metadados deriva da vault key).

    Contrato de entrada: precondições já validadas pelo chamador (CLI/API
    via `switch_precondition`) — 0 perfis `.aes` (SEMPRE, inclusive
    retomada), sem pendências, sem perfis em uso, e a sentinela confere
    exatamente com a chave candidata (prova do chamador via
    `verify_sentinel`, pois a senha nunca chega como bytes brutos aqui
    além das chaves derivadas). Retomada: `vault.mode ==
    "password_switch"` decide a fase pelo estado do disco.
    """
    state = read_vault_state() or {}
    mode = state.get("mode")
    if mode == "db_migration":
        raise RuntimeError("Vault migration in progress; finish it first.")
    del state, mode

    # v4: prova a chave antiga no sentinel, mas só remove o sentinel depois
    # que a fase decrypt passou. Se decrypt/metadados falharem, DB e sentinel
    # continuam antigos e consistentes. Depois do rekey, o sentinel nunca é
    # antigo: ele é removido antes do rekey e recriado no reconfirm.
    sentinel_was_present = sentinel_exists()
    if sentinel_was_present and not verify_sentinel(old_key):
        # Recuperação de crash v3 (DB já rekeyado, sentinel antigo): se a
        # chave atual abre o DB e é a própria retomada old==new, o sentinel
        # é obsoleto e pode ser removido; o reconfirm cria o novo.
        from pwm import db as _db_resume

        if old_key == new_key and _db_resume.key_opens_database(
            _db_resume.derive_db_key(old_key)
        ):
            invalidate_sentinel()
            sentinel_was_present = False
        else:
            raise VaultKeyMismatch(
                SENTINEL_MISMATCH, code="vault.sentinel_mismatch"
            )
    if lock is not None:
        lock.update(phase="decrypt")
        lock.check("decrypt")

    from pwm import quarantine

    quarantine.recover_rewrap(old_key)

    # --- fase 1: decrypt-all (idempotente: presença de .aes decide) ---
    record_vault_state("password_switch", stage="decrypt")
    from pwm import maintenance as _maintenance

    _maintenance.touch_marker(phase="decrypt")
    stage_decrypt = _switch_decrypt(old_key)
    if stage_decrypt["failed"] or stage_decrypt["skipped"]:
        return {
            "stage": "decrypt",
            "complete": False,
            **stage_decrypt,
        }
    # Cápsulas de quarentena: re-embrulha as DEKs para a chave nova ANTES
    # de qualquer mutação irreversível (falha aqui aborta a troca).
    try:
        stage_decrypt["capsules_rewrapped"] = quarantine.rewrap_all(old_key, new_key)
    except Exception as e:  # noqa: BLE001 — aborta a troca antes do rekey
        failed = list(stage_decrypt.get("failed", []))
        failed.append({"id": "quarantine", "error": str(e)})
        result = {**stage_decrypt, "failed": failed}
        result.update({"stage": "decrypt", "complete": False})
        return result

    sentinel_removed = False
    try:
        if sentinel_was_present:
            invalidate_sentinel()
            sentinel_removed = True
        # --- fase 2: rekey do SQLCipher (P4: a db_key deriva da senha — sem
        # esta fase o próximo unlock não abre o DB). ANTES do reconfirm de
        # propósito: a chave ANTIGA ainda está viva na RAM/sentinela, e é ela
        # que precisa abrir o DB para o export; depois do reconfirm a senha
        # velha não existe mais (retomada só teria a nova). ---
        record_vault_state("password_switch", stage="rekey")
        if lock is not None:
            lock.update(phase="rekey")
            # Ainda é seguro cancelar até aqui: o DB não foi re-chaveado.
            lock.check("decrypt")
    except Exception:
        quarantine.recover_rewrap(old_key)
        if sentinel_removed or (sentinel_was_present and not sentinel_exists()):
            create_sentinel(old_key)
        clear_vault_state()
        raise
    try:
        from pwm import db as _db

        rekeyed = _db.rekey_database(new_key)
    except Exception as e:  # noqa: BLE001 — fase retomável (crash/falha de IO)
        try:
            quarantine.recover_rewrap(old_key)
        except Exception:
            log.exception("quarantine rewrap rollback failed after rekey error")
        return {
            "stage": "rekey",
            "complete": False,
            "decrypt": stage_decrypt,
            "failed": [{"id": "database", "error": str(e)}],
        }

    # --- fase 3: reconfirm — sentinela nova (0 `.aes` no meio) ---
    record_vault_state("password_switch", stage="reconfirm")
    _maintenance.touch_marker(phase="reconfirm", rekey_done=True)
    if lock is not None:
        lock.update(phase="reconfirm", rekey_done=True)
        lock.check("reconfirm")
    stage_reconfirm = _switch_reconfirm(new_key)

    clear_vault_state()
    try:
        quarantine.commit_rewrap()
    except Exception:
        log.exception("could not remove quarantine rewrap backups")
    return {
        "stage": "reconfirm",
        "complete": True,
        "rekeyed": rekeyed,
        "decrypt": stage_decrypt,
        "reconfirm": stage_reconfirm,
    }


def _switch_decrypt(old_key: bytes) -> dict:
    """Fase 1: decifra todos os `.aes` dos dois namespaces para diretórios.

    Idempotente: `.aes` sem diretório-alvo é decifrado; sem `.aes` é no-op.
    Copia de `restore_all` com relatório próprio (phases do plano v1).
    """
    from pwm import profiles_io, session

    results: dict[str, list] = {"decrypted": [], "skipped": [], "failed": []}
    from pwm import config as _config

    real_ids: list[str] = profiles_io.archive_ids(_config.REAL_ARCHIVE_DIR)
    for pid in real_ids:
        try:
            res = session.unlock_profile(pid, old_key)
            if res.status == "unlocked" and not profiles_io.archive_path(pid).exists():
                results["decrypted"].append(pid)
            else:
                # noop = dir + `.aes` coexistindo (real_pending_decrypt): a
                # resolução é manual — a troca de senha não escolhe lado.
                results["failed"].append({"id": pid, "error": res.reason})
        except Exception as e:  # noqa: BLE001 — batch: um falho não derruba os demais
            results["failed"].append({"id": pid, "error": str(e)})

    manager_ids: list[str] = []
    if _config.PROFILES_DIR.exists():
        manager_ids = sorted(p.stem for p in _config.PROFILES_DIR.glob("*.aes"))
    for pid in manager_ids:
        try:
            session.restore_profile(pid, old_key)
            results["decrypted"].append(pid)
        except Exception as e:  # noqa: BLE001
            results["failed"].append({"id": pid, "error": str(e)})

    # D9 (v3): o selo dos metadados vive no domínio da vault key — a fase
    # decrypt desela o inventário com `meta_key_old`; falha individual entra
    # em `failed` (aborta o switch: um metadado selado com a chave antiga
    # viraria irrecuperável depois do reconfirm).
    from pwm import meta

    meta_report = meta.unseal_all(old_key)
    results["decrypted"].extend(str(p) for p in meta_report["sealed"])
    results["failed"].extend(meta_report["failed"])

    return results


def _switch_reconfirm(new_key: bytes) -> dict:
    """Fase 2: exige 0 `.aes` e troca a sentinela para a nova chave."""
    archives = archived_profiles()
    if archives:
        raise VaultKeyMismatch(
            "Password change requires all profiles to be decrypted before "
            f"confirmation ({len(archives)} `.aes` remaining).",
            code="vault.reconfirm_needs_decrypted_profiles",
            params={"count": len(archives)},
        )
    invalidate_sentinel()
    create_sentinel(new_key)
    return {"created": True}


# ------------------------------------------------------------------
# Export / import (rescue / troca de máquina)
# ------------------------------------------------------------------


# Formato do manifest embutido no bundle (plano v1 §4.4/D4): torna legível
# um backup fora da CLI estruturada (paste de HD, Live USB) — o sistema
# entende o estado do bundle sem abrir nenhum `.aes`.
BUNDLE_FORMAT = "pwm-vault-export"
BUNDLE_VERSION = 1
SALT_FP_SIZE = 8


class BundleEncryptedState(PwmError, ValueError):
    """Export otimista (`--plaintext`) recusado: existem `.aes` no bundle source."""

    code = "vault.bundle_encrypted"
    default_message = "There are .aes files in the source bundle."


def bundle_archive_counts(
    profiles_dir: Path | None = None,
    real_archive_dir: Path | None = None,
) -> dict[str, int]:
    """Contagem de `.aes` dos dois namespaces (manager + perfis reais)."""
    from pwm import profiles_io

    profiles = profiles_dir or config.PROFILES_DIR
    real_archives = real_archive_dir or config.REAL_ARCHIVE_DIR
    return {
        "aes_manager": len(list(profiles.glob("*.aes"))) if profiles.exists() else 0,
        "aes_real": len(profiles_io.archive_paths(real_archives)),
    }


def _salt_fp(salt: bytes) -> str:
    """Impressão digital curta do salt (8 primeiros bytes em hex)."""
    return salt[:SALT_FP_SIZE].hex()


def export_bundle(
    dest: Path,
    profiles_dir: Path | None = None,
    real_archive_dir: Path | None = None,
    plaintext: bool = False,
) -> Path:
    """Empacota cópias do manager + profiles reais + vault.json + manifest/README.

    `plaintext=True` (fluxo otimista, plano v1 §4.4/D4): recusa com
    `BundleEncryptedState` se existir QUALQUER `.aes` nos dois namespaces —
    nada cifrado sai da máquina. Sem flag: estado misto permitido (é também
    a rota de recuperação catastrófica enquanto a CLI responte), com counts
    no manifest embutido.
    """
    profiles = profiles_dir or config.PROFILES_DIR
    real_archives = real_archive_dir or config.REAL_ARCHIVE_DIR
    vault_path = _vault_path()
    counts = bundle_archive_counts(profiles, real_archives)

    if plaintext and (counts["aes_manager"] or counts["aes_real"]):
        raise BundleEncryptedState(
            f"Plaintext export refused: {counts['aes_manager'] + counts['aes_real']} "
            "`.aes` file(s) present. Decrypt everything first or use the "
            "default export (with `.aes`, readable only with the source password)."
        )

    vault = load_or_create_vault()  # garante que o vault.json existe
    manifest = {
        "format": BUNDLE_FORMAT,
        "version": BUNDLE_VERSION,
        **counts,
        "salt_fp": _salt_fp(base64.b64decode(vault["salt_b64"])),
        "sentinel": sentinel_exists(),
        "created_at": datetime.now(UTC).isoformat(),
    }

    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".tmp")

    def _add_tree(tar: tarfile.TarFile, base: Path, arcroot: str) -> None:
        if not base.exists():
            return
        for f in sorted(base.rglob("*")):
            if f.is_file():
                tar.add(f, arcname=str(Path(arcroot) / f.relative_to(base)))

    with tarfile.open(tmp, "w:gz") as tar:
        _add_tree(tar, profiles, "profiles")
        _add_tree(tar, real_archives, "real-profiles")
        if vault_path.exists():
            tar.add(vault_path, arcname="vault.json")
        manifest_blob = json.dumps(manifest, indent=2).encode("utf-8")
        info = tarfile.TarInfo("manifest.json")
        info.size = len(manifest_blob)
        info.mtime = 0
        tar.addfile(info, io.BytesIO(manifest_blob))
        scripts_payload = _bundle_scripts_payload()
        if scripts_payload is not None:
            blob = json.dumps(
                scripts_payload, ensure_ascii=False, indent=2
            ).encode("utf-8")
            info = tarfile.TarInfo("scripts.json")
            info.size = len(blob)
            info.mtime = 0
            tar.addfile(info, io.BytesIO(blob))
        for path, blob in _bundle_addon_envelopes():
            info = tarfile.TarInfo(f"addons/{path.name}")
            info.size = len(blob)
            info.mtime = 0
            tar.addfile(info, io.BytesIO(blob))
        readme = io.BytesIO(_README.encode())
        info = tarfile.TarInfo("README.txt")
        info.size = len(_README.encode())
        info.mtime = 0
        tar.addfile(info, readme)

    tmp.replace(dest)
    os.chmod(dest, 0o600)
    log.info("Bundle exported: %s", dest)
    return dest


def _bundle_scripts_payload() -> dict | None:
    """Payload da lista de scripts; None se o schema não existir (DB vazio).

    O bundle NUNCA falha por causa dos scripts (docs/scripts-tab-enhanced.md
    E2): schema ausente vira warning e o resto segue.
    """
    try:
        from pwm.scripts import export_scripts

        return export_scripts()
    except Exception as e:  # noqa: BLE001 — resgate não pode quebrar aqui
        log.warning("scripts.json skipped on export: %s", e)
        return None


def _bundle_addon_envelopes() -> list[tuple[Path, bytes]]:
    """Últimos envelopes de add-on persistidos (D-2 de docs/addon-tab.md).

    Erro de leitura em um envelope pula só ele (resgate não quebra).
    """
    folder = config.DATA_DIR / "addon-envelopes"
    if not folder.is_dir():
        return []
    out: list[tuple[Path, bytes]] = []
    for p in sorted(folder.glob("*.json")):
        try:
            blob = p.read_bytes()
            json.loads(blob)  # válidos apenas
        except (OSError, ValueError) as e:
            log.warning("add-on envelope skipped on export (%s): %s", p.name, e)
            continue
        out.append((p, blob))
    return out


def _read_scripts_member(tar: tarfile.TarFile) -> dict | None:
    """Lê `scripts.json` direto do tar (sem extrair para o disco)."""
    try:
        member = tar.getmember("scripts.json")
    except KeyError:
        return None  # bundle antigo (pré-v1.1): segue como hoje
    fh = tar.extractfile(member)
    if fh is None:
        return None
    try:
        payload = json.loads(fh.read().decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        log.warning("unreadable scripts.json in bundle: %s", e)
        return None
    if not isinstance(payload, dict):
        log.warning("unreadable scripts.json in bundle: expected an object")
        return None
    return payload


def _apply_imported_scripts(payload: dict) -> None:
    """Upsert (merge) dos scripts do bundle; erro = warning, ressegue adiante."""
    try:
        from pwm.scripts import ScriptError, import_scripts

        result = import_scripts(payload)
    except ScriptError as e:
        log.warning("scripts.json rejected on import: %s", e)
        return
    except Exception as e:  # noqa: BLE001 — schema ausente/DB ilegível
        log.warning(
            "scripts.json skipped on import (run `pwm init` first?): %s", e
        )
        return
    log.info(
        "scripts.json imported: %d created, %d updated",
        result["created"], result["updated"],
    )


def read_bundle_manifest(src: Path) -> dict:
    """Lê `manifest.json` do bundle; fallback legado conta os membros do tar.

    Bundles pré-manifest (v1.1 e anteriores) continuam importáveis: as
    contagens vêm de `profiles/**.aes`/`real-profiles/**.aes` e `salt_fp`
    fica ausente (sem comparação possível).
    """
    src = Path(src)
    with tarfile.open(src, "r:gz") as tar:
        try:
            member = tar.getmember("manifest.json")
        except KeyError:
            aes_manager = sum(1 for m in tar.getmembers() if m.name.startswith("profiles/") and m.name.endswith(".aes"))
            aes_real = sum(
                1 for m in tar.getmembers()
                if m.name.startswith("real-profiles/") and m.name.endswith(".aes")
            )
            return {
                "format": BUNDLE_FORMAT,
                "version": 0,
                "aes_manager": aes_manager,
                "aes_real": aes_real,
                "salt_fp": None,
                "sentinel": False,
            }
        fh = tar.extractfile(member)
        if fh is None:
            raise ValueError("unreadable manifest.json in bundle")
        manifest = json.loads(fh.read().decode("utf-8"))
        if not isinstance(manifest, dict):
            raise TypeError("manifest.json has an unexpected format")
        return manifest


class BundleSaltMismatch(PwmError, ValueError):
    """`salt_fp` do manifest diverge do vault em disco e `confirm` não veio."""

    code = "vault.bundle_salt_mismatch"
    default_message = "Bundle salt differs from the on-disk vault."


def _envelope_members(tar: tarfile.TarFile) -> dict[str, str]:
    """Membros `addons/<nome>.json` do bundle (v3/D12): `(member, nome)`.

    Nomes com subcaminho/traversal são IGNORADOS (o palco antigo não existe
    mais: o destino é o inventário do selo); sanitização segue o contrato de
    `persist_envelope` (`/` → `_`).
    """
    out: dict[str, str] = {}
    for member in tar.getmembers():
        if not (member.isfile() and member.name.startswith("addons/")
                and member.name.endswith(".json")):
            continue
        stem = member.name[len("addons/"):]
        if not stem or "/" in stem or "\\" in stem:
            log.warning("unexpected addons/ member ignored on import: %s", member.name)
            continue
        out[member.name] = stem.replace("/", "_")
    return out


def _write_extracted_envelopes(tar: tarfile.TarFile, members: dict[str, str], dest_dir: Path) -> int:
    """Extrai envelopes do bundle DIRETO para `addon-envelopes/` (v3/D12):
    o plaintext nasce já dentro do inventário do selo — o lock seguinte
    (ou o re-selo do atexit do CLI) o cobre. Escrita atômica 0600."""
    import os as _os

    env_dir = dest_dir / "addon-envelopes"
    written = 0
    for member_name, stem in sorted(members.items()):
        fh = tar.extractfile(member_name)
        if fh is None:
            continue
        env_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        target = env_dir / stem
        tmp = target.with_suffix(".json.tmp")
        try:
            tmp.write_bytes(fh.read())
            tmp.replace(target)
            _os.chmod(target, 0o600)
            written += 1
        except OSError as e:
            tmp.unlink(missing_ok=True)
            log.warning("bundle envelope not extracted (%s): %s", stem, e)
    return written


def import_bundle(
    src: Path,
    dest_dir: Path | None = None,
    *,
    confirm: bool = False,
) -> dict:
    """Restaura profiles/, vault.json e scripts a partir de um bundle.

    Confirmar salt importado (plano v1 §4.4/D4): `salt_fp` do manifest divergente
    do vault em disco exige `confirm=True` (CLI: prompt; API: campo `confirmed`)
    — sobrescreve o salt local e os `.aes` locais deixam de ser abríveis.

    v3/D12: membros `addons/<id>.json` extraídos para `addon-envelopes/`
    (inventário do selo) — nunca para um palco solto em `data/addons/`.

    Retorna resumo `{aes_manager, aes_real, salt_fp, sentinel_born: bool}`.
    """
    dest_dir = dest_dir or config.DATA_DIR
    src = Path(src)
    manifest = read_bundle_manifest(src)
    current = load_vault()
    if (
        manifest.get("salt_fp")
        and current
        and _salt_fp(base64.b64decode(current["salt_b64"])) != manifest["salt_fp"]
        and not confirm
    ):
        raise BundleSaltMismatch(
            "The bundle comes from an installation with a different salt. "
            "Restoring overwrites this vault: local `.aes` files become "
            "unreadable on this machine. Repeat with explicit confirmation "
            "to proceed."
        )

    with tarfile.open(src, "r:gz") as tar:
        # lê ANTES da extração: scripts.json não pode cair no DATA_DIR
        scripts_payload = _read_scripts_member(tar)
        envelopes = _envelope_members(tar)
        safe_extractall(
            tar, dest_dir, skip={"scripts.json", *envelopes.keys()}
        )
        _write_extracted_envelopes(tar, envelopes, dest_dir)
    if scripts_payload is not None:
        _apply_imported_scripts(scripts_payload)
    # A chave do cofre pode ter mudado com o vault.json importado: o sentinel
    # antigo não serve mais — volta ao fluxo de "primeira vez" (409 no
    # unlock auto) para o usuário reconfirmar a senha mestre.
    invalidate_sentinel()
    log.info("Bundle imported to %s", dest_dir)
    return {
        "aes_manager": manifest.get("aes_manager", 0),
        "aes_real": manifest.get("aes_real", 0),
        "salt_fp": manifest.get("salt_fp"),
        "confirmed": confirm,
    }


def validate_bundle_key(src: Path, vault_key: bytes) -> bool:
    """True se a chave abrir TODOS os `.aes` contidos no bundle (v1 §4.6).

    Contraparte tar-based de `key_opens_all_archives`: o stream de decrypt
    lê o membro direto do tar (via `pwm/crypto.py decrypt_check_stream`),
    sem extração prévia em disco e sem plaintext materializado. Nova
    exceção (tar inválido) propaga para o chamador tratar como 400.
    """
    from pwm.crypto import decrypt_check_stream

    with tarfile.open(src, "r:gz") as tar:
        aes_members = [
            m for m in tar.getmembers()
            if (m.name.startswith("profiles/") or m.name.startswith("real-profiles/"))
            and m.name.endswith(".aes")
        ]
        for member in aes_members:
            fin = tar.extractfile(member)
            if fin is None:
                return False
            try:
                decrypt_check_stream(fin, vault_key, member.name)
            except Exception:  # noqa: BLE001 — binário: todos abrem ou nada
                log.debug("Bundle key probe failed for %s", member.name)
                return False
    return True


def safe_extractall(
    tar: tarfile.TarFile, dest_dir: Path, skip: set[str] | None = None
) -> None:
    """Extração sem path traversal (rejeita absolutos e '..' para fora).

    `skip`: membros processados fora da extração (ex.: `scripts.json`, que vai
    para o DB) e que não devem ficar no disco.
    """
    skip = skip or set()
    dest_root = dest_dir.resolve()
    members = [m for m in tar.getmembers() if m.name not in skip]
    for member in members:
        target = (dest_dir / member.name).resolve()
        if target != dest_root and dest_root not in target.parents:
            raise ValueError(f"Member outside destination: {member.name}")
    tar.extractall(dest_dir, members=members, filter="data")
