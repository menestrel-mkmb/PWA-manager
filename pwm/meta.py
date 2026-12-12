"""Selo dos metadados do manager (plano vault-n-backup v3 — Fase 3 do mestre).

Após a Fase 2 o DB em repouso é SQLCipher; os vizinhos dele continuam
plaintext. Este módulo sela (PWM2) e desela o inventário declarativo de
artefatos **privativos do manager** (envelopes de add-on, diários, snapshots,
config vivo, backups raw de add-on) — docs/plans/vault-n-backup-v3.md:

- **D1** — `meta_key = HKDF(vault_key, info=b"pwm-meta")` (mesmo padrão da
  `db_key`): vive só na RAM no ciclo unlock↔lock (adapter) ou no tempo de
  vida do processo (CLI, D10).
- **D2** — formato PWM2 (`pwm/crypto`), `<arquivo>.aes` ao lado do original.
- **D3** — filesystem é o estado do selo: plain = aberto; `.aes` = selado.
- **D4** — conflito honesto: `unseal_all` prefere o `.aes`; `seal_all` recusa
  quando plaintext e `.aes` coexistem — nunca escolhe sozinho qual lado vale.
- **D11** — backups de add-on (`backups/addon-store/<pid>/<aid>/<ts>/`) são
  selados por DIRETÓRIO: tar (stdlib) → PWM2 streaming → `<ts>.tar.aes`.

Invariantes (I3): nunca apagar a única cópia — o selo prova o `.aes`
(`decrypt_check`) antes de remover o plaintext; o deselo descifra para
`.tmp` e só promove por `replace` (o GCM autentica ANTES da promoção).
Selo e deselo rodam sob `profile_ops()` (I4) — serializados contra
`publish_config`/addons nos dois sentidos.
"""

import os
import shutil
import tarfile
from pathlib import Path
from typing import Any

from pwm import config
from pwm.logging_config import get_logger
from pwm.oplock import profile_ops

log = get_logger("meta")

META_INFO = b"pwm-meta"

# Arquivos soltos na raiz do DATA_DIR (F3.c/F3.d do mestre).
META_FILES = (
    "addon-state.json",
    "addon-install.json",
    "addon-policy.json",
    "config.complete.json",
    "config.last_valid.json",
)

ENVELOPES_DIR = "addon-envelopes"
POLICY_BACKUPS_DIR = "policy-backups"
ADDON_STORE_DIRNAME = "addon-store"
TAR_AES_SUFFIX = ".tar.aes"
JSON_AES_SUFFIX = ".json.aes"


def derive_meta_key(vault_key: bytes) -> bytes:
    """Subchave HKDF da vault key com domínio dedicado (`pwm-meta`).

    Mesma receita de `pwm.db.derive_db_key` (D1): salt None, HKDF-SHA256,
    tamanho vindo de `settings.aes_key_size`.
    """
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    from pwm.config import get_settings

    return HKDF(
        algorithm=hashes.SHA256(),
        length=get_settings().aes_key_size,
        salt=None,
        info=META_INFO,
    ).derive(vault_key)


def _aes_path(plain: Path) -> Path:
    """Par `.aes` do plaintext: `<nome>.aes` ao lado do original (D2)."""
    return Path(str(plain) + ".aes")


def _file_targets() -> list[Path]:
    """Inventário de arquivos seláveis — lido em TEMPO de chamada para
    respeitar monkeypatch/env nos testes (convenção do repo).

    Enumera o lado PLAIN **e** o lado `.aes`: depois de um passe de selo o
    plaintext não existe mais (D3) — o par do selo seguinte precisa nascer
    do suffixo `*.json.aes` (a chave de derivação dos DOS lados é a mesma)."""
    from pwm.config import DATA_DIR

    targets: dict[Path, None] = {}
    for name in META_FILES:
        targets[DATA_DIR / name] = None
    for sub in (ENVELOPES_DIR, POLICY_BACKUPS_DIR):
        folder = DATA_DIR / sub
        if folder.is_dir():
            for p in sorted(folder.glob("*.json")):
                targets[p] = None
            for p in sorted(folder.glob("*.aes")):
                # `*.json` selado vira `<nome>.json.aes` (D2): o lado `.aes`
                # deriva o plaintext de volta (strip do `.aes` final apenas).
                targets[p.with_suffix("")] = None
    targets[config.LIVE_CONFIG_PATH] = None
    return list(targets)


def _file_pairs() -> list[tuple[Path, Path]]:
    """Pares `(plaintext, .aes)` do inventário de arquivos."""
    return [(t, _aes_path(t)) for t in _file_targets()]


