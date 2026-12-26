"""Fase 11 (F11-D1..D3): consistência de cookies/logins no ciclo
desativar → criptografar → reativar.

Regressão direta do incidente de 2026-09-20: `apply_state`/`lock_all`
concorrentes empacotavam o mesmo profile ao mesmo tempo, o último `encrypt_profile`
sobrescrevia o `.aes` completo com um pacote parcial (feito durante o `rmtree`
do outro) e o unlock seguinte restaurava o perfil SEM `cookies.sqlite`.
"""
import tarfile
import threading
import time
from pathlib import Path

import pytest
from db_helpers import add_persona, add_site, assign, init_db
from session_helpers import tar_manifest

from pwm import profiles_io, session
from pwm.config import get_settings
from pwm.crypto import decrypt_profile
from pwm.db import get_connection
from pwm.effective import apply_state
from pwm.session import (
    ProfileIntegrityError,
    _dir_manifest,
    lock_profile,
    unlock_profile,
)
from pwm.vault import derive_vault_key

COOKIES = b"SQLite format 3\x00" + b"cookie-payload-" * 512
LOGINS = '{"logins":[{"hostname":"https://exemplo.com","encryptedPassword":"x"}]}'


@pytest.fixture
def fast_kdf(monkeypatch: pytest.MonkeyPatch):
    """PBKDF2 barato só nestes testes (round-trips são repetidos)."""
    monkeypatch.setenv("PBKDF2_ITERATIONS", "1000")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _make_profile(pid: str = "P1") -> Path:
    d = profiles_io.profile_path(pid)
    d.mkdir(parents=True, exist_ok=True)
    (d / "cookies.sqlite").write_bytes(COOKIES)
    (d / "logins.json").write_text(LOGINS)
    (d / "prefs.js").write_text('user_pref("a", 1);\n')
    (d / "sessionstore.jsonlz4").write_bytes(b"session" * 100)
    (d / "storage").mkdir()
    (d / "storage" / "default").mkdir()
    (d / "storage" / "default" / "https+++exemplo.com").mkdir(exist_ok=True)
    (d / "cache2").mkdir()
    (d / "cache2" / "entries").mkdir(exist_ok=True)
    # Resquícios reais do firefoxpwa: `.parentlock` (arquivo) + `link` quebrado
    (d / ".parentlock").write_bytes(b"")
    (d / "lock").symlink_to("127.0.0.1:+60000")
    return d


def _key() -> bytes:
    return derive_vault_key(b"pw")


# ------------------------------------------------------------------
# F11-D2: pack/restore verificados
# ------------------------------------------------------------------


def test_lock_unlock_roundtrip_preserves_cookies_and_logins(app_env, fast_kdf):
    key = _key()
    d = _make_profile()
    before = _dir_manifest(d)

    res = lock_profile("P1", key)
    assert res.status == "locked"
    # lock parcial: o diretório permanece; só os dados sensíveis saem
    assert d.is_dir()
    assert not (d / "cookies.sqlite").exists()
    assert not (d / "logins.json").exists()
    assert not (d / "storage").exists()
    assert (d / "prefs.js").exists()
    assert (d / "lock").is_symlink()

    aes = profiles_io.archive_path("P1")
    assert aes.exists()
    assert (aes.stat().st_mode & 0o777) == 0o600

    res = unlock_profile("P1", key)
    assert res.status == "unlocked"

    assert (d / "cookies.sqlite").read_bytes() == COOKIES
    assert (d / "logins.json").read_text() == LOGINS
    assert (d / "lock").is_symlink()
    assert _dir_manifest(d) == before


def test_lock_aborts_when_pack_drops_cookies(app_env, fast_kdf, monkeypatch):
    """Pack incompleto NUNCA destrói o plaintext (nem deixa `.aes` para trás)."""
    key = _key()
    d = _make_profile()

    def lossy_pack(profile_dir: Path, dest_tar: Path) -> None:
        with tarfile.open(dest_tar, mode="w", format=tarfile.PAX_FORMAT) as dst:
            for f in profiles_io.sensitive_file_paths(profile_dir):
                if f.name == "cookies.sqlite" and f.parent == profile_dir:
                    continue  # simula pack que perdeu o cookies.sqlite
                dst.add(f, arcname=str(f.relative_to(profile_dir)), recursive=False)

    monkeypatch.setattr(session, "_pack_sensitive_to", lossy_pack)

    with pytest.raises(ProfileIntegrityError):
        lock_profile("P1", key)

    assert d.is_dir()
    assert (d / "cookies.sqlite").read_bytes() == COOKIES
    assert not profiles_io.archive_path("P1").exists()


