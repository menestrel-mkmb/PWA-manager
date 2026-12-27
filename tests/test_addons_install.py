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
    with pytest.raises(addons.AddonError, match="XPI unavailable"):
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


def test_policy_managed_file_is_written_atomically(app_env, monkeypatch):
    path = config.DATA_DIR / "addon-policy.json"
    policy._save_managed({"a": {"ts": "1"}})
    before = path.read_text()
    assert path.stat().st_mode & 0o777 == 0o600

    def boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(addons.os, "replace", boom)
    with pytest.raises(OSError):
        policy._save_managed({"a": {"ts": "2"}})

    assert path.read_text() == before
    assert not list(config.DATA_DIR.glob("addon-policy.json*.tmp"))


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
    st = addons.get_state(OTHER, ADDON_ID)
    assert st["state"] == "awaiting"
    # launch falhou ⇒ motivo honesto (janela não abriu; só a reserva)
    assert "open the PWA manually" in st["reason"]

    restored = []
    monkeypatch.setattr(
        addons, "_restore_start_url", lambda sid, o: restored.append((sid, o))
    )
    c = addons.install_cancel(OTHER, ADDON_ID)
    assert c["cancelled"] == [OTHER]
    assert addons.get_state(OTHER, ADDON_ID)["state"] == "cancelled"
    assert restored == [("01SITE", "https://x/")]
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
    entry = addons._load_install_state()["dialog"][ADDON_ID][OTHER]
    assert entry["via"] == "launch"
    assert entry["original_start_url"] is None
    # swap falhou (via="launch") ⇒ nada a restaurar na confirmação
    monkeypatch.setattr(
        addons,
        "_restore_start_url",
        lambda *a: pytest.fail("swap falhou — não deve restaurar"),
    )
    _install_proof(OTHER)
    st = addons.install_status(ADDON_ID)
    assert st["dialog"][0]["installed"] is True
    assert OTHER not in st["pending"]["dialog"]
    assert addons.get_state(OTHER, ADDON_ID)["state"] == "installed"


def test_dialog_install_restores_start_url_when_launch_and_swap(
    app_env, monkeypatch
):
    """via="launch+start-url" (design pós-Incidente): swap SEMPRE junto e
    restauração nos 3 destinos (instalado, cancelado, cancel explícito)."""
    _make_profile_dir(OTHER, with_xpi=True)
    monkeypatch.setattr(addons, "_launch_site", lambda sid, url: "launch+start-url")
    monkeypatch.setattr(
        addons,
        "_site_of_profile",
        lambda pid: ("01SITE", {"config": {"start_url": "https://x/"}}),
    )
    addons.launch_dialog_install(OTHER, ADDON_ID)
    assert addons.get_state(OTHER, ADDON_ID)["reason"] == (
        "awaiting confirmation in the PWA"
    )
    restored = []
    monkeypatch.setattr(
        addons, "_restore_start_url", lambda sid, o: restored.append((sid, o))
    )
    # destino 1: confirmado (prova em disco)
    _install_proof(OTHER)
    addons.install_status(ADDON_ID)
    assert restored == [("01SITE", "https://x/")]
    assert addons.get_state(OTHER, ADDON_ID)["state"] == "installed"

    # destino 2: cancel explícito
    restored.clear()
    _make_profile_dir(OTHER, with_xpi=True)  # prefs zerado (sem uuid)
    addons.launch_dialog_install(OTHER, ADDON_ID)
    addons.install_cancel(OTHER, ADDON_ID)
    assert restored == [("01SITE", "https://x/")]

    # destino 3: visto aberto e fechado sem confirmar (seen_open)
    restored.clear()
    addons.launch_dialog_install(OTHER, ADDON_ID)
    data = addons._load_install_state()
    data["dialog"][ADDON_ID][OTHER]["seen_open"] = True
    addons._save_install_state(data)
    addons.install_status(ADDON_ID)
    assert restored == [("01SITE", "https://x/")]
    assert addons.get_state(OTHER, ADDON_ID)["state"] == "cancelled"


# ------------------------------------------- launch (Incidente 2026-10-09) ---


def test_launch_site_combinations(app_env, monkeypatch):
    """swap SEMPRE; via codifica launch/swap; nada funcionou ⇒ erro honesto."""
    calls = {}

    def swap(sid, url):
        calls["swap"] = (sid, url)

    monkeypatch.setattr(addons, "_swap_start_url", swap)
    monkeypatch.setattr(addons, "_spawn_launch", lambda sid, url: True)
    assert addons._launch_site("01SITE", "file:///x.xpi") == "launch+start-url"
    assert calls["swap"] == ("01SITE", "file:///x.xpi")

    monkeypatch.setattr(addons, "_spawn_launch", lambda sid, url: False)
    assert addons._launch_site("01SITE", "file:///x.xpi") == "start-url"

    def boom(sid, url):
        raise addons.AddonError("site update falhou")

    monkeypatch.setattr(addons, "_swap_start_url", boom)
    monkeypatch.setattr(addons, "_spawn_launch", lambda sid, url: True)
    assert addons._launch_site("01SITE", "file:///x.xpi") == "launch"
    monkeypatch.setattr(addons, "_spawn_launch", lambda sid, url: False)
    with pytest.raises(addons.AddonError, match="Could not open the PWA or swap start_url"):
        addons._launch_site("01SITE", "file:///x.xpi")


