import json
import shutil
import tarfile
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from pwm import vault
from pwm.config import PROFILES_DIR
from pwm.crypto import (
    decrypt_profile_to_file,
    encrypt_profile_from_file,
)
from pwm.logging_config import get_logger
from pwm.oplock import OpLockTimeout, profile_ops
from pwm.paths import safe_component
from pwm.profiles import CACHE_DIRS

log = get_logger("session")


# Marcadores de profile em uso: `.parentlock` (Firefox real) + legados
LOCK_MARKERS = (".parentlock", "lock", ".lock")


class ProfileIntegrityError(RuntimeError):
    """Pack/unpack não bate com o disco: perda de dados evitada a tempo."""


def _has_lock_marker(profile_dir: Path) -> bool:
    for marker in LOCK_MARKERS:
        p = profile_dir / marker
        if p.exists() or p.is_symlink():
            return True
    return False


@dataclass
class ProfileActionResult:
    status: str  # "locked" | "unlocked" | "pending" | "noop" | "conflict"
    profile_id: str
    reason: str = ""


def _packable_files(profile_dir: Path) -> Iterator[Path]:
    """Arquivos/symlinks empacotáveis, EXCLUINDO caches regeneráveis.

    `CACHE_DIRS` (`cache2`, `startupCache`, `shader-cache`) pode ser 90%+ do
    perfil (o de 1,17 GB do OOM de 2026-10-01 era 93% `cache2`) e o Firefox
    reconstroi sozinho — ver docs/fix-oom-crypt.md.
    """
    for f in sorted(profile_dir.rglob("*")):
        rel_parts = f.relative_to(profile_dir).parts
        if rel_parts and rel_parts[0] in CACHE_DIRS:
            continue
        if f.is_file() or f.is_symlink():
            yield f


def _pack_into(tar: tarfile.TarFile, profile_dir: Path) -> None:
    for f in _packable_files(profile_dir):
        tar.add(f, arcname=str(f.relative_to(profile_dir)), recursive=False)




def _pack_profile_to(profile_dir: Path, dest_tar: Path) -> None:
    """Empacota o perfil em TAR **gravado em disco** (arquivo→arquivo).

    Pico de RAM ≈ 1 MB em vez de ~3× o perfil (fix do OOM de 2026-10-01).
    Mesmas exclusões de `_pack_profile`; o tar temporário fica fora do dir
    de origem e o chamador o remove em `finally`.
    """
    with tarfile.open(dest_tar, mode="w", format=tarfile.PAX_FORMAT) as tar:
        _pack_into(tar, profile_dir)




