import io
import shutil
import tarfile
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from pwm import vault
from pwm.config import PROFILES_DIR
from pwm.crypto import decrypt_profile, encrypt_profile
from pwm.db import set_runtime_state
from pwm.logging_config import get_logger
from pwm.oplock import profile_ops
from pwm.profiles import clean_cache

log = get_logger("session")

ProgressCallback = Callable[[int, int, str], None]  # current, total, message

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


def _pack_profile(profile_dir: Path) -> bytes:
    """Empacota o perfil em TAR determinístico (formato parseável).

    Substitui o formato legado `path\\x00content`, que era ambíguo quando o
    conteúdo continha bytes NUL (caches/SQLite do Firefox) e impedia restore.
    """
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for f in sorted(profile_dir.rglob("*")):
            if f.is_file() or f.is_symlink():
                tar.add(f, arcname=str(f.relative_to(profile_dir)), recursive=False)
    return buffer.getvalue()


def _unpack_profile(blob: bytes, dest_dir: Path) -> None:
    """Extrai um blob de _pack_profile. TAR (novo) ou legado best-effort."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    with io.BytesIO(blob) as buffer:
        if tarfile.is_tarfile(buffer):
            buffer.seek(0)
            with tarfile.open(fileobj=buffer, mode="r") as tar:
                vault.safe_extractall(tar, dest_dir)
            return
    _unpack_profile_legacy(blob, dest_dir)


def _unpack_profile_legacy(blob: bytes, dest_dir: Path) -> None:
    """Formato antigo `path\\x00content`: NÃO é reconstruível com segurança.

    O formato não delimita fim de conteúdo, então falha de forma explícita
    em vez de corromper dados silenciosamente. Novos locks usam TAR.
    """
    raise ValueError(
        "Formato .aes legado (pré-Fase 6) não é reconstruível com segurança. "
        "Re-encripte o perfil com a versão atual."
    )


# ------------------------------------------------------------------
# Fase 11 (F11-D2): verificação de integridade pack/manifesto
# ------------------------------------------------------------------


def _dir_manifest(profile_dir: Path) -> tuple[int, int]:
    """`(nº de entradas empacotáveis, bytes de arquivos regulares)` no disco.

    Espelha exatamente o critério de `_pack_profile` (arquivos + symlinks;
    symlinks contam como 1 entrada e 0 bytes, como no TAR).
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


def _tar_manifest(blob: bytes) -> tuple[int, int]:
    """Mesmo par `(entradas, bytes)` lido a partir do blob TAR."""
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r") as tar:
        members = tar.getmembers()
    return len(members), sum(m.size for m in members if m.isreg())


