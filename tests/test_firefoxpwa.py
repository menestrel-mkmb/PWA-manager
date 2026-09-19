"""Guardas da integração com o firefoxpwa (Fase 6, D1)."""
import json

from pwm import firefoxpwa


def test_find_config_override(app_env, monkeypatch, tmp_path):
    cfg = tmp_path / "fw.json"
    cfg.write_text("{}")
    monkeypatch.setenv("PWM_FIREFOX_CONFIG", str(cfg))
    assert firefoxpwa.find_config_path() == cfg


def test_find_config_override_missing_returns_none(app_env, monkeypatch, tmp_path):
    monkeypatch.setenv("PWM_FIREFOX_CONFIG", str(tmp_path / "nope.json"))
    assert firefoxpwa.find_config_path() is None


def test_read_sites(app_env, monkeypatch, tmp_path):
    cfg = tmp_path / "fw.json"
    cfg.write_text(json.dumps({
        "sites": {
            "app1": {"config": {"name": "App 1"}},
            "app2": {"config": {"name": "App 2"}},
        }
    }))
    monkeypatch.setenv("PWM_FIREFOX_CONFIG", str(cfg))

    assert firefoxpwa.site_ids() == {"app1", "app2"}
    assert firefoxpwa.read_sites()["app1"]["config"]["name"] == "App 1"


def test_read_config_corrupt_returns_empty(app_env, monkeypatch, tmp_path):
    cfg = tmp_path / "fw.json"
    cfg.write_text("{nao-json")
    monkeypatch.setenv("PWM_FIREFOX_CONFIG", str(cfg))
    assert firefoxpwa.read_config() == {}


def test_read_config_absent_returns_empty(app_env, monkeypatch, tmp_path):
    monkeypatch.setenv("PWM_FIREFOX_CONFIG", str(tmp_path / "nope.json"))
    assert firefoxpwa.read_config() == {}


def test_list_profiles_cli_parses_ids(app_env, monkeypatch):
    class FakeResult:
        returncode = 0
        stdout = (
            "Profile 01KVATX7SSE5Z7Z0T58RSPB0E3 (Trabalho)\n"
            "  - App 01KVATY485W9N7JYXT7VTTFJAN\n"
        )

    monkeypatch.setattr(firefoxpwa, "cli_path", lambda: "/usr/bin/firefoxpwa")
    monkeypatch.setattr(firefoxpwa.subprocess, "run", lambda *a, **k: FakeResult())

    ids = firefoxpwa.list_profiles_cli()

    assert "01KVATX7SSE5Z7Z0T58RSPB0E3" in ids
    assert "01KVATY485W9N7JYXT7VTTFJAN" in ids


def test_list_profiles_cli_absent_binary(app_env, monkeypatch):
    monkeypatch.setattr(firefoxpwa, "cli_path", lambda: None)
    assert firefoxpwa.list_profiles_cli() is None


def test_list_profiles_cli_nonzero_returns_none(app_env, monkeypatch):
    class FakeResult:
        returncode = 1
        stdout = ""

    monkeypatch.setattr(firefoxpwa, "cli_path", lambda: "/usr/bin/firefoxpwa")
    monkeypatch.setattr(firefoxpwa.subprocess, "run", lambda *a, **k: FakeResult())
    assert firefoxpwa.list_profiles_cli() is None
