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
from datetime import UTC, datetime
from pathlib import Path

from pwm import config
from pwm.crypto import decrypt_check, decrypt_profile, derive_key, encrypt_profile
from pwm.logging_config import get_logger

log = get_logger("vault")

VAULT_VERSION = 1
SALT_SIZE = 16
DEFAULT_ITERATIONS = 600_000
_README = """PWA Manager — bundle de recuperação
====================================

Este arquivo contém:
  profiles/*.aes        -> cópias do manager (persona)
  real-profiles/*.aes   -> profiles REAIS do firefoxpwa (cifrados)
  vault.json            -> descritor de derivação (salt/KDF, NÃO é segredo)
  scripts.json          -> lista de scripts declarativos (prefs em lote)
  addons/<addon>.json   -> último envelope de config de add-on capturado
                          (docs/addon-tab.md; import manual via
                          `pwm addon import`)

Para restaurar em outra máquina (ou após formatar):
  1. Instale o PWA Manager e rode `pwm init` (define a senha de admin).
  2. `pwm vault import <este-arquivo.tar.gz>` (arquivos + scripts, merge por id)
  3. `pwm restore --all`  (pede a master password)
  4. `pwm sync` para reconciliar o estado.

Os envelopes de add-on (addons/*.json) saem em claro (leitura pós-unlock,
R1) e aterrissam em `data/addon-envelopes/` na importação; se o cofre estiver
selado, eles são SELADOS no próximo ciclo de lock (transição documentada do
selo dos metadados — v3).

A senha mestra NÃO está neste bundle e nunca é armazenada.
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
        log.error("vault.json ilegível: %s", e)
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
    log.info("vault.json migrado de runtime_state.crypto_salt")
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
            f"{VAULT_MISSING} — vault.json existe mas está ilegível; "
            "restaure-o do backup antes de continuar."
        )
    if _local_db_is_encrypted():
        raise VaultMissingError(
            f"{VAULT_MISSING} — DB cifrado sem vault.json; "
            "restaure o vault.json do backup antes de continuar."
        )

    if archived_profiles():
        raise VaultMissingError(
            f"{VAULT_MISSING} — restaure `vault.json` do backup "
            "(ou `pwm vault import`) antes de continuar."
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
    log.info("vault.json criado")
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
    log.info("sentinel da chave criado")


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
        log.warning("não foi possível remover o sentinel: %s", e)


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
    "Essa senha não abre os perfis já criptografados. Para trocar a senha "
    "mestre, é preciso descriptografar todos os perfis antes (ative todas as "
    "personas e rode o Sync até não restar nenhum arquivo `.aes`) e então "
    "confirmar a nova senha."
)

SENTINEL_MISMATCH = (
    "A chave desta sessão não é a que está no sentinel da primeira execução. "
    "Se você não trocou de senha, feche e abra a sessão de novo. Se trocou, "
    "remova `key-sentinel.aes` do diretório de dados e confirme a nova senha "
    "no próximo login."
)


class VaultKeyMismatch(PermissionError):
    """A chave não corresponde ao cofre existente.

    Herda de PermissionError: `adapter/routes/recovery.py:136` já converte
    essa exceção em 409 na rota de resolução de anomalias.
    """


# Mensagem genérica do guard de vault ausente (plano v1 §4.2, decisão #3 do
# §7): não discrimina a causa (salt novo sob `.aes` órfã vs cofre perdido) —
# a dica de enumeração não deve nascer aqui.
VAULT_MISSING = "salt ou senha mestra incorreta ou ausente"


class VaultMissingError(PermissionError):
    """Cofre ausente/ilegível com `.aes` já existentes (plano v1 §4.2).

    Nunca há geração de salt novo sob `.aes` órfãos: o salt antigo é a única
    coisa que abre eles — criar cofre novo não é recuperação, é perda. Herda
    de PermissionError para herdar o mapeamento 409 das superfícies HTTP.
    """


def archived_profiles() -> list[Path]:
    """Todos os `.aes` dos dois namespaces, do menor para o maior.

    `REAL_ARCHIVE_DIR` (profiles reais do firefoxpwa) e `PROFILES_DIR`
    (cópias do manager) são os dois que `pwm.session.restore_all` restaura.
    `config.*` lido em tempo de chamada para respeitar monkeypatch/env nos
    testes (`tests/conftest.py:38-39`).
    """
    paths: list[Path] = []
    for directory in (config.REAL_ARCHIVE_DIR, config.PROFILES_DIR):
        if directory.exists():
            paths.extend(directory.glob("*.aes"))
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
            log.debug("Prova de abertura não passou em %s: %s", path.name, e)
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
            raise VaultKeyMismatch(ARCHIVE_KEY_MISMATCH)
        return
    if sentinel_exists() and not verify_sentinel(vault_key):
        raise VaultKeyMismatch(SENTINEL_MISMATCH)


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
            log.debug("Prova completa não passou em %s: %s", path.name, e)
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


def switch_precondition() -> tuple[str | None, str | None]:
    """Primeira precondição que impede a troca: (reason, hint); ok = (None, None).

    Fonte única de paridade CLI/API (D1): a troca NÃO roda com perfis
    criptografados — nem iniciando, nem retomando. O guard vale nos
    chamadores (CLI/API); `run_password_switch` segue assumindo o contrato
    já validado.
    """
    from pwm import effective, meta, profiles_io

    if archived_profiles():
        return (
            "encrypted_profiles",
            (
                "Existem perfis criptografados (.aes) — desbloqueie/restaure "
                "todos os perfis (os reais do firefoxpwa e as cópias do "
                "manager, de volta a diretórios) antes de trocar a senha."
            ),
        )
    if profiles_io.running_profile_dirs():
        return (
            "profiles_in_use",
            "Feche os apps (PWAs/Firefox) que estão usando perfis e tente de novo.",
        )
    if effective.reconcile_pending() or effective.get_pending():
        return (
            "pending",
            "Rode 'pwm sync' e garanta que 'pwm pending' esteja vazio antes da troca.",
        )
    if not sentinel_exists():
        return (
            "no_sentinel",
            (
                "O cofre nunca foi confirmado nesta instalação — desbloqueie "
                "na tela de unlock."
            ),
        )
    try:
        state = read_vault_state() or {}
    except Exception:  # noqa: BLE001 — DB cifrado sem chave na RAM: sem fase
        state = {}
    if state.get("mode") == "db_migration":
        return ("db_migration", "Migração do cofre em andamento — conclua-a antes.")
    if meta.conflicts():
        return (
            "meta_conflict",
            (
                "Plaintext e .aes dos metadados coexistem — desbloqueie o cofre "
                "para resolver."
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

    sealed_real = (
        len(list(config.REAL_ARCHIVE_DIR.glob("*.aes")))
        if config.REAL_ARCHIVE_DIR.exists()
        else 0
    )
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
        raise ValueError(f"backup_id inválido: {backup_id!r}")
    return config.BACKUP_DIR / backup_id


def backup_personas_scripts() -> dict:
    """Saga step 1 (D5): personas + scripts em `data/backups/pre-switch-<id>/`.

    Plaintext por contrato (exports não sensíveis — `pwm/personas.py`). Falha
    de escrita levanta: o chamador aborta a troca antes de qualquer fase.
    """
    from pwm import personas
    from pwm import scripts as scripts_mod

    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    backup_id = f"{_PRE_SWITCH_PREFIX}{stamp}-{os.urandom(2).hex()}"
    backup_dir = config.BACKUP_DIR / backup_id
    backup_dir.mkdir(parents=True, exist_ok=True)

    payloads = {
        "personas.json": personas.export_personas(include_profiles=True),
        "scripts.json": scripts_mod.export_scripts(),
    }
    manifest: dict = {
        "backup_id": backup_id,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "files": {},
    }
    for filename, payload in payloads.items():
        data = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        target = backup_dir / filename
        target.write_text(data, encoding="utf-8")
        manifest["files"][filename] = {
            "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
            "count": len(payload.get(filename.removesuffix(".json"), [])),
        }
    (backup_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    log.info("backup pré-troca criado: %s", backup_dir)
    return {
        "backup_id": backup_id,
        "dir": str(backup_dir),
        "personas": manifest["files"]["personas.json"]["count"],
        "scripts": manifest["files"]["scripts.json"]["count"],
    }


def verify_pre_switch_backup(backup_id: str) -> dict:
    """Saga step 2: relê o backup do disco e prova integridade (sha256+parse).

    FileNotFoundError = backup_id inexistente; RuntimeError = corrompido.
    """
    backup_dir = password_switch_backup_path(backup_id)
    manifest_path = backup_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Backup inexistente: {backup_id}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    report: dict = {
        "backup_id": backup_id,
        "dir": str(backup_dir),
        "files": {},
    }
    for filename, entry in sorted(manifest.get("files", {}).items()):
        target = backup_dir / filename
        if not target.is_file():
            raise RuntimeError(f"Arquivo ausente no backup: {filename}")
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        if digest != entry.get("sha256"):
            raise RuntimeError(f"Checksum divergente: {filename}")
        payload = json.loads(target.read_text(encoding="utf-8"))
        count = len(payload.get(filename.removesuffix(".json"), []))
        if count != entry.get("count"):
            raise RuntimeError(f"Contagem divergente: {filename}")
        report["files"][filename] = {"count": count}
    return report


def run_password_switch(old_key: bytes, new_key: bytes) -> dict:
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
        raise RuntimeError("Migração do cofre em andamento; conclua-a antes.")
    del state, mode

    # --- fase 1: decrypt-all (idempotente: presença de .aes decide) ---
    record_vault_state("password_switch", stage="decrypt")
    stage_decrypt = _switch_decrypt(old_key)
    if stage_decrypt["failed"] or stage_decrypt["skipped"]:
        return {
            "stage": "decrypt",
            "complete": False,
            **stage_decrypt,
        }

    # --- fase 2: rekey do SQLCipher (P4: a db_key deriva da senha — sem
    # esta fase o próximo unlock não abre o DB). ANTES do reconfirm de
    # propósito: a chave ANTIGA ainda está viva na RAM/sentinela, e é ela
    # que precisa abrir o DB para o export; depois do reconfirm a senha
    # velha não existe mais (retomada só teria a nova). ---
    record_vault_state("password_switch", stage="rekey")
    try:
        from pwm import db as _db

        rekeyed = _db.rekey_database(new_key)
    except Exception as e:  # noqa: BLE001 — fase retomável (crash/falha de IO)
        return {
            "stage": "rekey",
            "complete": False,
            "decrypt": stage_decrypt,
            "failed": [{"id": "database", "error": str(e)}],
        }

    # --- fase 3: reconfirm — sentinela nova (0 `.aes` no meio) ---
    record_vault_state("password_switch", stage="reconfirm")
    stage_reconfirm = _switch_reconfirm(new_key)

    clear_vault_state()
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

    real_ids: list[str] = []
    if _config.REAL_ARCHIVE_DIR.exists():
        real_ids = sorted(p.stem for p in _config.REAL_ARCHIVE_DIR.glob("*.aes"))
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
            "A troca de senha precisa de todos os perfis descriptografados "
            f"antes da confirmação (restam {len(archives)} `.aes`)."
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


class BundleEncryptedState(ValueError):
    """Export otimista (`--plaintext`) recusado: existem `.aes` no bundle source."""


def bundle_archive_counts(
    profiles_dir: Path | None = None,
    real_archive_dir: Path | None = None,
) -> dict[str, int]:
    """Contagem de `.aes` dos dois namespaces (manager + perfis reais)."""
    profiles = profiles_dir or config.PROFILES_DIR
    real_archives = real_archive_dir or config.REAL_ARCHIVE_DIR
    return {
        "aes_manager": len(list(profiles.glob("*.aes"))) if profiles.exists() else 0,
        "aes_real": len(list(real_archives.glob("*.aes"))) if real_archives.exists() else 0,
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
            f"Export plaintext recusado: {counts['aes_manager'] + counts['aes_real']} "
            "arquivo(s) `.aes` presentes. Descriptografe tudo primeiro ou use o "
            "export padrão (com `.aes`, legível só com a senha de origem)."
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
    log.info("Bundle exportado: %s", dest)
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
        log.warning("scripts.json pulado no export: %s", e)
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
            log.warning("envelope de addon pulado no export (%s): %s", p.name, e)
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
        log.warning("scripts.json ilegível no bundle: %s", e)
        return None
    if not isinstance(payload, dict):
        log.warning("scripts.json ilegível no bundle: esperado objeto")
        return None
    return payload


def _apply_imported_scripts(payload: dict) -> None:
    """Upsert (merge) dos scripts do bundle; erro = warning, ressegue adiante."""
    try:
        from pwm.scripts import ScriptError, import_scripts

        result = import_scripts(payload)
    except ScriptError as e:
        log.warning("scripts.json rejeitado no import: %s", e)
        return
    except Exception as e:  # noqa: BLE001 — schema ausente/DB ilegível
        log.warning(
            "scripts.json pulado no import (rode `pwm init` antes?): %s", e
        )
        return
    log.info(
        "scripts.json importado: %d criado(s), %d atualizado(s)",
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
            raise ValueError("manifest.json ilegível no bundle")
        manifest = json.loads(fh.read().decode("utf-8"))
        if not isinstance(manifest, dict):
            raise TypeError("manifest.json no formato inesperado")
        return manifest


class BundleSaltMismatch(ValueError):
    """`salt_fp` do manifest diverge do vault em disco e `confirm` não veio."""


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
            log.warning("membro addons/ inesperado ignorado no import: %s", member.name)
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
            log.warning("envelope do bundle não extraído (%s): %s", stem, e)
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
            "O bundle vem de uma instalação com salt diferente. Restaurar "
            "sobrescreve este vault: `.aes` locais deixam de ser abríveis "
            "nesta máquina. Repita com confirmação explícita para prosseguir."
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
    log.info("Bundle importado para %s", dest_dir)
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
                log.debug("Bundle key probe não passou em %s", member.name)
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
            raise ValueError(f"Membro fora do destino: {member.name}")
    tar.extractall(dest_dir, members=members, filter="data")
