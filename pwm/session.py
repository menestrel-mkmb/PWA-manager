import io
import shutil
import tarfile
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from pwm import vault
from pwm.config import PROFILES_DIR
from pwm.crypto import (
    decrypt_profile_to_file,
    encrypt_profile_from_file,
)
from pwm.db import set_runtime_state
from pwm.logging_config import get_logger
from pwm.oplock import OpLockTimeout, profile_ops
from pwm.profiles import CACHE_DIRS, clean_cache
from pwm.progress import Progress

log = get_logger("session")

ProgressCallback = Callable[[int, int, Progress], None]  # current, total, event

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


def _pack_profile(profile_dir: Path) -> bytes:
    """Empacota o perfil em TAR determinístico (formato parseável), em RAM.

    API `bytes` — payloads pequenos e testes. Caminhos de produção usam
    `_pack_profile_to` (TAR em disco, memória constante). Substitui o formato
    legado `path\\x00content`, ambíguo com NUL (caches/SQLite do Firefox).
    """
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.PAX_FORMAT) as tar:
        _pack_into(tar, profile_dir)
    return buffer.getvalue()


def _pack_profile_to(profile_dir: Path, dest_tar: Path) -> None:
    """Empacota o perfil em TAR **gravado em disco** (arquivo→arquivo).

    Pico de RAM ≈ 1 MB em vez de ~3× o perfil (fix do OOM de 2026-10-01).
    Mesmas exclusões de `_pack_profile`; o tar temporário fica fora do dir
    de origem e o chamador o remove em `finally`.
    """
    with tarfile.open(dest_tar, mode="w", format=tarfile.PAX_FORMAT) as tar:
        _pack_into(tar, profile_dir)


