"""Instalação D14 (docs/addons-ui-v2.md §0/D14): fonte de XPI honesta + cache,
policy temporária (ExtensionSettings merge only-ours), diálogo (pendência +
cancelamento com restauração de start_url) e silencioso (status +
auto-conclusão quando 100% instalado — remocão da entrada).

Sandbox completo: template com XPI, perfis com prefs.js e policies.json sob
PWM_EXTERNAL_HOME — nada toca o host real.
"""
import json
import os
from pathlib import Path

import pytest

from pwm import addons, config, policy, profiles_io

OTHER = "01OTHERPROFILE00000000000000000"
ADDON_ID = "redgifs-downloader@meemuboi.to"


def _policy_path() -> Path:
    return policy.policy_path()


def _write_policies(content: dict) -> None:
    p = policy.policy_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(content, indent=1) + "\n", encoding="utf-8")


def _base_policies() -> dict:
    """Policy com uma entrada PRÉ-existente de terceiro (uBlock real)."""
    return {"policies": {"ExtensionSettings": {
        "uBlock0@raymondhill.net": {
            "installation_mode": "normal_installed",
            "install_url": "https://addons.mozilla.org/…/uBlock.xpi",
        },
    }}}


def _make_profile_dir(profile_id: str, *, with_xpi: bool = False) -> Path:
    """Perfil sintético do sandbox (prefs.js vazio + xpi opcional)."""
    d = profiles_io.profile_path(profile_id)
    d.mkdir(parents=True, exist_ok=True)
    (d / "prefs.js").write_text(
        'user_pref("extensions.webextensions.uuids", "");\n', encoding="utf-8"
    )
    if with_xpi:
        (d / "extensions").mkdir(exist_ok=True)
        (d / "extensions" / f"{ADDON_ID}.xpi").write_bytes(b"xpi-fake")
    return d


def _install_proof(profile_id: str, uuid: str = "aaaaaaaa-1111-4522-8333-444444444444") -> None:
    """Simula a prova em disco do Gecko: uuid do add-on no prefs.js."""
    (profiles_io.profile_path(profile_id) / "prefs.js").write_text(
        'user_pref("extensions.webextensions.uuids",'
        f' "{{\\"{ADDON_ID}\\":\\"{uuid}\\"}}");\n',
        encoding="utf-8",
    )


# ------------------------------------------------------------ fonte de XPI


def test_resolve_xpi_template_first(app_env, tmp_path):
    tpl = tmp_path / "firefoxpwa" / "template" / "t1.template"
    (tpl / "extensions").mkdir(parents=True)
    (tpl / "extensions" / f"{ADDON_ID}.xpi").write_bytes(b"tpl")
    os.environ["PWM_TEMPLATE_DIR"] = str(tpl)
    try:
        got = addons.resolve_xpi_source(ADDON_ID)
    finally:
        del os.environ["PWM_TEMPLATE_DIR"]
    assert got == tpl / "extensions" / f"{ADDON_ID}.xpi"


def test_resolve_xpi_fallback_and_honest_error(app_env):
    # sem template e sem XPI em qualquer perfil → AddonError (sem mentira)
    with pytest.raises(addons.AddonError, match="XPI indisponível"):
        addons.resolve_xpi_source(ADDON_ID)
    # XPI em perfil conhecido resolve (E7: redgifs/enhancer existem em
    # outros perfis no ambiente real)
    _make_profile_dir(OTHER, with_xpi=True)
    src = addons.resolve_xpi_source(ADDON_ID)
    assert src.name == f"{ADDON_ID}.xpi" and src.parent.name == "extensions"


def test_ensure_xpi_cache(app_env):
    _make_profile_dir(OTHER, with_xpi=True)
    dest = addons.ensure_xpi_cache(ADDON_ID)
    assert dest.read_bytes() == b"xpi-fake"
    assert dest.parent == config.DATA_DIR / "addon-xpi"


# ---------------------------------------------------------------- policy


def test_policy_add_remove_managed(app_env):
    _write_policies(_base_policies())
    st = policy.add_extension_setting(ADDON_ID, install_url="http://x/")
    assert st == "added"
    data = json.loads(_policy_path().read_text())
    assert data["policies"]["ExtensionSettings"][ADDON_ID]["install_url"] == "http://x/"
    assert policy.managed_entry(ADDON_ID) is not None
    backups = (config.DATA_DIR / "policy-backups").iterdir()
    assert any(p.name.startswith("policies-") for p in backups)
    # idempotente
    assert policy.add_extension_setting(
        ADDON_ID, install_url="http://x/"
    ) == "already-managed"
    # remove = só o nosso
    assert policy.remove_extension_setting(ADDON_ID) is True
    loaded = json.loads(_policy_path().read_text())
    assert ADDON_ID not in loaded["policies"]["ExtensionSettings"]
    assert policy.managed_entry(ADDON_ID) is None
    # uBlock (terceiro) continua
    assert "uBlock0@raymondhill.net" in loaded["policies"]["ExtensionSettings"]


def test_policy_foreign_entry_untouched(app_env):
    _write_policies(_base_policies())
    st = policy.add_extension_setting(
        "uBlock0@raymondhill.net", install_url="http://x/"
    )
    assert st == "already-foreign"
    before = _policy_path().read_text()
    assert policy.remove_extension_setting("uBlock0@raymondhill.net") is False
    assert _policy_path().read_text() == before


