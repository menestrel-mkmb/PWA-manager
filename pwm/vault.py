"""Cofre portátil: descritor não-secreto que permite rederivar a chave
mestra em outra máquina apenas com a senha + os arquivos criptografados.

`data/vault.json` guarda somente KDF/salt (público). A chave nunca é salva.
Incluído no `export_bundle` para que o resgate pós-formatação não dependa
do banco SQLite (Fase 6, decisão D1).
"""
import base64
import io
import json
import os
import tarfile
from datetime import UTC, datetime
from pathlib import Path

from pwm import config
from pwm.crypto import decrypt_profile, derive_key, encrypt_profile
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


def load_or_create_vault() -> dict:
    """Retorna o vault existente, promove do DB, ou cria um novo."""
    existing = load_vault()
    if existing:
        return existing
    migrated = _migrate_from_db()
    if migrated:
        return migrated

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
    """
    for path in paths[:limit]:
        try:
            decrypt_profile(path, vault_key)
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


# ------------------------------------------------------------------
# Export / import (rescue / troca de máquina)
# ------------------------------------------------------------------


def export_bundle(
    dest: Path,
    profiles_dir: Path | None = None,
    real_archive_dir: Path | None = None,
) -> Path:
    """Empacota cópias do manager + profiles reais + vault.json + README."""
    profiles = profiles_dir or config.PROFILES_DIR
    real_archives = real_archive_dir or config.REAL_ARCHIVE_DIR
    vault_path = _vault_path()
    load_or_create_vault()  # garante que o vault.json existe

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


def import_bundle(src: Path, dest_dir: Path | None = None) -> None:
    """Restaura profiles/, vault.json e scripts a partir de um bundle."""
    dest_dir = dest_dir or config.DATA_DIR
    src = Path(src)
    with tarfile.open(src, "r:gz") as tar:
        # lê ANTES da extração: scripts.json não pode cair no DATA_DIR
        scripts_payload = _read_scripts_member(tar)
        safe_extractall(tar, dest_dir, skip={"scripts.json"})
    if scripts_payload is not None:
        _apply_imported_scripts(scripts_payload)
    # A chave do cofre pode ter mudado com o vault.json importado: o sentinel
    # antigo não serve mais — volta ao fluxo de "primeira vez" (409 no
    # unlock auto) para o usuário reconfirmar a senha mestre.
    invalidate_sentinel()
    log.info("Bundle importado para %s", dest_dir)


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