def _unpack_profile_from(tar_path: Path, dest_dir: Path) -> None:
    """Extrai um TAR vindo de `_pack_profile_to`/decriptação em disco."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    if tarfile.is_tarfile(tar_path):
        with tarfile.open(tar_path, mode="r") as tar:
            vault.safe_extractall(tar, dest_dir)
        return
    _unpack_profile_legacy()


def _unpack_profile_legacy() -> None:
    """Formato antigo `path\\x00content`: NÃO é reconstruível com segurança.

    O formato não delimita fim de conteúdo, então falha de forma explícita
    em vez de corromper dados silenciosamente. Novos locks usam TAR.
    """
    raise ValueError(
        "Legacy .aes format (pre-Phase 6) cannot be safely reconstructed. "
        "Re-encrypt the profile with the current version."
    )


# ------------------------------------------------------------------
# Fase 11 (F11-D2): verificação de integridade pack/manifesto
# ------------------------------------------------------------------


def _dir_manifest(profile_dir: Path) -> tuple[int, int]:
    """`(nº de entradas, bytes de arquivos regulares)` no disco — TUDO.

    Conta inclusive `CACHE_DIRS`: é o manifesto do **restore** (o dir
    extraído é exatamente o conteúdo do TAR, inclusive arquivos `.aes`
    legados que ainda guardam caches) e da conferência de ida-e-volta
    lock→unlock. O lock confere contra `_pack_manifest`, que aplica as
    mesmas exclusões do pack.
    """
    count = 0
    size = 0
    for f in profile_dir.rglob("*"):
        if f.is_symlink():
            count += 1
        elif f.is_file():
            count += 1
            size += f.stat().st_size
    return count, size


def _pack_manifest(profile_dir: Path) -> tuple[int, int]:
    """`(nº de entradas, bytes)` do que o pack REALMENTE empacota.

    Mesmo critério de `_packable_files` (exclui `CACHE_DIRS`) — é este par
    que alimenta `_verify_pack_file` no lock, senão um perfil com cache cheio
    daria falso `ProfileIntegrityError`.
    """
    count = 0
    size = 0
    for f in _packable_files(profile_dir):
        if f.is_symlink():
            count += 1
        else:
            count += 1
            size += f.stat().st_size
    return count, size




def _tar_manifest_from(tar_path: Path) -> tuple[int, int]:
    """Mesmo par lido de um TAR em disco (índice de headers, sem o payload)."""
    with tarfile.open(tar_path, mode="r") as tar:
        members = tar.getmembers()
    return len(members), sum(m.size for m in members if m.isreg())




def _verify_pack_file(
    tar_path: Path, expected: tuple[int, int], profile_id: str
) -> None:
    """Idem `_verify_pack` lendo o TAR de disco (caminho de produção)."""
    got = _tar_manifest_from(tar_path)
    if got != expected:
        raise ProfileIntegrityError(
            f"Pack for {profile_id} is incomplete or inconsistent: "
            f"disk={expected} pack={got}"
        )


def _snapshot_dir(profile_dir: Path) -> tuple[tuple[int, int], int]:
    """`(manifesto, carimbo de mtime)` da árvore: detecta mutação em qualquer
    arquivo durante a criptografia (conteúdo alterado muda o mtime do arquivo,
    mesmo com o mesmo tamanho e sem mudar a raiz)."""
    count = 0
    size = 0
    stamp = 0
    for f in profile_dir.rglob("*"):
        st = f.lstat()
        if f.is_symlink():
            count += 1
            stamp = (stamp + st.st_mtime_ns) % (1 << 63)
        elif f.is_file():
            count += 1
            size += st.st_size
            stamp = (stamp + st.st_mtime_ns) % (1 << 63)
    return (count, size), stamp



def _log_pack_start(verb: str, profile_id: str, manifest: tuple[int, int]) -> None:
    """INFO de fase do pack (Fase 4 do plano fix-abba): contagem + tamanho.

    Nunca loga por arquivo; manifestos já calculados no fluxo de verify têm
    custo zero.
    """
    count, size = manifest
    log.info(
        "%s profile %s: %d files, %.1f MB...",
        verb, profile_id, count, size / 1_000_000,
    )


def restore_profile(
    profile_id: str,
    vault_key: bytes,
    *,
    ops_timeout: float | None = None,
) -> Path:
    """Descriptografa `<id>.aes` e reconstrói o diretório do perfil.

    Fase 11 (F11-D3): extração conferida contra o manifesto do blob antes de
    promover o diretório temporário. Plano change-master-password-cycle-v2
    §10.3: a extração conferida CONSUME o `.aes` (paridade F11-D2 com o
    `unlock_profile` real) — dir vira o único estado e o guard da troca de
    senha desbloqueia com o restore; falha na extração preserva o `.aes`.

    `ops_timeout` (Fase 3 do plano fix-abba): watchdog das rotas interativas
    — repassado ao `profile_ops()`; estourou → `OpLockTimeout` (a rota
    traduz em 409 e permite novo clique).
    """
    profile_id = safe_component(profile_id, field="profile id")
    aes_path = PROFILES_DIR / f"{profile_id}.aes"
    if not aes_path.exists():
        raise FileNotFoundError(f"File {aes_path} not found")
    dest = PROFILES_DIR / profile_id
    if dest.exists():
        raise FileExistsError(f"Destination {dest} already exists")

    with profile_ops(timeout=ops_timeout):
        tmp = PROFILES_DIR / f".restore-{profile_id}"
        plain_tar = PROFILES_DIR / f".unpack-{profile_id}.tar"
        if tmp.exists():
            shutil.rmtree(tmp)
        started = time.monotonic()
        log.info("Extracting profile %s -> %s...", profile_id, dest)
        files = 0
        try:
            decrypt_profile_to_file(aes_path, vault_key, plain_tar)
            _unpack_profile_from(plain_tar, tmp)
            expected = _tar_manifest_from(plain_tar)
            files = expected[0]
            got = _dir_manifest(tmp)
            if got != expected:
                raise ProfileIntegrityError(
                    f"Restore for {profile_id} incomplete: archive={expected} disk={got}"
                )
            tmp.replace(dest)  # rename atômico de diretório inteiro
        except Exception:
            if tmp.exists():
                shutil.rmtree(tmp)
            raise
        finally:
            plain_tar.unlink(missing_ok=True)
        # §10.3: extração conferida → o `.aes` sai (paridade F11-D2 com
        # unlock_profile; falha acima levantou ANTES, I3 preservado).
        aes_path.unlink()
    log.info(
        "Profile restored: %s (%d files, %.1fs)",
        dest, files, time.monotonic() - started,
    )
    return dest





def restore_one(
    profile_id: str,
    vault_key: bytes,
    *,
    ops_timeout: float | None = None,
) -> str:
    """Restaura um profile: real (Fase 7) com prioridade, senão cópia do manager.

    Retorna "real" ou "manager" para o chamador reportar a origem.
    """
    from pwm import profiles_io

    if profiles_io.archive_path(profile_id).exists():
        res = unlock_profile(profile_id, vault_key, ops_timeout=ops_timeout)
        if res.status == "unlocked":
            return "real"
        return "real"  # já restaurado/existente

    restore_profile(profile_id, vault_key, ops_timeout=ops_timeout)
    return "manager"


def restore_all(vault_key: bytes, *, ops_timeout: float | None = None) -> dict:
    """Restaura TODOS os arquivos dos dois namespaces (rescue pós-formatação).

    - `data/real-profiles/*.aes`  -> profiles reais (unlock_profile)
    - `data/profiles/*.aes`       -> cópias do manager (restore_profile)
    """
    from pwm import config

    results: dict[str, list] = {"restored": [], "failed": []}

    from pwm import profiles_io

    real_ids: list[str] = profiles_io.archive_ids(config.REAL_ARCHIVE_DIR)
    for pid in real_ids:
        try:
            unlock_profile(pid, vault_key, ops_timeout=ops_timeout)
            results["restored"].append(pid)
        except OpLockTimeout:
            raise  # contenda global: rota interativa devolve 409 (Fase 3)
        except Exception as e:  # noqa: BLE001
            results["failed"].append({"id": pid, "error": str(e)})

    manager_ids: list[str] = []
    if PROFILES_DIR.exists():
        manager_ids = sorted(p.stem for p in PROFILES_DIR.glob("*.aes"))
    for pid in manager_ids:
        try:
            restore_profile(pid, vault_key, ops_timeout=ops_timeout)
            results["restored"].append(pid)
        except OpLockTimeout:
            raise  # contenda global: rota interativa devolve 409 (Fase 3)
        except Exception as e:  # noqa: BLE001
            results["failed"].append({"id": pid, "error": str(e)})

    return results


def restore_many(
    profile_ids: Iterable[str],
    vault_key: bytes,
    *,
    ops_timeout: float | None = None,
) -> dict:
    """Restaura uma lista, resolvendo cada id no namespace correto.

    `OpLockTimeout` PROPAGA: contenda global do lock, não falha do perfil —
    a rota interativa devolve 409 (Fase 3 do plano fix-abba).
    """
    results: dict[str, list] = {"restored": [], "failed": []}
    for pid in profile_ids:
        try:
            restore_one(pid, vault_key, ops_timeout=ops_timeout)
            results["restored"].append(pid)
        except OpLockTimeout:
            raise
        except Exception as e:  # noqa: BLE001
            results["failed"].append({"id": pid, "error": str(e)})
    return results


def archive_profile(
    profile_id: str,
    master_password: bytes,
    *,
    ops_timeout: float | None = None,
) -> Path | None:
    """Criptografa UM perfil descriptografado específico e remove o dir.

    Usado pela resolução de anomalias 'unmanaged_decrypted -> archive'.
    Retorna o caminho do .aes gerado, ou None se o perfil não existe.

    `ops_timeout`: watchdog das rotas interativas (Fase 3 do plano fix-abba).
    """
    profile_id = safe_component(profile_id, field="profile id")
    profile_dir = PROFILES_DIR / profile_id
    if not profile_dir.is_dir():
        return None

    # Guarda de chave (docs/fix-vault-key-mismatch.md §3.2): a prova acontece
    # antes de empacotar nada e levanta VaultKeyMismatch (PermissionError) —
    # adapter/routes/recovery.py já converte em 409 com a mensagem.
    from pwm.vault import assert_key_matches_archives

    assert_key_matches_archives(master_password)

    aes_path = PROFILES_DIR / f"{profile_id}.aes"
    tar_tmp = PROFILES_DIR / f".pack-{profile_id}.tar"
    with profile_ops(timeout=ops_timeout):
        started = time.monotonic()
        try:
            before = _snapshot_dir(profile_dir)
            before_pack = _pack_manifest(profile_dir)
            _log_pack_start("Archiving", profile_id, before[0])
            _pack_profile_to(profile_dir, tar_tmp)
            if before != _snapshot_dir(profile_dir):
                raise ProfileIntegrityError(
                    f"Profile {profile_id} changed during pack (in use?)"
                )
            _verify_pack_file(tar_tmp, before_pack, profile_id)
            encrypt_profile_from_file(tar_tmp, master_password, aes_path)
            if _snapshot_dir(profile_dir) != before:
                aes_path.unlink(missing_ok=True)
                raise ProfileIntegrityError(
                    f"Profile {profile_id} changed after encryption; archive discarded"
                )
            shutil.rmtree(profile_dir)
            log.info(
                "Profile %s archived -> %s (%.1f MB, %.1fs)",
                profile_id, aes_path,
                aes_path.stat().st_size / 1_000_000,
                time.monotonic() - started,
            )
        finally:
            tar_tmp.unlink(missing_ok=True)
    return aes_path



def get_session_salt() -> bytes:
    """Salt estável e portátil, vindo do vault.json (Fase 6).

    Antes vivia no runtime_state (DB) e sumia na formatação, inviabilizando
    a rederivação da chave. Agora é co-locado aos perfis e exportável.
    """
    return vault.get_vault_salt()


# ------------------------------------------------------------------
# Fase 6: lock/unlock de profiles REAIS do firefoxpwa (decisão D2)
# ------------------------------------------------------------------


def _sensitive_snapshot(profile_dir: Path) -> tuple[tuple[int, int], int]:
    """`((nº arquivos/symlinks, bytes), carimbo mtime)` dos dados sensíveis."""
    from pwm import profiles_io

    count = 0
    size = 0
    stamp = 0
    for f in profiles_io.sensitive_file_paths(profile_dir):
        if not (f.is_file() or f.is_symlink()):
            continue
        st = f.lstat()
        count += 1
        stamp = (stamp + st.st_mtime_ns) % (1 << 63)
        if not f.is_symlink():
            size += st.st_size
    return (count, size), stamp


def _pack_sensitive_to(profile_dir: Path, dest_tar: Path) -> None:
    from pwm import profiles_io

    with tarfile.open(dest_tar, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for f in profiles_io.sensitive_file_paths(profile_dir):
            if f.is_file() or f.is_symlink():
                tar.add(f, arcname=str(f.relative_to(profile_dir)), recursive=False)


def _journal_path(profile_id: str) -> Path:
    from pwm import profiles_io

    return profiles_io.archive_path(profile_id).with_name(
        f".{profile_id}.lock-journal.json"
    )


def _write_journal(profile_id: str) -> None:
    path = _journal_path(profile_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"phase": "deleting", "profile": profile_id}))
    tmp.replace(path)


def _clear_journal(profile_id: str) -> None:
    _journal_path(profile_id).unlink(missing_ok=True)


def _recover_lock_journal(profile_id: str) -> None:
    """Conclui lock interrompido após o pacote já verificado existir."""
    from pwm import profiles_io

    journal = _journal_path(profile_id)
    if not journal.exists():
        return
    archive = profiles_io.archive_path(profile_id)
    if archive.exists():
        profile_dir = profiles_io.profile_path(profile_id)
        if profile_dir.is_dir():
            profiles_io.remove_sensitive_data(profile_dir)
        log.warning("Lock journal recovered for %s (cleanup completed)", profile_id)
    journal.unlink(missing_ok=True)


def _conflict_backup_dir(profile_id: str) -> Path:
    from pwm import config

    root = config.BACKUP_DIR / "lock-conflicts"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    dest = root / f"{profile_id}-{ts}"
    n = 0
    while dest.exists():
        n += 1
        dest = root / f"{profile_id}-{ts}-{n}"
    dest.mkdir(parents=True, mode=0o700)
    return dest


def _backup_sensitive_entries(profile_dir: Path, profile_id: str) -> tuple[Path, list[str]]:
    from pwm import profiles_io

    entries = profiles_io.sensitive_entries(profile_dir)
    backup = _conflict_backup_dir(profile_id)
    moved: list[str] = []
    for entry in entries:
        rel = entry.relative_to(profile_dir)
        dst = backup / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(entry), str(dst))
        moved.append(str(rel))
    return backup, moved


def _record_lock_conflict(
    profile_id: str, backup: Path, moved: list[str], restored_files: int
) -> None:
    """Registra conflito (runtime_state) para aviso visível — nunca silencioso."""
    info = {
        "profile_id": profile_id,
        "backup": str(backup),
        "moved": moved,
        "moved_files": len(moved),
        "restored_files": restored_files,
        "ts": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    log.warning(
        "Lock conflict for %s: %d plaintext entr(y/ies) moved to %s; "
        "sealed package restored (%d file(s))",
        profile_id, len(moved), backup, restored_files,
    )
    try:
        from pwm.db import get_runtime_state, set_runtime_state

        state = get_runtime_state("lock_conflicts") or {}
        items = list(state.get("items", []))
        items.append(info)
        set_runtime_state("lock_conflicts", {"items": items[-20:]})
    except Exception as e:  # noqa: BLE001 — aviso é best-effort
        log.warning("Could not persist lock conflict record: %s", e)


def quarantine_profile_sensitive(
    vault_key: bytes,
    profile_id: str,
    *,
    origin: str = "manual",
    entity_name: str = "",
    ops_timeout: float | None = None,
) -> dict:
    """Quarentena os dados sensíveis planos; mantém o pacote `.lock.aes`."""
    from pwm import external, profiles_io, quarantine

    profile_id = safe_component(profile_id, field="profile id")
    external.assert_writable(profiles_io.REAL_PROFILES_DIR)
    with profile_ops(timeout=ops_timeout):
        archive = profiles_io.archive_path(profile_id)
        if not archive.exists():
            raise FileNotFoundError(f"File {archive} not found")
        if profiles_io.is_profile_in_use(profile_id):
            raise PermissionError(
                f"Profile {profile_id} in use: close the app before resolving"
            )
        src = profiles_io.profile_path(profile_id)
        entries = profiles_io.sensitive_entries(src) if src.is_dir() else []
        capsule_id = None
        moved: list[str] = []
        if entries:
            rel_items = [
                str(e.relative_to(src)) for e in entries
            ]
            if not entity_name:
                try:
                    from pwm.db import get_connection

                    with get_connection() as conn:
                        names = [
                            str(r["name"]) for r in conn.execute(
                                "SELECT name FROM sites WHERE profile_id = ?"
                                " ORDER BY name",
                                (profile_id,),
                            ).fetchall()
                        ]
                    entity_name = ", ".join(names)
                except Exception:  # noqa: BLE001
                    entity_name = ""
            capsule = quarantine.create_capsule(
                vault_key,
                anomaly_type="real_pending_decrypt",
                action="quarantine",
                entity_id=profile_id,
                entity_name=entity_name or profile_id,
                origin=origin,
                impact="quarantined",
                path_sources=[{
                    "kind": "dir_items",
                    "root": "real_profile",
                    "path": profile_id,
                    "source_dir": src,
                    "rel_items": rel_items,
                }],
            )
            capsule_id = capsule["id"]
            profiles_io.remove_sensitive_data(src)
            moved = rel_items
            _record_lock_conflict(
                profile_id, Path(capsule["path"]), moved, restored_files=0
            )
        return {"archive": archive, "quarantine_id": capsule_id}


def quarantine_plain_sensitive(
    profile_id: str,
    vault_key: bytes | None = None,
    *,
    origin: str = "manual",
    ops_timeout: float | None = None,
) -> Path:
    """Move dados sensíveis planos para backup (pacote selado permanece)."""
    from pwm import external, profiles_io

    profile_id = safe_component(profile_id, field="profile id")
    if vault_key is not None:
        return quarantine_profile_sensitive(
            vault_key, profile_id, origin=origin, ops_timeout=ops_timeout
        )["archive"]
    external.assert_writable(profiles_io.REAL_PROFILES_DIR)
    with profile_ops(timeout=ops_timeout):
        if profiles_io.is_profile_in_use(profile_id):
            raise PermissionError(
                f"Profile {profile_id} in use: close the app before resolving"
            )
        src = profiles_io.profile_path(profile_id)
        if src.is_dir() and profiles_io.has_sensitive_data(src):
            backup, moved = _backup_sensitive_entries(src, profile_id)
            _record_lock_conflict(profile_id, backup, moved, restored_files=0)
        archive = profiles_io.archive_path(profile_id)
        if not archive.exists():
            raise FileNotFoundError(f"File {archive} not found")
        return archive


def lock_profile(
    profile_id: str,
    vault_key: bytes,
    force: bool = False,
    *,
    ops_timeout: float | None = None,
) -> ProfileActionResult:
    """Sela apenas os dados sensíveis do profile real (lock parcial).

    O diretório do profile permanece (prefs/user.js/histórico/caches); só
    cookies/logins/armazenamento web/extensões saem para o pacote
    `.lock.aes`. Se já existe pacote e há dados sensíveis planos ⇒ conflict
    (nunca sobrescreve nem faz merge). Journal cobre crash entre verificar o
    pacote e apagar os originais.
    """
    from pwm import external, profiles_io

    profile_id = safe_component(profile_id, field="profile id")
    external.assert_writable(profiles_io.REAL_PROFILES_DIR)  # ES-3
    with profile_ops(timeout=ops_timeout):
        _recover_lock_journal(profile_id)
        src = profiles_io.profile_path(profile_id)
        if not src.is_dir():
            return ProfileActionResult("noop", profile_id, "no directory")

        if not force and profiles_io.is_profile_in_use(profile_id):
            log.warning("Lock deferred (in use): %s", profile_id)
            return ProfileActionResult("pending", profile_id, "in_use")

        archive = profiles_io.archive_path(profile_id)
        if archive.exists():
            if profiles_io.has_sensitive_data(src):
                log.warning("Lock refused (sealed package + plaintext): %s", profile_id)
                return ProfileActionResult("conflict", profile_id, "archive_exists")
            return ProfileActionResult("noop", profile_id, "already sealed")

        archive.parent.mkdir(parents=True, exist_ok=True)
        tar_tmp = archive.parent / f".pack-{profile_id}.tar"
        started = time.monotonic()
        try:
            before = _sensitive_snapshot(src)
            _log_pack_start("Packing", profile_id, before[0])
            _pack_sensitive_to(src, tar_tmp)
            after = _sensitive_snapshot(src)
            if not force and before != after:
                raise ProfileIntegrityError(
                    f"Profile {profile_id} changed during pack (in use?)"
                )
            pack_manifest = _tar_manifest_from(tar_tmp)
            if not force and pack_manifest != before[0]:
                raise ProfileIntegrityError(
                    f"Pack for {profile_id} is incomplete or inconsistent: "
                    f"disk={before[0]} pack={pack_manifest}"
                )
            encrypt_profile_from_file(tar_tmp, vault_key, archive)
            if not force and _sensitive_snapshot(src) != before:
                archive.unlink(missing_ok=True)
                raise ProfileIntegrityError(
                    f"Profile {profile_id} changed after encryption; archive discarded"
                )
        finally:
            tar_tmp.unlink(missing_ok=True)

        _write_journal(profile_id)
        try:
            profiles_io.remove_sensitive_data(src)
        except OSError as e:
            log.error("Failed to remove sensitive plaintext of %s: %s", profile_id, e)
            return ProfileActionResult("conflict", profile_id, "cleanup_failed")
        _clear_journal(profile_id)
        log.info(
            "Sensitive data sealed: %s (%d file(s), %.1f KB, %.1fs)",
            profile_id,
            before[0][0],
            archive.stat().st_size / 1000,
            time.monotonic() - started,
        )
        return ProfileActionResult("locked", profile_id)


def unlock_profile(
    profile_id: str,
    vault_key: bytes,
    *,
    ops_timeout: float | None = None,
) -> ProfileActionResult:
    """Restaura os dados sensíveis do pacote `.lock.aes` no diretório.

    Se o Firefox recriou dados sensíveis enquanto o profile estava selado,
    eles vão para uma Cópia de Quarentena e o pacote selado vence; nunca
    há merge/remoção silenciosa. O pacote só é apagado após restauração
    conferida.
    """
    from pwm import external, profiles_io

    profile_id = safe_component(profile_id, field="profile id")
    external.assert_writable(profiles_io.REAL_PROFILES_DIR)  # ES-3
    with profile_ops(timeout=ops_timeout):
        _recover_lock_journal(profile_id)
        archive = profiles_io.archive_path(profile_id)
        if not archive.exists():
            return ProfileActionResult("noop", profile_id, "no .lock.aes file")
        if profiles_io.is_profile_in_use(profile_id):
            log.warning("Unlock deferred (in use): %s", profile_id)
            return ProfileActionResult("pending", profile_id, "in_use")

        dest = profiles_io.profile_path(profile_id)
        tmp = archive.parent / f".unlock-{profile_id}"
        plain_tar = archive.parent / f".unlock-{profile_id}.tar"
        if tmp.exists():
            shutil.rmtree(tmp)
        started = time.monotonic()
        log.info(
            "Opening sealed package %s (%.1f KB)...",
            profile_id, archive.stat().st_size / 1000,
        )
        try:
            decrypt_profile_to_file(archive, vault_key, plain_tar)
            _unpack_profile_from(plain_tar, tmp)
            expected = _tar_manifest_from(plain_tar)
            got = _dir_manifest(tmp)
            if got != expected:
                raise ProfileIntegrityError(
                    f"Restore for {profile_id} incomplete: archive={expected} disk={got}"
                )
            restored_files = expected[0]
            if dest.is_dir() and profiles_io.has_sensitive_data(dest):
                quarantine_profile_sensitive(
                    vault_key,
                    profile_id,
                    origin="unlock_conflict",
                )
            dest.mkdir(parents=True, exist_ok=True)
            for entry in sorted(tmp.iterdir()):
                target = dest / entry.name
                if target.exists():
                    raise ProfileIntegrityError(
                        f"Restore for {profile_id} collided with {entry.name}"
                    )
                shutil.move(str(entry), str(target))
        except Exception:
            if tmp.exists():
                shutil.rmtree(tmp)
            raise  # pacote permanece intacto: única cópia preservada
        finally:
            plain_tar.unlink(missing_ok=True)
            if tmp.exists():
                shutil.rmtree(tmp)
        archive.unlink()
        log.info(
            "Sensitive data restored: %s (%d file(s), %.1fs)",
            profile_id, restored_files, time.monotonic() - started,
        )
        return ProfileActionResult("unlocked", profile_id)