def _verify_pack(blob: bytes, expected: tuple[int, int], profile_id: str) -> None:
    got = _tar_manifest(blob)
    if got != expected:
        raise ProfileIntegrityError(
            f"Pack de {profile_id} incompleto ou inconsistente: "
            f"disco={expected} pack={got}"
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



def restore_profile(profile_id: str, vault_key: bytes) -> Path:
    """Descriptografa `<id>.aes` e reconstrói o diretório do perfil.

    Fase 11 (F11-D3): extração conferida contra o manifesto do blob antes de
    promover o diretório temporário; o archive só é lido, nunca apagado aqui.
    """
    aes_path = PROFILES_DIR / f"{profile_id}.aes"
    if not aes_path.exists():
        raise FileNotFoundError(f"Arquivo {aes_path} não encontrado")
    dest = PROFILES_DIR / profile_id
    if dest.exists():
        raise FileExistsError(f"Destino {dest} já existe")

    with profile_ops():
        blob = decrypt_profile(aes_path, vault_key)
        tmp = PROFILES_DIR / f".restore-{profile_id}"
        if tmp.exists():
            shutil.rmtree(tmp)
        try:
            _unpack_profile(blob, tmp)
            expected = _tar_manifest(blob)
            got = _dir_manifest(tmp)
            if got != expected:
                raise ProfileIntegrityError(
                    f"Restore de {profile_id} incompleto: archive={expected} disco={got}"
                )
            tmp.replace(dest)  # rename atômico de diretório inteiro
        except Exception:
            if tmp.exists():
                shutil.rmtree(tmp)
            raise
    log.info("Perfil restaurado: %s", dest)
    return dest



def restore_profiles(profile_ids: Iterable[str], vault_key: bytes) -> dict:
    """Restaura vários perfis; uma falha não aborta os demais."""
    results: dict[str, list] = {"restored": [], "failed": []}
    for pid in profile_ids:
        try:
            restore_profile(pid, vault_key)
            results["restored"].append(pid)
        except Exception as e:  # noqa: BLE001 — batch: reporta por perfil
            results["failed"].append({"id": pid, "error": str(e)})
    return results


def restore_one(profile_id: str, vault_key: bytes) -> str:
    """Restaura um profile: real (Fase 7) com prioridade, senão cópia do manager.

    Retorna "real" ou "manager" para o chamador reportar a origem.
    """
    from pwm import profiles_io

    if profiles_io.archive_path(profile_id).exists():
        res = unlock_profile(profile_id, vault_key)
        if res.status == "unlocked":
            return "real"
        return "real"  # já restaurado/existente

    restore_profile(profile_id, vault_key)
    return "manager"


def restore_all(vault_key: bytes) -> dict:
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
            unlock_profile(pid, vault_key)
            results["restored"].append(pid)
        except Exception as e:  # noqa: BLE001
            results["failed"].append({"id": pid, "error": str(e)})

    manager_ids: list[str] = []
    if PROFILES_DIR.exists():
        manager_ids = sorted(p.stem for p in PROFILES_DIR.glob("*.aes"))
    for pid in manager_ids:
        try:
            restore_profile(pid, vault_key)
            results["restored"].append(pid)
        except Exception as e:  # noqa: BLE001
            results["failed"].append({"id": pid, "error": str(e)})

    return results


def restore_many(profile_ids: Iterable[str], vault_key: bytes) -> dict:
    """Restaura uma lista, resolvendo cada id no namespace correto."""
    results: dict[str, list] = {"restored": [], "failed": []}
    for pid in profile_ids:
        try:
            restore_one(pid, vault_key)
            results["restored"].append(pid)
        except Exception as e:  # noqa: BLE001
            results["failed"].append({"id": pid, "error": str(e)})
    return results


def archive_profile(profile_id: str, master_password: bytes) -> Path | None:
    """Criptografa UM perfil descriptografado específico e remove o dir.

    Usado pela resolução de anomalias 'unmanaged_decrypted -> archive'.
    Retorna o caminho do .aes gerado, ou None se o perfil não existe.
    """
    profile_dir = PROFILES_DIR / profile_id
    if not profile_dir.is_dir():
        return None

    aes_path = PROFILES_DIR / f"{profile_id}.aes"
    with profile_ops():
        before = _snapshot_dir(profile_dir)
        data = _pack_profile(profile_dir)
        if before != _snapshot_dir(profile_dir):
            raise ProfileIntegrityError(
                f"Profile {profile_id} mudou durante o pack (em uso?)"
            )
        _verify_pack(data, before[0], profile_id)
        encrypt_profile(data, master_password, aes_path)
        if _snapshot_dir(profile_dir) != before:
            aes_path.unlink(missing_ok=True)
            raise ProfileIntegrityError(
                f"Profile {profile_id} mudou após a criptografia; archive descartado"
            )
        shutil.rmtree(profile_dir)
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


def lock_profile(profile_id: str, vault_key: bytes, force: bool = False) -> ProfileActionResult:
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
    """
    from pwm import external, profiles_io

    external.assert_writable(profiles_io.REAL_PROFILES_DIR)  # ES-3
    with profile_ops():
        src = profiles_io.profile_path(profile_id)
        if not src.is_dir():
            return ProfileActionResult("noop", profile_id, "sem diretório")

        if not force and profiles_io.is_profile_in_use(profile_id):
            log.warning("Lock adiado (em uso): %s", profile_id)
            return ProfileActionResult("pending", profile_id, "in_use")

        aes_path = profiles_io.archive_path(profile_id)
        if aes_path.exists() and not force:
            log.warning("Lock recusado (archive existente): %s", profile_id)
            return ProfileActionResult("conflict", profile_id, "archive_exists")

        aes_path.parent.mkdir(parents=True, exist_ok=True)

        before = _snapshot_dir(src)
        data = _pack_profile(src)
        after = _snapshot_dir(src)
        if not force:
            if before != after:
                raise ProfileIntegrityError(
                    f"Profile {profile_id} mudou durante o pack (em uso?)"
                )
            _verify_pack(data, before[0], profile_id)

        encrypt_profile(data, vault_key, aes_path)

        # Última chance: se o Firefox abriu o perfil no meio da criptografia,
        # o archive está defasado — descarta-o e preserva o plaintext.
        if not force and _snapshot_dir(src) != before:
            aes_path.unlink(missing_ok=True)
            raise ProfileIntegrityError(
                f"Profile {profile_id} mudou após a criptografia; archive descartado"
            )

        try:
            shutil.rmtree(src)
        except OSError as e:
            # Archive completo e conferido existe; sobra só a limpeza.
            # Vira `conflict` para resolução explícita (F10-D1).
            log.error("Falha ao remover plaintext de %s: %s", profile_id, e)
            return ProfileActionResult("conflict", profile_id, "cleanup_failed")

        log.info("Profile real criptografado: %s", profile_id)
        return ProfileActionResult("locked", profile_id)


def unlock_profile(profile_id: str, vault_key: bytes) -> ProfileActionResult:
    """Descriptografa o profile real de volta ao diretório.

    Fase 11 (F11-D3): a extração acontece num diretório temporário e só é
    promovida a diretório final se o conteúdo extraído bater com o manifesto do
    blob; o `.aes` só é apagado depois disso. Extração incompleta nunca custa o
    único archive.
    """
    from pwm import external, profiles_io

    external.assert_writable(profiles_io.REAL_PROFILES_DIR)  # ES-3
    with profile_ops():
        aes_path = profiles_io.archive_path(profile_id)
        if not aes_path.exists():
            return ProfileActionResult("noop", profile_id, "sem arquivo .aes")

        dest = profiles_io.profile_path(profile_id)
        if dest.exists():
            return ProfileActionResult("noop", profile_id, "destino já existe")

        blob = decrypt_profile(aes_path, vault_key)
        tmp = profiles_io.REAL_PROFILES_DIR / f".restore-{profile_id}"
        if tmp.exists():
            shutil.rmtree(tmp)
        try:
            _unpack_profile(blob, tmp)
            expected = _tar_manifest(blob)
            got = _dir_manifest(tmp)
            if got != expected:
                raise ProfileIntegrityError(
                    f"Restore de {profile_id} incompleto: archive={expected} disco={got}"
                )
            tmp.replace(dest)
        except Exception:
            if tmp.exists():
                shutil.rmtree(tmp)
            raise  # .aes permanece intacto: única cópia preservada
        aes_path.unlink()
        log.info("Profile real descriptografado: %s", profile_id)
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

    total = len(decrypted_dirs)
    log.info("Secure lock iniciado: %d perfis a criptografar", total)
    with profile_ops():
        for i, profile_dir in enumerate(decrypted_dirs):
            profile_id = profile_dir.name

            if deadline_seconds is not None and time.monotonic() - start > deadline_seconds:
                if progress_cb:
                    progress_cb(i, total, f"Deadline atingido — pulando {profile_id}")
                results["skipped"].append({
                    "id": profile_id,
                    "reason": "deadline",
                })
                continue

            msg = f"Criptografando {profile_id}..."
            if progress_cb:
                progress_cb(i, total, msg)

            try:
                # Verifica se perfil está em uso (parentlock/lock reais do Firefox)
                if not force and _has_lock_marker(profile_dir):
                    results["skipped"].append({
                        "id": profile_id,
                        "reason": "Perfil em uso (lock presente)",
                    })
                    continue

                # Fase 11 (F11-D2): pack conferido contra o disco antes de cifrar
                before = _snapshot_dir(profile_dir)
                profile_data = _pack_profile(profile_dir)
                if not force:
                    if before != _snapshot_dir(profile_dir):
                        raise ProfileIntegrityError(
                            f"Profile {profile_id} mudou durante o pack (em uso?)"
                        )
                    _verify_pack(profile_data, before[0], profile_id)

                # Criptografa atomicamente (garantia da Fase 1)
                aes_path = PROFILES_DIR / f"{profile_id}.aes"
                encrypt_profile(profile_data, master_password, aes_path)

                if not force and _snapshot_dir(profile_dir) != before:
                    aes_path.unlink(missing_ok=True)
                    raise ProfileIntegrityError(
                        f"Profile {profile_id} mudou após a criptografia; "
                        "archive descartado"
                    )

                # Limpa cache e remove dir descriptografado
                clean_cache(profile_id)
                shutil.rmtree(profile_dir)

                log.debug("Locked %s (%d/%d)", profile_id, i + 1, total)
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