def test_lock_discards_archive_when_profile_changes_during_encrypt(
    app_env, fast_kdf, monkeypatch
):
    """Firefox abrindo o profile no meio da cifra -> archive descartado."""
    key = _key()
    d = _make_profile()
    real_encrypt = session.encrypt_profile_from_file

    def churning_encrypt(src: Path, password: bytes, dest: Path) -> None:
        # escrita concorrente em arquivo sensível durante a cifra
        (d / "cookies.sqlite").write_bytes(COOKIES + b"churn")
        real_encrypt(src, password, dest)

    monkeypatch.setattr(session, "encrypt_profile_from_file", churning_encrypt)

    with pytest.raises(ProfileIntegrityError):
        lock_profile("P1", key)

    assert d.is_dir()
    assert (d / "cookies.sqlite").exists()  # plaintext preservado como está
    assert not profiles_io.archive_path("P1").exists()


def test_unlock_keeps_archive_when_extraction_is_incomplete(
    app_env, fast_kdf, monkeypatch
):
    """Extração parcial: o `.aes` (única cópia) permanece intacto."""
    key = _key()
    _make_profile()
    assert lock_profile("P1", key).status == "locked"

    real_unpack = session._unpack_profile_from

    def partial_unpack(tar_path: Path, dest_dir: Path) -> None:
        real_unpack(tar_path, dest_dir)
        (dest_dir / "cookies.sqlite").unlink()

    monkeypatch.setattr(session, "_unpack_profile_from", partial_unpack)

    with pytest.raises(ProfileIntegrityError):
        unlock_profile("P1", key)

    aes = profiles_io.archive_path("P1")
    assert aes.exists()
    d = profiles_io.profile_path("P1")
    assert d.is_dir() and not (d / "cookies.sqlite").exists()
    decrypt_profile(aes, key)  # segue legível


def test_restored_files_keep_owner_access(app_env, fast_kdf):
    """Resposta ao chute do chmod: extração nunca tira acesso do dono."""
    key = _key()
    d = _make_profile()
    lock_profile("P1", key)
    unlock_profile("P1", key)

    for entry in d.rglob("*"):
        mode = entry.lstat().st_mode & 0o777
        if entry.is_symlink():
            continue
        if entry.is_dir():
            assert mode & 0o700 == 0o700, f"{entry}: dono sem rwx ({oct(mode)})"
        else:
            assert mode & 0o600 == 0o600, f"{entry}: dono sem rw ({oct(mode)})"


# ------------------------------------------------------------------
# F11-D1: serialização (a causa raiz do incidente)
# ------------------------------------------------------------------


def test_concurrent_lock_unlock_never_loses_files(app_env, fast_kdf, monkeypatch):
    key = _key()
    d = _make_profile()
    before = _dir_manifest(d)

    real_pack_to = session._pack_sensitive_to

    def slow_pack(profile_dir: Path, dest_tar: Path) -> None:
        # Amplia a janela de corrida do pack/remoção dos dados sensíveis.
        time.sleep(0.05)
        real_pack_to(profile_dir, dest_tar)

    monkeypatch.setattr(session, "_pack_sensitive_to", slow_pack)

    threads = 4
    barrier = threading.Barrier(threads)
    errors: list[Exception] = []

    def worker() -> None:
        try:
            barrier.wait(timeout=30)
            for _ in range(3):
                lock_profile("P1", key)    # pode dar noop: outro thread já lockou
                unlock_profile("P1", key)  # pode dar noop: outro já restaurou
        except Exception as e:  # noqa: BLE001 — coleta para o assert final
            errors.append(e)

    pool = [threading.Thread(target=worker) for _ in range(threads)]
    for t in pool:
        t.start()
    for t in pool:
        t.join(timeout=60)
    assert not any(t.is_alive() for t in pool), "deadlock em profile_ops()"
    assert errors == []

    if profiles_io.archive_path("P1").exists():
        unlock_profile("P1", key)

    d = profiles_io.profile_path("P1")
    assert d.is_dir(), "profile sumiu após o ciclo concorrente"
    assert _dir_manifest(d) == before
    assert (d / "cookies.sqlite").read_bytes() == COOKIES
    arch_dir = profiles_io.archive_path("P1").parent
    assert not list(profiles_io.REAL_PROFILES_DIR.glob(".restore-*"))
    assert not list(arch_dir.glob(".pack-*"))
    assert not list(arch_dir.glob(".unlock-*"))


def _setup_persona(app_env) -> Path:
    init_db()
    add_persona("freela", enabled=False)
    add_site("notion", name="Notion Atlassian")
    with get_connection() as conn:
        conn.execute(
            "UPDATE sites SET profile_id = 'P1' WHERE app_id = 'notion'"
        )
    assign("freela", "notion")
    return _make_profile("P1")


