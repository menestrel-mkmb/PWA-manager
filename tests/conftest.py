"""Isolamento hermético: nenhum teste toca data/, .env ou /tmp reais."""
import pytest
from pathlib import Path

import pwm.config as config
import pwm.cli as cli
import pwm.db as db
import pwm.recovery as recovery
from pwm.config import get_settings


@pytest.fixture
def app_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Redireciona todos os caminhos do app para um sandbox temporário."""
    data_dir = tmp_path / "data"
    (data_dir / "profiles").mkdir(parents=True)
    (data_dir / "backups").mkdir()

    fake_env = tmp_path / ".env"
    fake_db = data_dir / "persona_manager.db"

    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "PROFILES_DIR", data_dir / "profiles")
    monkeypatch.setattr(config, "BACKUP_DIR", data_dir / "backups")
    monkeypatch.setattr(config, "DB_PATH", fake_db)
    monkeypatch.setattr(config, "ENV_FILE", fake_env)

    # Módulos que vincularam constantes no próprio namespace no import
    monkeypatch.setattr(db, "DB_PATH", fake_db)
    monkeypatch.setattr(recovery, "DB_PATH", fake_db)
    monkeypatch.setattr(recovery, "PROFILES_DIR", data_dir / "profiles")
    monkeypatch.setattr(recovery, "MANIFEST_PATH", tmp_path / "manifest.json")
    monkeypatch.setattr(cli, "ENV_FILE", fake_env)

    # Ambiente sem segredo pré-existente (o .env real já foi carregado no import)
    monkeypatch.delenv("ADMIN_PASSWORD_HASH", raising=False)

    get_settings.cache_clear()
    yield data_dir
    get_settings.cache_clear()