def _dir_pairs() -> list[tuple[Path, Path]]:
    """Pares `(diretório <ts>/, <ts>.tar.aes)` dos backups de add-on (D11).

    Estrutura: `backups/addon-store/<profile>/<addon>/<ts>/` — a folha `<ts>`
    é o diretório de backup; o selo vive no nível do `<addon>`.
    """
    store = config.BACKUP_DIR / ADDON_STORE_DIRNAME
    if not store.is_dir():
        return []
    pairs: dict[Path, Path] = {}
    for aid_dir in sorted(store.glob("*/*")):
        if not aid_dir.is_dir():
            continue
        for entry in sorted(aid_dir.iterdir()):
            if entry.is_dir() and not entry.name.startswith("."):
                pairs.setdefault(entry, aid_dir / f"{entry.name}{TAR_AES_SUFFIX}")
            elif entry.name.endswith(TAR_AES_SUFFIX):
                ts_name = entry.name[: -len(TAR_AES_SUFFIX)]
                pairs.setdefault(aid_dir / ts_name, entry)
    return sorted(pairs.items())


def sealed_any() -> bool:
    """True quando qualquer artefato do inventário está `.aes` (selado)."""
    for plain, aes in [*_file_pairs(), *_dir_pairs()]:
        if aes.exists():
            return True
    return False


def conflicts() -> list[Path]:
    """Pares do inventário com plaintext e `.aes` coexistindo (D4 não
    resolvido) — precondition do `change-master-password` (v3 §4.2)."""
    out: list[Path] = []
    for plain, aes in [*_file_pairs(), *_dir_pairs()]:
        if plain.exists() and aes.exists():
            out.append(plain)
    return out


# ------------------------------------------------------------------ unseal


def unseal_all(vault_key: bytes) -> dict[str, list[Any]]:
    """Desela TODO o inventário que estiver `.aes` (unlock/warm-up/gate).

    - `sealed`: alvos deselados neste passe (plaintext promovido);
    - `plain`: alvos já plaintext (no-op — registrados para relatório);
    - `conflicts`: plaintext e `.aes` coexistiam → unseal PREFERE o `.aes`
      (D4 — resolução do ciclo interrompido, conteúdo idêntico);
    - `failed`: deselo falhou (`.aes` preservado, nada apagado — I3).
    """
    meta_key = derive_meta_key(vault_key)
    results: dict[str, list[Any]] = {
        "sealed": [],
        "plain": [],
        "conflicts": [],
        "failed": [],
    }
    with profile_ops():
        for plain, aes in _file_pairs():
            if not aes.exists():
                if plain.exists():
                    results["plain"].append(plain)
                continue
            coexisted = plain.exists()
            try:
                _unseal_file(plain, aes, meta_key)
            except Exception as e:  # noqa: BLE001 — falha individual não derruba o passe
                results["failed"].append({"id": str(plain), "error": str(e)})
                log.warning("unseal falhou em %s: %s", plain.name, e)
                continue
            results["conflicts" if coexisted else "sealed"].append(plain)
        for plain_dir, tar_aes in _dir_pairs():
            if not tar_aes.exists():
                continue
            coexisted = plain_dir.exists()
            try:
                _unseal_dir(plain_dir, tar_aes, meta_key)
            except Exception as e:  # noqa: BLE001
                results["failed"].append({"id": str(plain_dir), "error": str(e)})
                log.warning("unseal falhou em %s: %s", plain_dir.name, e)
                continue
            results["conflicts" if coexisted else "sealed"].append(plain_dir)
    if results["sealed"] or results["failed"] or results["conflicts"]:
        log.info(
            "unseal: %d aberto(s), %d conflito(s), %d falha(s)",
            len(results["sealed"]),
            len(results["conflicts"]),
            len(results["failed"]),
        )
    return results


def _unseal_file(plain: Path, aes: Path, meta_key: bytes) -> None:
    """Descifra `.aes` → `<plain>.tmp` → replace → remove `.aes` (I3).

    A autenticação GCM acontece ANTES da promoção: falha apaga o tmp e
    preserva o `.aes`; nada é removido sem prova.
    """
    from pwm.crypto import decrypt_profile_to_file

    plain.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(plain) + ".tmp")
    try:
        decrypt_profile_to_file(aes, meta_key, tmp)
        tmp.replace(plain)
        os.chmod(plain, 0o600)
    finally:
        tmp.unlink(missing_ok=True)
    aes.unlink()
    log.info("Metadado deselado: %s", plain.name)


def _unseal_dir(plain_dir: Path, tar_aes: Path, meta_key: bytes) -> None:
    """Deselo de backup de add-on por diretório (D11): `.tar.aes` → tar →
    `safe_extractall` (sem path traversal) → remove tar + `.tar.aes`."""
    from pwm.crypto import decrypt_profile_to_file
    from pwm.vault import safe_extractall

    tmp_tar = Path(str(plain_dir) + ".unpack.tar")
    try:
        decrypt_profile_to_file(tar_aes, meta_key, tmp_tar)
        if plain_dir.exists():
            shutil.rmtree(plain_dir)  # autenticado: o tar é a única cópia válida
        plain_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tarfile.open(tmp_tar) as tar:
            safe_extractall(tar, plain_dir)
    finally:
        tmp_tar.unlink(missing_ok=True)
    tar_aes.unlink()
    log.info("Backup de add-on deselado: %s", plain_dir.name)


# ------------------------------------------------------------------ seal