# ---------------------------------------------------------------- diálogo


def test_dialog_launch_pending_and_cancel(app_env, monkeypatch):
    _make_profile_dir(OTHER, with_xpi=True)
    monkeypatch.setattr(addons, "_launch_site", lambda sid, url: "start-url")
    monkeypatch.setattr(
        addons,
        "_site_of_profile",
        lambda pid: (
            "01SITE",
            {"profile": pid, "config": {"start_url": "https://x/"}},
        ),
    )
    r = addons.launch_dialog_install(OTHER, ADDON_ID)
    assert r["via"] == "start-url"
    entry = addons._load_install_state()["dialog"][ADDON_ID][OTHER]
    assert entry["original_start_url"] == "https://x/"
    assert addons.get_state(OTHER, ADDON_ID)["state"] == "awaiting"

    monkeypatch.setattr(addons, "_restore_start_url", lambda sid, o: None)
    c = addons.install_cancel(OTHER, ADDON_ID)
    assert c["cancelled"] == [OTHER]
    assert addons.get_state(OTHER, ADDON_ID)["state"] == "cancelled"
    assert OTHER not in addons._load_install_state()["dialog"][ADDON_ID]


def test_dialog_install_status_proof(app_env, monkeypatch):
    _make_profile_dir(OTHER, with_xpi=True)
    monkeypatch.setattr(addons, "_launch_site", lambda sid, url: "launch")
    monkeypatch.setattr(
        addons,
        "_site_of_profile",
        lambda pid: ("01SITE", {"config": {"start_url": None}}),
    )
    addons.launch_dialog_install(OTHER, ADDON_ID)
    # start-url NÃO foi trocado no modo launch — pendente existe sem
    # start_url salvo
    entry = addons._load_install_state()["dialog"][ADDON_ID][OTHER]
    assert entry["via"] == "launch"
    assert entry["original_start_url"] is None
    _install_proof(OTHER)
    st = addons.install_status(ADDON_ID)
    assert st["dialog"][0]["installed"] is True
    assert OTHER not in st["pending"]["dialog"]
    assert addons.get_state(OTHER, ADDON_ID)["state"] == "installed"


# ------------------------------------------------------------- silencioso


def test_silent_lifecycle(app_env):
    _make_profile_dir(OTHER, with_xpi=True)
    _write_policies(_base_policies())
    r = addons.install_silent(ADDON_ID, [OTHER])
    assert r["policy"] == "added"
    url = r["install_url"]
    assert url.startswith("http://127.0.0.1:8765/api/addons/xpi/")
    pol = json.loads(_policy_path().read_text())
    assert pol["policies"]["ExtensionSettings"][ADDON_ID]["install_url"] == url
    assert addons.get_state(OTHER, ADDON_ID)["state"] == "awaiting"

    # status antes da instalação: pendente vivo + entrada viva
    st = addons.install_status(ADDON_ID)
    assert st["silent"][0]["installed"] is False
    assert pol["policies"]["ExtensionSettings"].get(ADDON_ID)

    # instalação acontece (prova em disco) → entrada removida (Q1)
    _install_proof(OTHER)
    st = addons.install_status(ADDON_ID)
    assert st["silent"][0]["installed"] is True
    assert st["policy_removed"] is True
    loaded = json.loads(_policy_path().read_text())
    assert ADDON_ID not in loaded["policies"]["ExtensionSettings"]
    assert addons.get_state(OTHER, ADDON_ID)["state"] == "installed"


def test_install_state_is_lazy(app_env, monkeypatch):
    """Anti-ES: caminho do estado resolvido na chamada (data dir pode ser
    remapeado depois do import — sandbox de testes)."""
    import json as _j

    from pwm.addons import _install_state_path

    path = _install_state_path()
    assert path.parent == config.DATA_DIR
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_j.dumps({"dialog": {}, "silent": {"a/": {}}}))
    assert addons._load_install_state()["silent"] == {"a/": {}}


def test_dialog_refusal_detected(app_env, monkeypatch):
    """Abriu (seen_open) e fechou sem confirmar ⇒ pendente cancelado."""
    _make_profile_dir(OTHER, with_xpi=True)
    monkeypatch.setattr(addons, "_launch_site", lambda sid, url: "launch")
    monkeypatch.setattr(
        addons,
        "_site_of_profile",
        lambda pid: ("01SITE", {"config": {"start_url": "https://x/"}}),
    )
    addons.launch_dialog_install(OTHER, ADDON_ID)
    st = addons.install_status(ADDON_ID)
    assert st["dialog"][0]["in_use"] is False
    assert OTHER in st["pending"]["dialog"]  # ainda aguardando (nunca abriu)
    # usuario abriu o PWA (seen_open gravado) sem confirmar e fechou
    data = addons._load_install_state()
    data["dialog"][ADDON_ID][OTHER]["seen_open"] = True
    addons._save_install_state(data)
    st = addons.install_status(ADDON_ID)
    assert OTHER not in st["pending"]["dialog"]
    assert addons.get_state(OTHER, ADDON_ID)["state"] == "cancelled"
