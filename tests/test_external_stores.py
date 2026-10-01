"""Isolamento dos stores externos do host + guarda de escrita (T1…T6).

Docs: docs/external-stores-isolation.md (ES-1…ES-17, ES-D1…ES-D9, E1…E9).

T1 é o teste que teria pego o incidente de 2026-09-29: só **subprocesso**
resolve o caminho de verdade, porque as constantes são bindadas no import
(ES-14).
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from pwm import catalog, config, desktop, external, merge, profiles_io, session, sync
from pwm.external import HostStoreBlockedError

REPO = Path(__file__).resolve().parents[1]

PRINT_STORES = (
    "import json; from pwm import external;"
    "print(json.dumps({k: str(v) for k, v in external.store_paths().items()}))"
)


def _clean_env(extra: dict) -> dict:
    """Env sem nenhum PWM_* herdado (hermeticidade do subprocesso)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("PWM_")}
    env.pop("XDG_DATA_HOME", None)
    env.update(extra)
    env["PYTHONPATH"] = str(REPO)
    return env


def _store_paths(env: dict) -> dict:
    r = subprocess.run(
        [sys.executable, "-c", PRINT_STORES],
        capture_output=True, text=True, env=env, cwd=str(REPO),
        check=False, timeout=60,
    )
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


# ------------------------------------------------------------------ T1 ---


def test_t1_no_store_escapes_the_declared_root(tmp_path):
    """`PWM_EXTERNAL_HOME=$tmp` -> os 4 stores ficam DENTRO da raiz.

    É exatamente o contrário do incidente: na sandbox só `PWM_DATA_DIR` foi
    declarado e 4 de 6 stores seguiram para o HOME real.
    """
    home = str(Path.home())
    paths = _store_paths(_clean_env({"PWM_EXTERNAL_HOME": str(tmp_path)}))

    assert len(paths) == 4
    for name, p in paths.items():
        assert p.startswith(str(tmp_path) + os.sep), (name, p)
        assert not p.startswith(home + os.sep), (name, p)


def test_t1_default_root_is_still_the_real_home(tmp_path):
    """Sem raiz declarada os caminhos NÃO mudam (ES-D1: default idêntico)."""
    home = Path.home()
    paths = _store_paths(_clean_env({}))

    assert paths["real_profiles"] == str(
        home / ".local" / "share" / "firefoxpwa" / "profiles"
    )
    assert paths["firefoxpwa_config"] == str(
        home / ".local" / "share" / "firefoxpwa" / "config.json"
    )
    assert paths["apps"] == str(home / ".local" / "share" / "applications")
    assert paths["live_config"] == str(
        home / ".config" / "pwa-manager" / "config.json"
    )


# ----------------------------------------------------------- fixtures ---


@pytest.fixture
def no_authorization(app_env, monkeypatch):
    """Cenário do incidente: nenhuma raiz declarada, nenhuma flag."""
    monkeypatch.delenv("PWM_EXTERNAL_HOME", raising=False)
    monkeypatch.delenv("PWM_HOST_STORES", raising=False)
    return app_env


def _prepare(name: str, tmp_path: Path) -> dict[Path, str]:
    """Cria as entradas de cada ponto de escrita e devolve o que deve
    sobreviver intacto: `""` = não pode existir ao final; outro texto =
    conteúdo que não pode mudar."""
    catalog_dir = tmp_path / "fw-catalog"
    apps = desktop.APPS_DIR
    host = profiles_io.REAL_PROFILES_DIR

    if name == "save_catalog":
        return {catalog_dir / "config.json": ""}
    if name == "backup_catalog":
        p = catalog_dir / "config.json"
        p.parent.mkdir(exist_ok=True)
        p.write_text('{"orig": true}')
        return {p: '{"orig": true}', p.with_name(p.name + ".pwm.bak"): ""}
    if name == "restore_catalog":
        p = catalog_dir / "config.json"
        p.parent.mkdir(exist_ok=True)
        p.write_text('{"orig": true}')
        p.with_name(p.name + ".pwm.bak").write_text('{"backup": true}')
        return {p: '{"orig": true}'}
    if name == "toggle_visibility":
        entry = apps / "FFPWA-01APP.desktop"
        entry.parent.mkdir(parents=True, exist_ok=True)
        entry.write_text("[Desktop Entry]\n")
        return {entry: "[Desktop Entry]\n", apps / "FFPWA-01APP.deskcrypt": ""}
    if name in ("lock_profile", "unlock_profile", "resolve_real_pending_discard"):
        d = host / "01PROFILE"
        d.mkdir(parents=True, exist_ok=True)
        (d / "user.js").write_text('pref("a", true);')
        return {d / "user.js": 'pref("a", true);'}
    if name == "publish_config":
        return {
            config.LIVE_CONFIG_PATH: "",
            config.DATA_DIR / "config.complete.json": "",
        }
    if name == "restore_snapshot":
        return {sync.LIVE_CONFIG_PATH: ""}
    raise AssertionError(f"ponto de escrita desconhecido: {name}")  # pragma: no cover


