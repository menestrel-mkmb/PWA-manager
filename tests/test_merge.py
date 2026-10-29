import json
import stat

import pytest
from db_helpers import add_persona, add_site, assign, init_db

from pwm import config
from pwm import merge
from pwm.merge import generate_config, publish_config, write_config


def test_empty_db_returns_consistent_shape(app_env):
    init_db()
    assert generate_config() == {"personas": {}, "sites": {}}


def test_keys_sorted_alphabetically_at_every_level(app_env):
    init_db()
    add_persona("zeta", "Zeta", sort=1)
    add_persona("alpha", "Alpha", sort=2)
    add_site("zz-site", "B")
    add_site("aa-site", "A")
    assign("zeta", "zz-site")
    assign("alpha", "aa-site")

    cfg = generate_config()

    assert list(cfg["personas"].keys()) == sorted(cfg["personas"].keys())
    for persona in cfg["personas"].values():
        keys = list(persona["sites"].keys())
        assert keys == sorted(keys)
    # Contrato completo: recursivamente ordenável por dump com sort_keys
    assert cfg == json.loads(json.dumps(cfg, sort_keys=True))


def test_dedup_wins_lower_sort_order(app_env):
    """Critério de aceite: site duplicado fica na persona de menor sort_order."""
    init_db()
    add_persona("p_late", "Late", sort=10)
    add_persona("p_early", "Early", sort=1)
    add_site("shared")
    # Inserção em ordem CONTRÁRIA à prioridade: pega SQL sem ORDER BY correto
    assign("p_late", "shared")
    assign("p_early", "shared")

    cfg = generate_config()

    assert list(cfg["personas"]["p_early"]["sites"].keys()) == ["shared"]
    assert cfg["personas"]["p_late"]["sites"] == {}


def test_disabled_persona_excluded_entirely(app_env):
    init_db()
    add_persona("off", "Off", enabled=False, sort=0)
    add_site("s1")
    assign("off", "s1")

    assert generate_config() == {"personas": {}, "sites": {}}


def test_write_config_atomic_and_sorted_file(app_env):
    init_db()
    out = app_env / "config.complete.json"

    write_config(out)

    raw = out.read_text()
    assert raw.endswith("\n")
    assert json.loads(raw) == generate_config()
    assert not out.with_suffix(".json.tmp").exists()


def test_write_config_backups_valid_previous(app_env):
    init_db()
    out = app_env / "config.complete.json"
    bak = app_env / "config.last_valid.json"
    out.write_text('{"previous": true}\n')

    write_config(out, bak)

    assert bak.exists()
    assert json.loads(bak.read_text()) == {"previous": True}
    assert "previous" not in json.loads(out.read_text())


def test_write_config_skips_backup_of_corrupted_previous(app_env):
    init_db()
    out = app_env / "config.complete.json"
    bak = app_env / "config.last_valid.json"
    out.write_text("{corrompido!!!")

    write_config(out, bak)

    assert not bak.exists()
    assert json.loads(out.read_text()) == generate_config()


def test_generate_config_never_writes_to_disk(app_env):
    """Armadilha nº 1 da fase: generate_config é função pura de leitura."""
    init_db()
    before = sorted(p.name for p in app_env.rglob("*"))
    generate_config()
    assert before == sorted(p.name for p in app_env.rglob("*"))


# ------------------------------------------------------------------ Fase 8: publish_config


def test_publish_config_writes_snapshot_and_live(app_env):
    """F8-D5: config vivo deriva do DB; snapshot e live ficam idênticos."""
    init_db()
    add_persona("p", "P", enabled=True)
    add_site("s", name="S")
    assign("p", "s")
    (app_env / "config.complete.json").write_text('{"previous": true}\n')

    out = publish_config()

    assert out == app_env / "config.complete.json"
    assert (app_env / "config.last_valid.json").exists()
    assert config.LIVE_CONFIG_PATH.read_text() == out.read_text()
    assert json.loads(config.LIVE_CONFIG_PATH.read_text()) == generate_config()


def test_publish_config_custom_live_path(app_env):
    init_db()
    live = app_env.parent / "outro" / "live-config.json"

    publish_config(live_path=live)

    assert live.exists()
    assert json.loads(live.read_text()) == generate_config()


def test_publish_config_overwrites_stale_live(app_env):
    """Um live antigo (ex.: pós-boot com toggles) é sobrescrito sem drift."""
    init_db()
    add_persona("p", "P", enabled=True)
    add_site("s", name="S")
    assign("p", "s")
    config.LIVE_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    config.LIVE_CONFIG_PATH.write_text('{"stale": true}\n')

    publish_config()

    assert json.loads(config.LIVE_CONFIG_PATH.read_text()) == generate_config()
    assert "stale" not in config.LIVE_CONFIG_PATH.read_text()


# ------------------------------------------------- PA-10: escrita do live


def test_publish_config_is_atomic_on_copy_failure(app_env, monkeypatch):
    init_db()
    add_persona("p", "P", enabled=True)
    add_site("s", name="S")
    assign("p", "s")
    config.LIVE_CONFIG_PATH.write_text('{"old": true}\n')

    def boom(_src, _dest):
        raise OSError("disco cheio")

    monkeypatch.setattr(merge, "_atomic_copy", boom)
    with pytest.raises(OSError):
        publish_config()

    assert config.LIVE_CONFIG_PATH.read_text() == '{"old": true}\n'
    assert not config.LIVE_CONFIG_PATH.with_name(
        config.LIVE_CONFIG_PATH.name + ".tmp"
    ).exists()


def test_publish_config_runs_under_profile_ops(app_env, monkeypatch):
    from contextlib import contextmanager

    entered = []

    @contextmanager
    def recorder():
        entered.append(True)
        yield

    init_db()
    monkeypatch.setattr(merge, "profile_ops", recorder)

    publish_config()

    assert entered == [True]


def test_publish_config_sets_0600(app_env):
    init_db()
    publish_config()

    for path in (app_env / "config.complete.json", config.LIVE_CONFIG_PATH):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_sync_live_config_delegates_to_publish(app_env, monkeypatch):
    from adapter.routes import system

    init_db()
    config.LIVE_CONFIG_PATH.write_text('{"stale": true}\n')
    called = []
    monkeypatch.setattr(merge, "publish_config", lambda: called.append(True))

    system._sync_live_config()

    assert called == [True]


def test_sync_live_config_tolerates_corrupt_live(app_env):
    from adapter.routes import system

    init_db()
    config.LIVE_CONFIG_PATH.write_text("{")

    system._sync_live_config()

    assert json.loads(config.LIVE_CONFIG_PATH.read_text()) == generate_config()
