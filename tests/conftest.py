"""Isolamento hermético: nenhum teste toca data/, .env ou /tmp reais."""

import atexit
from pathlib import Path

import bcrypt
import pytest

from pwm import cli, config, db, desktop, profiles, profiles_io, recovery, session, sync
from pwm.config import get_settings


@pytest.fixture(autouse=True)
def cli_language_pt_br(monkeypatch: pytest.MonkeyPatch):
    """Fixa o CLI em pt-BR; testes de en-US usam --lang ou subprocess."""
    monkeypatch.setenv("PWM_LANG", "pt-BR")
    monkeypatch.setenv("LANG", "C.UTF-8")
    from pwm.cli_i18n import set_cli_lang

    set_cli_lang("pt-BR")
    cli._localize_helps(cli.app)


@pytest.fixture(autouse=True)
def reset_gate_seal_state():
    """v3/D10: estado do gate de selo é global de módulo — zera entre testes
    (a chave retida + o conjunto deselado não podem vazar para o próximo) e
    desregistra o atexit de re-selo (CliRunner não sai do processo)."""
    atexit.unregister(cli._gate_seal_exit)
    cli._gate_vault_key = None
    cli._gate_unsealed = set()
    yield
    atexit.unregister(cli._gate_seal_exit)
    cli._gate_vault_key = None
    cli._gate_unsealed = set()


@pytest.fixture
def app_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Redireciona todos os caminhos do app para um sandbox temporário."""
    data_dir = tmp_path / "data"
    profiles_dir = data_dir / "profiles"
    profiles_dir.mkdir(parents=True)
    (data_dir / "backups").mkdir()

    # Raiz única dos 4 stores de host (ES-D1): com ela declarada a guarda
    # (ES-D4) libera escrita em qualquer caminho do sandbox — os 332 atuais
    # continuam verdes SEM depender de PWM_HOST_STORES (T6).
    monkeypatch.setenv("PWM_EXTERNAL_HOME", str(tmp_path))
    monkeypatch.delenv("PWM_HOST_STORES", raising=False)

    fake_env = tmp_path / ".env"
    fake_db = data_dir / "persona_manager.db"
    fake_live_cfg = tmp_path / "live-config.json"
    fake_apps_dir = tmp_path / "applications"
    fake_apps_dir.mkdir()
    # Diretório de aplicações "do sistema" isolado: `desktop doctor` e
    # `fix-kde` não podem escanear /usr/share real nos testes.
    fake_system_share = tmp_path / "system-share"
    (fake_system_share / "applications").mkdir(parents=True)
    monkeypatch.setenv("XDG_DATA_DIRS", str(fake_system_share))

    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "PROFILES_DIR", profiles_dir)
    monkeypatch.setattr(config, "BACKUP_DIR", data_dir / "backups")
    monkeypatch.setattr(config, "DB_PATH", fake_db)
    monkeypatch.setattr(config, "ENV_FILE", fake_env)
    monkeypatch.setattr(config, "LIVE_CONFIG_PATH", fake_live_cfg)
    monkeypatch.setattr(config, "VAULT_PATH", data_dir / "vault.json")
    monkeypatch.setattr(config, "SENTINEL_PATH", data_dir / "key-sentinel.aes")
    monkeypatch.setattr(config, "REAL_ARCHIVE_DIR", data_dir / "real-profiles")

    # Módulos que vincularam constantes no próprio namespace no import
    monkeypatch.setattr(db, "DB_PATH", fake_db)
    # Fase 2: chave de páginas do DB é estado de PROCESSO — sem limpeza entre
    # testes, a chave do teste anterior vaza e cifra o DB do próximo.
    db.clear_database_key()
    from adapter.routes.auth import _reset_login_throttle

    _reset_login_throttle()
    monkeypatch.setattr(recovery, "DB_PATH", fake_db)
    monkeypatch.setattr(recovery, "PROFILES_DIR", profiles_dir)
    monkeypatch.setattr(recovery, "MANIFEST_PATH", tmp_path / "manifest.json")
    monkeypatch.setattr(recovery, "LIVE_CONFIG_PATH", tmp_path / "live-config.json")
    monkeypatch.setattr(cli, "ENV_FILE", fake_env)
    monkeypatch.setattr(profiles, "PROFILES_DIR", profiles_dir)
    monkeypatch.setattr(session, "PROFILES_DIR", profiles_dir)
    monkeypatch.setattr(sync, "PROFILES_DIR", profiles_dir)
    monkeypatch.setattr(sync, "LIVE_CONFIG_PATH", fake_live_cfg)
    monkeypatch.setattr(sync, "BACKUP_DIR", data_dir / "backups")
    monkeypatch.setattr(desktop, "APPS_DIR", fake_apps_dir)

    # Profiles reais do firefoxpwa em sandbox (Fase 6)
    real_profiles = tmp_path / "firefoxpwa-profiles"
    real_profiles.mkdir()
    monkeypatch.setattr(profiles_io, "REAL_PROFILES_DIR", real_profiles)

    # Catálogo do firefoxpwa em sandbox (Fase 9): sem o arquivo, catalog no-op.
    # Evita que apply_state/lock_all escrevam no config.json real do HOME.
    monkeypatch.setenv("PWM_FIREFOX_CONFIG", str(tmp_path / "firefoxpwa-config.json"))

    # Ambiente sem segredo pré-existente (o .env real já foi carregado no import)
    monkeypatch.delenv("ADMIN_PASSWORD_HASH", raising=False)

    desktop.detect_de.cache_clear()  # higiene do lru_cache entre testes
    get_settings.cache_clear()
    yield data_dir
    db.clear_database_key()  # higiene da chave de DB entre testes (Fase 2)
    _reset_login_throttle()
    desktop.detect_de.cache_clear()
    get_settings.cache_clear()


# ------------------------------------------------------------------ Fase 3


@pytest.fixture
def api_env(app_env):
    """Sandbox + hash admin conhecido ('testpw') + session store zerado."""
    fake_env = app_env.parent / ".env"
    hashed = bcrypt.hashpw(b"testpw", bcrypt.gensalt()).decode()
    fake_env.write_text(f"ADMIN_PASSWORD_HASH={hashed}\n")
    get_settings.cache_clear()

    from adapter.dependencies import _session_store
    from adapter.routes import system as _system

    _session_store.wipe()
    _system._stop_watcher()
    yield app_env
    _system._stop_watcher()
    _session_store.wipe()
    get_settings.cache_clear()


@pytest.fixture
async def client(api_env):
    from httpx import ASGITransport, AsyncClient

    from adapter.main import app

    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport,
        base_url="http://test",
        headers={"Accept-Language": "pt-BR"},
    ) as ac:
        yield ac