def _fire(name: str, tmp_path: Path) -> None:
    """Dispara o ponto de escrita (E6) — precisa morrer na guarda."""
    catalog_path_ = tmp_path / "fw-catalog" / "config.json"
    if name == "save_catalog":
        catalog.save_catalog({"sites": {}}, catalog_path_)
    elif name == "backup_catalog":
        catalog.backup_catalog(catalog_path_)
    elif name == "restore_catalog":
        catalog.restore_catalog(catalog_path_)
    elif name == "toggle_visibility":
        desktop.toggle_visibility("01APP", True)
    elif name == "lock_profile":
        session.lock_profile("01PROFILE", b"k" * 32)
    elif name == "unlock_profile":
        session.unlock_profile("01PROFILE", b"k" * 32)
    elif name == "resolve_real_pending_discard":
        sync.resolve_real_pending_discard("01PROFILE")
    elif name == "publish_config":
        merge.publish_config()
    elif name == "restore_snapshot":
        sync.restore_snapshot()
    else:  # pragma: no cover — guarda de digitação
        raise AssertionError(f"ponto de escrita desconhecido: {name}")


# ------------------------------------------------------------------ T2 ---


@pytest.mark.parametrize(
    "point",
    [
        "save_catalog",
        "backup_catalog",
        "restore_catalog",
        "toggle_visibility",
        "lock_profile",
        "unlock_profile",
        "resolve_real_pending_discard",
        "publish_config",
        "restore_snapshot",
    ],
)
def test_t2_every_host_write_point_is_blocked(no_authorization, tmp_path, point):
    """Guarda negativa: exceção tipada E filesystem intocado (ES-D6)."""
    untouched = _prepare(point, tmp_path)

    with pytest.raises(HostStoreBlockedError) as exc:
        _fire(point, tmp_path)

    message = str(exc.value)
    assert "PWM_EXTERNAL_HOME" in message  # correção 1
    assert "PWM_HOST_STORES" in message     # correção 2

    for path, expected in untouched.items():
        if expected == "":
            assert not path.exists(), path
        else:
            assert path.is_file() and path.read_text() == expected, path


def test_t2_blocked_error_is_a_permission_error(no_authorization, tmp_path):
    """Propaga sem mudança de API: família `PermissionError` (ES-D6)."""
    with pytest.raises(PermissionError):
        _fire("save_catalog", tmp_path)


# ------------------------------------------------------------------ T3 ---


def test_t3_flag_authorizes_without_root(app_env, monkeypatch, tmp_path):
    monkeypatch.delenv("PWM_EXTERNAL_HOME", raising=False)
    monkeypatch.setenv("PWM_HOST_STORES", "1")

    target = tmp_path / "fw-catalog" / "config.json"
    target.parent.mkdir()
    catalog.save_catalog({"sites": {"a": {}}}, target)

    assert target.exists()


def test_t3_declared_root_authorizes_without_flag(app_env, tmp_path):
    """app_env declara a raiz (T6) — nenhum PWM_HOST_STORES envolvido."""
    assert not external.is_authorized()
    assert external.external_home_declared()

    target = tmp_path / "fw-catalog" / "config.json"
    target.parent.mkdir()
    catalog.save_catalog({"sites": {"a": {}}}, target)

    assert target.exists()