def _unpack_profile(blob: bytes, dest_dir: Path) -> None:
    """Extrai um blob de _pack_profile. TAR (novo) ou legado best-effort."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    with io.BytesIO(blob) as buffer:
        if tarfile.is_tarfile(buffer):
            buffer.seek(0)
            with tarfile.open(fileobj=buffer, mode="r") as tar:
                vault.safe_extractall(tar, dest_dir)
            return
    _unpack_profile_legacy()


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


def _tar_manifest(blob: bytes) -> tuple[int, int]:
    """Mesmo par `(entradas, bytes)` lido a partir do blob TAR."""
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r") as tar:
        members = tar.getmembers()
    return len(members), sum(m.size for m in members if m.isreg())


def _tar_manifest_from(tar_path: Path) -> tuple[int, int]:
    """Mesmo par lido de um TAR em disco (índice de headers, sem o payload)."""
    with tarfile.open(tar_path, mode="r") as tar:
        members = tar.getmembers()
    return len(members), sum(m.size for m in members if m.isreg())


def _verify_pack(blob: bytes, expected: tuple[int, int], profile_id: str) -> None:
    got = _tar_manifest(blob)
    if got != expected:
        raise ProfileIntegrityError(
            f"Pack for {profile_id} is incomplete or inconsistent: "
            f"disk={expected} pack={got}"
        )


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



def restore_profiles(
    profile_ids: Iterable[str],
    vault_key: bytes,
    *,
    ops_timeout: float | None = None,
) -> dict:
    """Restaura vários perfis; uma falha não aborta os demais.

    `OpLockTimeout` PROPAGA (não vira item de `failed`): é falha global de
    contenda do lock, não falha do perfil — a rota interativa devolve 409 e
    o usuário tenta de novo (Fase 3 do plano fix-abba).
    """
    results: dict[str, list] = {"restored": [], "failed": []}
    for pid in profile_ids:
        try:
            restore_profile(pid, vault_key, ops_timeout=ops_timeout)
            results["restored"].append(pid)
        except OpLockTimeout:
            raise
        except Exception as e:  # noqa: BLE001 — batch: reporta por perfil
            results["failed"].append({"id": pid, "error": str(e)})
    return results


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

    real_ids: list[str] = []
    if config.REAL_ARCHIVE_DIR.exists():
        real_ids = sorted(p.stem for p in config.REAL_ARCHIVE_DIR.glob("*.aes"))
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


def lock_profile(
    profile_id: str,
    vault_key: bytes,
    force: bool = False,
    *,
    ops_timeout: float | None = None,
) -> ProfileActionResult:
    """Criptografa o profile real e remove o diretório.

    Se o profile estiver em uso e `force=False`, NÃO criptografa: retorna
    status `pending` para entrar na lista de retry (decisão D4).

    Fase 10 (F10-D1): se já existir `.aes` (dir + `.aes` = `real_pending_decrypt`),
    NÃO sobrescreve — retorna `conflict` para resolução explícita. Sem isso, uma
    pasta-fantasma do fallback podia apagar o archive real (perda de dados).

    Fase 11 (F11-D1/D2): toda a operação roda sob `profile_ops()` (nada mais
    mexe no mesmo profile) e o plaintext só é apagado DEPOIS de o `.aes` ter
    sido escrito e conferido contra o manifesto do disco. `force=True` pula a
    conferência (profile vivo muda durante o pack) e é explicitamente best-effort.

    `ops_timeout`: watchdog das rotas interativas (Fase 3 do plano fix-abba).
    """
    from pwm import external, profiles_io

    external.assert_writable(profiles_io.REAL_PROFILES_DIR)  # ES-3
    with profile_ops(timeout=ops_timeout):
        src = profiles_io.profile_path(profile_id)
        if not src.is_dir():
            return ProfileActionResult("noop", profile_id, "no directory")

        if not force and profiles_io.is_profile_in_use(profile_id):
            log.warning("Lock deferred (in use): %s", profile_id)
            return ProfileActionResult("pending", profile_id, "in_use")

        aes_path = profiles_io.archive_path(profile_id)
        if aes_path.exists() and not force:
            log.warning("Lock refused (archive exists): %s", profile_id)
            return ProfileActionResult("conflict", profile_id, "archive_exists")

        aes_path.parent.mkdir(parents=True, exist_ok=True)
        tar_tmp = aes_path.parent / f".pack-{profile_id}.tar"

        started = time.monotonic()
        try:
            before = _snapshot_dir(src)
            before_pack = _pack_manifest(src) if not force else (0, 0)
            _log_pack_start("Packing", profile_id, before[0])
            _pack_profile_to(src, tar_tmp)
            after = _snapshot_dir(src)
            if not force:
                if before != after:
                    raise ProfileIntegrityError(
                        f"Profile {profile_id} changed during pack (in use?)"
                    )
                _verify_pack_file(tar_tmp, before_pack, profile_id)

            encrypt_profile_from_file(tar_tmp, vault_key, aes_path)

            # Última chance: se o Firefox abriu o perfil no meio da criptografia,
            # o archive está defasado — descarta-o e preserva o plaintext.
            if not force and _snapshot_dir(src) != before:
                aes_path.unlink(missing_ok=True)
                raise ProfileIntegrityError(
                    f"Profile {profile_id} changed after encryption; archive discarded"
                )
        finally:
            tar_tmp.unlink(missing_ok=True)

        try:
            shutil.rmtree(src)
        except OSError as e:
            # Archive completo e conferido existe; sobra só a limpeza.
            # Vira `conflict` para resolução explícita (F10-D1).
            log.error("Failed to remove plaintext of %s: %s", profile_id, e)
            return ProfileActionResult("conflict", profile_id, "cleanup_failed")

        log.info(
            "Real profile encrypted: %s (%.1f MB, %.1fs)",
            profile_id, aes_path.stat().st_size / 1_000_000,
            time.monotonic() - started,
        )
        return ProfileActionResult("locked", profile_id)


def unlock_profile(
    profile_id: str,
    vault_key: bytes,
    *,
    ops_timeout: float | None = None,
) -> ProfileActionResult:
    """Descriptografa o profile real de volta ao diretório.

    Fase 11 (F11-D3): a extração acontece num diretório temporário e só é
    promovida a diretório final se o conteúdo extraído bater com o manifesto do
    blob; o `.aes` só é apagado depois disso. Extração incompleta nunca custa o
    único archive.

    `ops_timeout`: watchdog das rotas interativas (Fase 3 do plano fix-abba).
    """
    from pwm import external, profiles_io

    external.assert_writable(profiles_io.REAL_PROFILES_DIR)  # ES-3
    with profile_ops(timeout=ops_timeout):
        aes_path = profiles_io.archive_path(profile_id)
        if not aes_path.exists():
            return ProfileActionResult("noop", profile_id, "no .aes file")

        dest = profiles_io.profile_path(profile_id)
        if dest.exists():
            return ProfileActionResult("noop", profile_id, "destination already exists")

        tmp = profiles_io.REAL_PROFILES_DIR / f".restore-{profile_id}"
        plain_tar = profiles_io.REAL_PROFILES_DIR / f".unpack-{profile_id}.tar"
        if tmp.exists():
            shutil.rmtree(tmp)
        started = time.monotonic()
        log.info(
            "Extracting profile %s (%.1f MB)...",
            profile_id, aes_path.stat().st_size / 1_000_000,
        )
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
            tmp.replace(dest)
        except Exception:
            if tmp.exists():
                shutil.rmtree(tmp)
            raise  # .aes permanece intacto: única cópia preservada
        finally:
            plain_tar.unlink(missing_ok=True)
        aes_path.unlink()
        log.info(
            "Real profile decrypted: %s (%d files extracted, %.1fs)",
            profile_id, files, time.monotonic() - started,
        )
        return ProfileActionResult("unlocked", profile_id)



def secure_lock(
    master_password: bytes,
    progress_cb: ProgressCallback | None = None,
    force: bool = False,
    deadline_seconds: float | None = None,
) -> dict:
    """Criptografa todos os perfis descriptografados e limpa estado.

    master_password aqui é na prática a CHAVE AES da sessão (bytes) —
    nunca é logada ou impressa. deadline_seconds: limite global de
    wall-clock; perfis não iniciados viram skipped ("deadline").
    """
    start = time.monotonic()
    results: dict[str, list] = {"encrypted": [], "failed": [], "skipped": []}

    # Lista perfis descriptografados
    decrypted_dirs = []
    if PROFILES_DIR.exists():
        decrypted_dirs = [
            d for d in PROFILES_DIR.iterdir()
            if d.is_dir() and not d.name.startswith('.')
        ]

    # Guarda de chave (docs/fix-vault-key-mismatch.md §3.2): só pergunta se
    # há algo a cifrar; falhou => nada é cifrado e a razão vai em `failed`.
    if decrypted_dirs:
        from pwm.vault import VaultKeyMismatch, assert_key_matches_archives

        try:
            assert_key_matches_archives(master_password)
        except VaultKeyMismatch as e:
            log.warning("Secure lock aborted (key mismatch): %s", e)
            results["failed"].append({"id": "vault_key", "error": str(e)})
            return results

    total = len(decrypted_dirs)
    log.info("Secure lock started: %d profiles to encrypt", total)
    with profile_ops():
        for i, profile_dir in enumerate(decrypted_dirs):
            profile_id = profile_dir.name

            if deadline_seconds is not None and time.monotonic() - start > deadline_seconds:
                if progress_cb:
                    progress_cb(
                        i, total,
                        Progress("progress.deadline_skipped", {"label": profile_id}),
                    )
                results["skipped"].append({
                    "id": profile_id,
                    "reason": "deadline",
                })
                continue

            event = Progress("progress.encrypting", {"label": profile_id})
            if progress_cb:
                progress_cb(i, total, event)

            try:
                # Verifica se perfil está em uso (parentlock/lock reais do Firefox)
                if not force and _has_lock_marker(profile_dir):
                    results["skipped"].append({
                        "id": profile_id,
                        "reason": "profile in use (lock present)",
                    })
                    continue

                # Fase 11 (F11-D2): pack conferido contra o disco antes de cifrar
                aes_path = PROFILES_DIR / f"{profile_id}.aes"
                tar_tmp = PROFILES_DIR / f".pack-{profile_id}.tar"
                try:
                    before = _snapshot_dir(profile_dir)
                    before_pack = _pack_manifest(profile_dir) if not force else (0, 0)
                    _pack_profile_to(profile_dir, tar_tmp)
                    if not force:
                        if before != _snapshot_dir(profile_dir):
                            raise ProfileIntegrityError(
                                f"Profile {profile_id} changed during pack (in use?)"
                            )
                        _verify_pack_file(tar_tmp, before_pack, profile_id)

                    # Criptografa atomicamente (garantia da Fase 1)
                    encrypt_profile_from_file(tar_tmp, master_password, aes_path)

                    if not force and _snapshot_dir(profile_dir) != before:
                        aes_path.unlink(missing_ok=True)
                        raise ProfileIntegrityError(
                            f"Profile {profile_id} changed after encryption; "
                            "archive discarded"
                        )
                finally:
                    tar_tmp.unlink(missing_ok=True)

                # Limpa cache e remove dir descriptografado
                clean_cache(profile_id)
                shutil.rmtree(profile_dir)

                log.info("Locked %s (%d/%d)", profile_id, i + 1, total)
                results["encrypted"].append(profile_id)

            except Exception as e:  # noqa: BLE001 — batch: um perfil falho não derruba os demais
                results["failed"].append({"id": profile_id, "error": str(e)})


    # Runtime state honesto: só locked se nada falhou E nada ficou pendente
    log.info(
        "Secure lock: %d ok, %d failed, %d skipped (deadline=%s)",
        len(results["encrypted"]), len(results["failed"]),
        len(results["skipped"]), deadline_seconds,
    )
    locked = not results["failed"] and not results["skipped"]
    set_runtime_state("session_status", {
        "locked": locked,
        "encrypted_count": len(results["encrypted"]),
        "failed_count": len(results["failed"]),
        "skipped_count": len(results["skipped"]),
    })

    return results