def test_disable_enable_persona_keeps_cookies(app_env, fast_kdf):
    """Cenário do usuário: desativar a persona e reativar mantém os logins."""
    key = _key()
    _setup_persona(app_env)

    report = apply_state(vault_key=key)
    assert "P1" in report.locked
    assert profiles_io.archive_path("P1").exists()
    d = profiles_io.profile_path("P1")
    assert d.is_dir()
    assert not (d / "cookies.sqlite").exists()
    assert not (d / "storage").exists()

    with get_connection() as conn:
        conn.execute("UPDATE personas SET enabled = 1 WHERE id = 'freela'")

    report = apply_state(vault_key=key)
    assert "P1" in report.unlocked

    d = profiles_io.profile_path("P1")
    assert (d / "cookies.sqlite").read_bytes() == COOKIES
    assert (d / "logins.json").read_text() == LOGINS


def test_concurrent_apply_state_keeps_archive_complete(app_env, fast_kdf, monkeypatch):
    """Toggle + SSE /actions/apply ao mesmo tempo (o gatilho do incidente)."""
    key = _key()
    _setup_persona(app_env)
    d = profiles_io.profile_path("P1")
    before = _dir_manifest(d)
    before_sensitive = session._sensitive_snapshot(d)[0]

    real_pack_to = session._pack_sensitive_to

    def slow_pack(profile_dir: Path, dest_tar: Path) -> None:
        time.sleep(0.05)
        real_pack_to(profile_dir, dest_tar)

    monkeypatch.setattr(session, "_pack_sensitive_to", slow_pack)

    barrier = threading.Barrier(3)
    errors: list[Exception] = []

    def worker() -> None:
        try:
            barrier.wait(timeout=30)
            apply_state(vault_key=key)
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    pool = [threading.Thread(target=worker) for _ in range(3)]
    for t in pool:
        t.start()
    for t in pool:
        t.join(timeout=60)
    assert not any(t.is_alive() for t in pool), "deadlock em profile_ops()"
    assert errors == []

    aes = profiles_io.archive_path("P1")
    assert aes.exists()
    # o pacote tem que bater com o manifesto dos dados sensíveis originais
    assert tar_manifest(decrypt_profile(aes, key)) == before_sensitive

    assert unlock_profile("P1", key).status == "unlocked"
    d = profiles_io.profile_path("P1")
    assert _dir_manifest(d) == before
    assert (d / "cookies.sqlite").read_bytes() == COOKIES


def test_unlock_conflict_backups_regenerated_and_restores_sealed(app_env, fast_kdf):
    """Dados sensíveis recriados enquanto selado vão p/ backup; selado vence."""
    from pwm import config
    from pwm.db import get_runtime_state

    init_db()
    key = _key()
    d = _make_profile()
    assert lock_profile("P1", key).status == "locked"

    # Firefox abriu o perfil enquanto selado e recriou arquivos vazios/novos
    (d / "cookies.sqlite").write_bytes(b"REALMENTE-NOVO")
    (d / "storage" / "default").mkdir(parents=True)

    res = unlock_profile("P1", key)
    assert res.status == "unlocked"
    assert (d / "cookies.sqlite").read_bytes() == COOKIES  # selado venceu
    assert not (d / "storage" / "default").exists()  # regenerado foi p/ backup
    from pathlib import Path

    from pwm import quarantine

    assert not (config.BACKUP_DIR / "lock-conflicts").exists()
    caps = quarantine.list_capsules()["items"]
    assert caps and caps[-1]["origin"] == "unlock_conflict"
    assert caps[-1]["status"] == "available"
    items = (get_runtime_state("lock_conflicts") or {}).get("items", [])
    assert items and items[-1]["profile_id"] == "P1"
    assert items[-1]["moved_files"] >= 1
    assert Path(items[-1]["backup"]).exists()


def test_unlock_deferred_when_profile_in_use(app_env, fast_kdf):
    from db_helpers import InUse

    key = _key()
    d = _make_profile()
    lock_profile("P1", key)
    with InUse(d):
        res = unlock_profile("P1", key)
        assert res.status == "pending" and res.reason == "in_use"
        assert profiles_io.archive_path("P1").exists()
    assert unlock_profile("P1", key).status == "unlocked"
    assert (d / "cookies.sqlite").read_bytes() == COOKIES


def test_lock_journal_recovery_completes_cleanup(app_env, fast_kdf, monkeypatch):
    key = _key()
    d = _make_profile()
    real_remove = profiles_io.remove_sensitive_data

    def boom(profile_dir: Path) -> int:
        raise OSError("disk cheio")

    monkeypatch.setattr(profiles_io, "remove_sensitive_data", boom)
    res = lock_profile("P1", key)
    assert res.status == "conflict" and res.reason == "cleanup_failed"
    assert profiles_io.archive_path("P1").exists()
    assert (d / "cookies.sqlite").exists()
    assert session._journal_path("P1").exists()

    monkeypatch.setattr(profiles_io, "remove_sensitive_data", real_remove)
    res = lock_profile("P1", key)
    assert res.status == "noop" and res.reason == "already sealed"
    assert not (d / "cookies.sqlite").exists()
    assert not session._journal_path("P1").exists()