def seal_all(vault_key: bytes, only: set[Path] | None = None) -> dict[str, list[Any]]:
    """Sela TODO o inventário plaintext (lock/shutdown/re-selo de CLI).

    - `sealed`: alvos selados neste passe (prova `decrypt_check` antes de
      remover o plaintext — I3);
    - `skipped`: plaintext e `.aes` coexistem → CONFLITO honesto (D4), o
      plaintext é preservado e o passe segue;
    - `failed`: cifragem/prova falhou (plaintext preservado, output próprio
      removido).

    `only` (D10): re-selo do conjunto rastreado pelo processo CLI — restringe
    o passe aos caminhos que ESTE processo deselou (nunca sela em cima de
    sessão alheia do adapter).

    Chave divergente não sela: `lock_all` pode ter recusado a mesma chave
    (sessão velha/senha errada) e selar aqui guardaria o plaintext sob uma
    `meta_key` que o próximo unlock não deriva — e o plaintext já teria sido
    apagado.
    """
    from pwm.vault import VaultKeyMismatch, assert_key_matches_archives

    try:
        assert_key_matches_archives(vault_key)
    except VaultKeyMismatch as e:
        log.warning("Selo abortado (chave divergente): %s", e)
        return {
            "sealed": [],
            "skipped": [],
            "failed": [{"id": "vault_key", "error": str(e)}],
        }

    meta_key = derive_meta_key(vault_key)
    results: dict[str, list[Any]] = {"sealed": [], "skipped": [], "failed": []}
    with profile_ops():
        for plain, aes in _file_pairs():
            if only is not None and plain not in only:
                continue
            _cleanup_tmp(plain)
            if not plain.exists():
                continue
            if aes.exists():
                results["skipped"].append(plain)
                log.warning(
                    "Selo recusado (plaintext e .aes coexistem): %s", plain.name
                )
                continue
            try:
                _seal_file(plain, aes, meta_key)
            except Exception as e:  # noqa: BLE001 — falha individual não derruba o passe
                results["failed"].append({"id": str(plain), "error": str(e)})
                log.warning("seal falhou em %s: %s", plain.name, e)
                continue
            results["sealed"].append(plain)
        for plain_dir, tar_aes in _dir_pairs():
            if only is not None and plain_dir not in only:
                continue
            if not plain_dir.exists():
                continue
            if tar_aes.exists():
                results["skipped"].append(plain_dir)
                log.warning(
                    "Selo recusado (dir e .tar.aes coexistem): %s", plain_dir.name
                )
                continue
            try:
                _seal_dir(plain_dir, tar_aes, meta_key)
            except Exception as e:  # noqa: BLE001
                results["failed"].append({"id": str(plain_dir), "error": str(e)})
                log.warning("seal falhou em %s: %s", plain_dir.name, e)
                continue
            results["sealed"].append(plain_dir)
    if results["sealed"] or results["skipped"] or results["failed"]:
        log.info(
            "seal: %d selado(s), %d conflito(s), %d falha(s)",
            len(results["sealed"]),
            len(results["skipped"]),
            len(results["failed"]),
        )
    return results


def _seal_file(plain: Path, aes: Path, meta_key: bytes) -> None:
    """Cifra plaintext → `.aes`, PROVA (`decrypt_check`) e só então apaga."""
    from pwm.crypto import decrypt_check, encrypt_profile_from_file

    encrypt_profile_from_file(plain, meta_key, aes)
    try:
        decrypt_check(aes, meta_key)
    except Exception:
        aes.unlink(missing_ok=True)  # output próprio falho — plaintext intacto
        raise
    plain.unlink()
    log.info("Metadado selado: %s", plain.name)


def _seal_dir(plain_dir: Path, tar_aes: Path, meta_key: bytes) -> None:
    """Selo de backup de add-on por diretório (D11): tar → PWM2 → prova →
    remove diretório e tar intermediário."""
    from pwm.crypto import decrypt_check, encrypt_profile_from_file

    tar_plain = Path(str(tar_aes)[: -len(".aes")])  # <ts>.tar
    try:
        with tarfile.open(tar_plain, "w") as tar:
            for f in sorted(plain_dir.rglob("*")):
                if f.is_file() or f.is_symlink():
                    tar.add(f, arcname=str(f.relative_to(plain_dir)))
        encrypt_profile_from_file(tar_plain, meta_key, tar_aes)
        decrypt_check(tar_aes, meta_key)
        tar_plain.unlink()
        shutil.rmtree(plain_dir)
    except Exception:
        tar_plain.unlink(missing_ok=True)
        tar_aes.unlink(missing_ok=True)  # output próprio falho — diretório intacto
        raise
    log.info("Backup de add-on selado: %s", tar_aes.name)


def _cleanup_tmp(plain: Path) -> None:
    """Resíduos `.tmp` do write atômico (crash pré-replace): plaintext cru
    dos MESMOS dados — removidos no passe do selo (v3 §4.3)."""
    candidates = [Path(str(plain) + ".tmp")]
    try:
        candidates.append(plain.with_suffix(".json.tmp"))
    except ValueError:
        pass
    for tmp in candidates:
        try:
            tmp.unlink(missing_ok=True)
        except OSError as e:
            log.warning("resíduo .tmp não removido (%s): %s", tmp.name, e)