# ------------------------------------------------------------------ T4 ---


def test_t4_incident_data_dir_never_authorizes_host_store(
    no_authorization, tmp_path, monkeypatch
):
    """Regressão do incidente de 2026-09-29.

    Uma "segunda instância" com `PWM_DATA_DIR` próprio (a sandbox destruiu
    os profiles reais) NÃO pode apagar o store do host: `lock_profile`
    — o ponto que fazia o `rmtree` — é barrado antes de tocar no diretório.
    """
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "sandbox-data")

    host_root = tmp_path / "hostroot" / "profiles"
    victim = host_root / "01PROFILE"
    victim.mkdir(parents=True)
    (victim / "user.js").write_text('pref("a", true);')
    monkeypatch.setattr(profiles_io, "REAL_PROFILES_DIR", host_root)

    with pytest.raises(HostStoreBlockedError):
        session.lock_profile("01PROFILE", b"k" * 32)

    assert (victim / "user.js").exists()
    assert (victim / "user.js").read_text() == 'pref("a", true);'
    assert not list(tmp_path.joinpath("sandbox-data").glob("real-profiles/*"))


# ------------------------------------------------------------------ T5 ---


def test_t5_precedence_fine_override_root_default(app_env, monkeypatch, tmp_path):
    root = tmp_path / "root"
    monkeypatch.setenv("PWM_EXTERNAL_HOME", str(root))
    for key in ("PWM_REAL_PROFILES_DIR", "PWM_FIREFOX_CONFIG", "PWM_APPS_DIR"):
        monkeypatch.delenv(key, raising=False)

    # 1) default derivado da raiz (sem nenhum override fino)
    assert external.real_profiles_dir() == (
        root / ".local" / "share" / "firefoxpwa" / "profiles"
    )
    assert external.firefoxpwa_config_path() == (
        root / ".local" / "share" / "firefoxpwa" / "config.json"
    )
    assert external.apps_dir() == root / ".local" / "share" / "applications"
    assert external.live_config_path() == (
        root / ".config" / "pwa-manager" / "config.json"
    )

    # 2) override fino vence a raiz (ES-D2)
    monkeypatch.setenv("PWM_REAL_PROFILES_DIR", str(tmp_path / "fine-profiles"))
    monkeypatch.setenv("PWM_FIREFOX_CONFIG", str(tmp_path / "fine-config.json"))
    monkeypatch.setenv("PWM_APPS_DIR", str(tmp_path / "fine-apps"))
    monkeypatch.setenv("PWM_LIVE_CONFIG", str(tmp_path / "fine-live.json"))

    assert external.real_profiles_dir() == tmp_path / "fine-profiles"
    assert external.firefoxpwa_config_path() == tmp_path / "fine-config.json"
    assert external.apps_dir() == tmp_path / "fine-apps"
    assert external.live_config_path() == tmp_path / "fine-live.json"

    # 3) sem raiz: volta ao default de $HOME (idêntico ao de hoje)
    for key in ("PWM_EXTERNAL_HOME", "PWM_REAL_PROFILES_DIR", "PWM_FIREFOX_CONFIG",
                "PWM_APPS_DIR", "PWM_LIVE_CONFIG"):
        monkeypatch.delenv(key, raising=False)

    home = Path.home()
    assert external.real_profiles_dir() == (
        home / ".local" / "share" / "firefoxpwa" / "profiles"
    )
    assert external.apps_dir() == home / ".local" / "share" / "applications"
    assert external.live_config_path() == (
        home / ".config" / "pwa-manager" / "config.json"
    )


# ------------------------------------------------------------------ T6 ---


def test_t6_app_env_declares_root_and_never_the_flag(app_env):
    """A raiz declarada basta — os testes existentes não dependem da flag."""
    assert external.external_home_declared()
    assert not external.is_authorized()

    status = external.status()
    assert status["authorized"] is True
    assert all(s["writable"] for s in status["stores"].values())


def test_t6_data_dir_always_writable(app_env, tmp_path):
    """`DATA_DIR` é do próprio app e nunca é bloqueado pela guarda (ES-D4)."""
    assert external.can_write(tmp_path / "data" / "whatever.json") is True