def test_spawn_launch_uses_systemd_run_transit_unit(app_env, monkeypatch):
    """Fora da cgroup: unit transitória com KillMode=process (Incidente §0)."""
    import subprocess

    seen = {}

    class R:
        returncode = 0
        stdout = "Running as unit: pwm-launch-x"
        stderr = ""

    def fake_run(argv, **kw):
        seen["argv"] = argv
        seen["kw"] = kw
        return R()

    monkeypatch.setattr(
        addons.shutil,
        "which",
        lambda n: {n: "/usr/bin/" + n}.get(n),
    )
    monkeypatch.setattr(subprocess, "run", fake_run)
    assert addons._spawn_launch("01SITE", "file:///x.xpi") is True
    argv = seen["argv"]
    assert argv[0] == "/usr/bin/systemd-run"
    assert "--user" in argv and "--collect" in argv
    assert "-p" in argv and "KillMode=process" in argv
    unit = next(a for a in argv if a.startswith("--unit=pwm-launch-"))
    assert len(unit) > len("--unit=pwm-launch-")
    assert argv[-6:] == [
        "/usr/bin/firefoxpwa", "site", "launch",
        "--url", "file:///x.xpi", "01SITE",
    ]
    assert seen["kw"]["timeout"] == 30


def test_spawn_launch_falls_back_to_popen(app_env, monkeypatch):
    """systemd-run ausente/falhando ⇒ Popen direto; sem DISPLAY ⇒ False."""
    import subprocess

    popped = {}

    class R:
        returncode = 1
        stdout = ""
        stderr = "Failed to start unit"

    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setattr(
        addons.shutil, "which", lambda n: "/usr/bin/firefoxpwa" if n == "firefoxpwa" else None
    )
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **k: pytest.fail("sem systemd-run — run não deve ser chamado"),
    )

    def fake_popen(argv, **kw):
        popped["argv"] = argv
        return object()

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    assert addons._spawn_launch("01SITE", "file:///x.xpi") is True
    assert popped["argv"][0] == "/usr/bin/firefoxpwa"

    # rodando sem systemd-run E sem display ⇒ honesto (False)
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    assert addons._spawn_launch("01SITE", "file:///x.xpi") is False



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


# ------------------------------------------ remoção manual da policy (D14) ---


def test_remove_policy_entry_only_removes_managed(app_env):
    """"Remover policy AMO": tira só a nossa entrada, pendente vira
    cancelled, add-on NÃO é tocado (sem desinstalar)."""
    _make_profile_dir(OTHER, with_xpi=True)
    _write_policies(_base_policies())
    assert addons.install_silent(ADDON_ID, [OTHER])["policy"] == "added"
    st = addons.install_status(ADDON_ID)
    assert st["policy_active"] is True

    out = addons.remove_policy_entry(ADDON_ID)
    assert out == {"policy_removed": True, "cancelled": [OTHER], "done": []}
    loaded = json.loads(_policy_path().read_text())
    assert ADDON_ID not in loaded["policies"]["ExtensionSettings"]
    # terceiro (uBlock) intacto
    assert "uBlock0@raymondhill.net" in loaded["policies"]["ExtensionSettings"]
    assert policy.managed_entry(ADDON_ID) is None
    # pendente cancelado com motivo honesto; nada escrito no perfil
    stt = addons.get_state(OTHER, ADDON_ID)
    assert stt["state"] == "cancelled"
    assert "policy removed" in stt["reason"]
    assert addons.installed_uuid(OTHER, ADDON_ID) is None
    assert ADDON_ID not in addons._load_install_state()["silent"]
    after = addons.install_status(ADDON_ID)
    assert after["policy_active"] is False
    assert after["pending"]["silent"] == []


def test_remove_policy_entry_keeps_installed(app_env):
    """Sem desinstalar: alvo já instalado vira `done` e o uuid permanece."""
    _make_profile_dir(OTHER, with_xpi=True)
    _write_policies(_base_policies())
    addons.install_silent(ADDON_ID, [OTHER])
    _install_proof(OTHER)  # Gecko registrou o uuid
    out = addons.remove_policy_entry(ADDON_ID)
    assert out["done"] == [OTHER] and out["cancelled"] == []
    assert addons.get_state(OTHER, ADDON_ID)["state"] == "installed"
    assert addons.installed_uuid(OTHER, ADDON_ID) is not None


def test_remove_policy_entry_foreign_untouched(app_env):
    """Entrada que não registramos (fora do manager) é preservada."""
    base = _base_policies()
    base["policies"]["ExtensionSettings"][ADDON_ID] = {
        "installation_mode": "normal_installed",
    }
    _write_policies(base)
    out = addons.remove_policy_entry(ADDON_ID)
    assert out["policy_removed"] is False
    loaded = json.loads(_policy_path().read_text())
    assert ADDON_ID in loaded["policies"]["ExtensionSettings"]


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


def test_install_modes_allowed_while_profile_in_use(app_env, monkeypatch):
    """Instalar pelo Gecko (diálogo/policy) não exige PWA fechado."""
    _make_profile_dir(OTHER, with_xpi=True)
    _write_policies({"policies": {}})
    monkeypatch.setattr(profiles_io, "is_profile_in_use", lambda *a, **k: True)
    monkeypatch.setattr(addons, "_launch_site", lambda sid, url: "launch")
    monkeypatch.setattr(
        addons,
        "_site_of_profile",
        lambda pid: ("01SITE", {"config": {"start_url": "https://x/"}}),
    )

    out = addons.launch_dialog_install(OTHER, ADDON_ID)
    assert out["profile_id"] == OTHER and out["via"] == "launch"
    policy_state = addons.install_silent(ADDON_ID, [OTHER])
    assert policy_state["policy"] == "added"
    assert OTHER in policy_state["targets"]
    # escrita direta no perfil continua exigindo fechado
    with pytest.raises(addons.AddonError, match="is in use"):
        addons.guard_profile(OTHER)
