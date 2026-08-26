"""Isolamento hermético: nenhum teste toca data/, .env ou /tmp reais."""
from pathlib import Path

import pytest

from pwm import cli, config, db, desktop, profiles, recovery, session, sync
from pwm.config import get_settings


@pytest.fixture
def app_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Redireciona todos os caminhos do app para um sandbox temporário."""
    data_dir = tmp_path / "data"
    profiles_dir = data_dir / "profiles"
    profiles_dir.mkdir(parents=True)
    (data_dir / "backups").mkdir()

    fake_env = tmp_path / ".env"
    fake_db = data_dir / "persona_manager.db"
    fake_live_cfg = tmp_path / "live-config.json"
    fake_apps_dir = tmp_path / "applications"
    fake_apps_dir.mkdir()

    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "PROFILES_DIR", profiles_dir)
    monkeypatch.setattr(config, "BACKUP_DIR", data_dir / "backups")
    monkeypatch.setattr(config, "DB_PATH", fake_db)
    monkeypatch.setattr(config, "ENV_FILE", fake_env)
    monkeypatch.setattr(config, "LIVE_CONFIG_PATH", fake_live_cfg)

    # Módulos que vincularam constantes no próprio namespace no import
    monkeypatch.setattr(db, "DB_PATH", fake_db)
    monkeypatch.setattr(recovery, "DB_PATH", fake_db)
    monkeypatch.setattr(recovery, "PROFILES_DIR", profiles_dir)
    monkeypatch.setattr(recovery, "MANIFEST_PATH", tmp_path / "manifest.json")
    monkeypatch.setattr(cli, "ENV_FILE", fake_env)
    monkeypatch.setattr(profiles, "PROFILES_DIR", profiles_dir)
    monkeypatch.setattr(session, "PROFILES_DIR", profiles_dir)
    monkeypatch.setattr(sync, "PROFILES_DIR", profiles_dir)
    monkeypatch.setattr(sync, "LIVE_CONFIG_PATH", fake_live_cfg)
    monkeypatch.setattr(desktop, "APPS_DIR", fake_apps_dir)

    # Ambiente sem segredo pré-existente (o .env real já foi carregado no import)
    monkeypatch.delenv("ADMIN_PASSWORD_HASH", raising=False)

    desktop.detect_de.cache_clear()  # higiene do lru_cache entre testes
    get_settings.cache_clear()
    yield data_dir
    desktop.detect_de.cache_clear()
    get_settings.cache_clear()
