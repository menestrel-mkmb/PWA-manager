"""Guardas de pendências (decisão D4, Fase 8/F8-D2): app em uso adia SÓ a
criptografia; o menu é ocultado imediatamente. Pendências levam nome humano
(F8-D3) e são retomáveis via retry."""
from db_helpers import InUse, add_persona, add_site, assign, init_db

from pwm import profiles_io
from pwm.db import get_connection
from pwm.effective import (
    _get_raw_pending,
    apply_state,
    clear_pending,
    get_pending,
    retry_pending,
)
from pwm.vault import derive_vault_key


def _setup(app_env, pid="P1", enabled=False, app_id="app.one"):
    init_db()
    add_persona("p", enabled=enabled)
    add_site(app_id, name="App Um")
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id = ? WHERE app_id = ?", (pid, app_id))
    assign("p", app_id)
    d = profiles_io.profile_path(pid)
    d.mkdir(parents=True)
    (d / "user.js").write_text('pref("x", 1);\n')
    (d / "cookies.sqlite").write_bytes(b"cookie-data")
    return d


def test_apply_state_locks_inactive_profile(app_env):
    _setup(app_env, enabled=False)
    key = derive_vault_key(b"pw")

    report = apply_state(vault_key=key)

    assert "P1" in report.locked
    assert profiles_io.archive_path("P1").exists()
    d = profiles_io.profile_path("P1")
    assert d.is_dir() and not (d / "cookies.sqlite").exists()
    assert get_pending() == []


def test_apply_state_unlocks_reactivated_profile(app_env):
    d = _setup(app_env, enabled=True)
    key = derive_vault_key(b"pw")
    # Simula profile previamente criptografado
    from pwm.session import lock_profile
    lock_profile("P1", key, force=True)
    assert d.is_dir() and not (d / "cookies.sqlite").exists()

    report = apply_state(vault_key=key)

    assert "P1" in report.unlocked
    assert profiles_io.profile_path("P1").is_dir()


def test_in_use_profile_pending_but_menu_hidden(app_env):
    d = _setup(app_env, enabled=False)
    from pwm.desktop import APPS_DIR
    (APPS_DIR / "app.one.desktop").write_text("[Desktop Entry]\n")
    key = derive_vault_key(b"pw")

    with InUse(d):
        report = apply_state(vault_key=key)

        assert report.locked == []
        assert [p["id"] for p in report.pending] == ["P1"]
        assert d.exists()  # não criptografou
        # Decisão D4 (F8-D2): oculta o menu MESMO com app aberto
        assert report.hidden == ["app.one"]
        assert not (APPS_DIR / "app.one.desktop").exists()
        assert (APPS_DIR / "app.one.deskcrypt").exists()
        pending = get_pending()
        assert pending[0]["id"] == "P1"
        assert pending[0]["reason"] == "in_use"


def test_pending_carries_human_label(app_env):
    """F8-D3: pendência expõe nome do PWA, não o ULID da pasta."""
    d = _setup(app_env, enabled=False)
    key = derive_vault_key(b"pw")

    with InUse(d):
        apply_state(vault_key=key)

    pending = get_pending()
    assert pending[0]["label"] == "App Um"
    assert pending[0]["apps"] == [{"app_id": "app.one", "name": "App Um"}]
    assert pending[0]["profile_id"] == "P1"


def test_get_pending_sorted_az_by_label(app_env):
    """A→Z por rótulo humano (docs/refactor-async-life-cycles.md, §1.2)."""
    init_db()
    add_persona("p", enabled=False)
    add_site("app.zulu", name="Zulu App")
    add_site("app.alpha", name="Alpha App")
    assign("p", "app.zulu")
    assign("p", "app.alpha")
    dirs = []
    for app_id in ("app.zulu", "app.alpha"):
        d = profiles_io.profile_path(f"profile-{app_id}")
        d.mkdir(parents=True)
        (d / "user.js").write_text('pref("x", 1);\n')
        dirs.append(d)
    key = derive_vault_key(b"pw")

    with InUse(dirs[0]), InUse(dirs[1]):
        report = apply_state(vault_key=key)

    assert len(report.pending) == 2
    assert [p["label"] for p in get_pending()] == ["Alpha App", "Zulu App"]


def test_retry_after_app_closed_locks(app_env):
    d = _setup(app_env, enabled=False)
    from pwm.desktop import APPS_DIR
    (APPS_DIR / "app.one.desktop").write_text("[Desktop Entry]\n")
    key = derive_vault_key(b"pw")

    with InUse(d):
        report = apply_state(vault_key=key)  # vira pending; menu já oculto
        assert report.pending and report.hidden == ["app.one"]
        assert get_pending()

    report = retry_pending(key)  # usuário fechou o app

    assert "P1" in report.locked
    assert get_pending() == []
    assert (APPS_DIR / "app.one.deskcrypt").exists()
    assert not (APPS_DIR / "app.one.desktop").exists()


def test_pending_persists_across_calls(app_env):
    d = _setup(app_env, enabled=False)
    key = derive_vault_key(b"pw")

    with InUse(d):
        apply_state(vault_key=key)
        first = get_pending()
        second = get_pending()

    assert first == second
    assert len(first) == 1


def test_force_locks_even_in_use(app_env):
    d = _setup(app_env, enabled=False)
    key = derive_vault_key(b"pw")

    with InUse(d):
        report = apply_state(vault_key=key, force=True)

    assert "P1" in report.locked
    assert d.is_dir() and not (d / "cookies.sqlite").exists()
    assert get_pending() == []


def test_clear_pending(app_env):
    d = _setup(app_env, enabled=False)
    with InUse(d):
        apply_state(vault_key=derive_vault_key(b"pw"))
    assert get_pending()

    clear_pending()

    assert get_pending() == []


def test_install_mode_does_not_lock(app_env):
    _setup(app_env, enabled=False)
    from pwm.db import set_runtime_state
    set_runtime_state("install_mode", {"enabled": True})
    try:
        report = apply_state(vault_key=derive_vault_key(b"pw"))
        assert report.locked == []
        assert profiles_io.profile_path("P1").is_dir()
    finally:
        set_runtime_state("install_mode", {"enabled": False})


# ------------------------------------------------------------------ Fase 7: lock_all


def test_lock_all_encrypts_real_profiles_and_hides_menu(app_env):
    """Encerrar sessão: todos os profiles reais viram .aes e o menu é oculto."""
    from pwm.desktop import APPS_DIR
    from pwm.effective import lock_all

    _setup(app_env, enabled=True, app_id="01ABC")
    (APPS_DIR / "FFPWA-01ABC.desktop").write_text("[Desktop Entry]\n")

    results = lock_all(derive_vault_key(b"pw"))

    assert "P1" in results["encrypted"]
    assert profiles_io.archive_path("P1").exists()
    d = profiles_io.profile_path("P1")
    assert d.is_dir() and not (d / "cookies.sqlite").exists()
    assert (APPS_DIR / "FFPWA-01ABC.deskcrypt").exists()
    assert not (APPS_DIR / "FFPWA-01ABC.desktop").exists()


def test_lock_all_marks_in_use_as_skipped_pending_and_hides_menu(app_env):
    from pwm.desktop import APPS_DIR
    from pwm.effective import get_pending, lock_all

    d = _setup(app_env, enabled=True, app_id="01ABC")
    (APPS_DIR / "FFPWA-01ABC.desktop").write_text("[Desktop Entry]\n")

    with InUse(d):
        results = lock_all(derive_vault_key(b"pw"))

    assert results["encrypted"] == []
    assert results["skipped"][0]["reason"] == "in_use"
    # F10-D6: perfil ATIVO não vira pendência visível (será descriptografado no
    # próximo unlock); o adiamento ainda é registrado no estado bruto.
    assert [i["id"] for i in _get_raw_pending()] == ["P1"]
    assert get_pending() == []  # leitura poda o perfil ativo
    assert _get_raw_pending() == []
    # D4: menu oculto mesmo com app aberto
    assert not (APPS_DIR / "FFPWA-01ABC.desktop").exists()
    assert (APPS_DIR / "FFPWA-01ABC.deskcrypt").exists()


async def test_toggle_persona_republica_live_config(client, api_env):
    """F8-D5: toggle pela UI publica o config vivo → sem config_drift no login."""
    import base64
    import json

    from pwm import config
    from pwm.merge import generate_config

    init_db()
    add_persona("p", enabled=True)
    add_site("app.one", name="App Um")
    assign("p", "app.one")
    config.LIVE_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    config.LIVE_CONFIG_PATH.write_text('{"stale": true}\n')

    await client.post("/api/auth/login", json={"password": "testpw"})
    await client.post(
        "/api/auth/unlock",
        json={"aes_key_b64": base64.b64encode(b"\x02" * 32).decode()},
    )

    resp = await client.post("/api/personas/p/toggle")
    assert resp.status_code == 200, resp.text

    assert json.loads(config.LIVE_CONFIG_PATH.read_text()) == generate_config()


def test_lock_all_force_locks_in_use(app_env):
    from pwm.effective import lock_all

    d = _setup(app_env, enabled=True, app_id="01ABC")

    with InUse(d):
        results = lock_all(derive_vault_key(b"pw"), force=True)

    assert "P1" in results["encrypted"]
    assert d.is_dir() and not (d / "cookies.sqlite").exists()


# ------------------------------------------------------------------ Fase 9: F1


def test_get_pending_backfills_human_label_for_legacy_item(app_env):
    """F9-D5: item legado (sem label/apps) resolve o nome humano do DB."""
    from pwm.db import set_runtime_state

    _setup(app_env, enabled=False)
    set_runtime_state("pending_lock", {"items": [
        {"kind": "profile", "id": "P1", "app_id": None, "reason": "in_use",
         "since": "2026-01-01T00:00:00+00:00"},
    ]})

    pending = get_pending()

    assert pending[0]["label"] == "App Um"
    assert pending[0]["apps"] == [{"app_id": "app.one", "name": "App Um"}]
    assert pending[0]["profile_id"] == "P1"
    assert pending[0]["in_use"] is False


def test_get_pending_annotates_in_use(app_env):
    """F9-D5: `in_use` é sempre recalculado (em uso -> obsoleto)."""
    d = _setup(app_env, enabled=False)
    key = derive_vault_key(b"pw")

    with InUse(d):
        apply_state(vault_key=key)
        assert get_pending()[0]["in_use"] is True

    assert get_pending()[0]["in_use"] is False


# ------------------------------------------------------------------ Fase 9: F4


async def test_close_endpoint_terminates_and_retries(client, api_env, monkeypatch):
    """F9-D6: /actions/close encerra o PWA e reaplica o lock."""
    import base64

    from pwm import profiles_io

    init_db()
    add_persona("p", enabled=False)
    add_site("app.one", name="App Um")
    assign("p", "app.one")
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id = 'P1' WHERE app_id = 'app.one'")
    d = profiles_io.profile_path("P1")
    d.mkdir(parents=True)
    (d / "user.js").write_text('pref("x", 1);\n')
    (d / "cookies.sqlite").write_bytes(b"cookie-data")

    key = b"\x02" * 32
    with InUse(d):
        apply_state(vault_key=key)
    assert get_pending()

    await client.post("/api/auth/login", json={"password": "testpw"})
    await client.post(
        "/api/auth/unlock",
        json={"aes_key_b64": base64.b64encode(key).decode()},
    )

    called = {}

    def fake_terminate(pid, force=False, timeout=3.0):
        called["pid"] = pid
        called["force"] = force
        return {"pids": [999], "closed": True, "forced": False}

    monkeypatch.setattr(profiles_io, "terminate_profile", fake_terminate)

    resp = await client.post("/api/actions/close", json={"app_id": "app.one"})
    body = resp.json()

    assert resp.status_code == 200, resp.text
    assert called == {"pid": "P1", "force": False}
    assert "P1" in body["locked"]
    assert d.is_dir() and not (d / "cookies.sqlite").exists()


# ------------------------------------------------------------------ Fase 10


def test_lock_refuses_to_overwrite_existing_archive(app_env):
    """F10-D1: dir + .aes coexistindo -> conflict, nunca sobrescreve."""
    from pwm.crypto import encrypt_profile

    d = _setup(app_env, enabled=False)
    key = derive_vault_key(b"pw")
    aes = profiles_io.archive_path("P1")
    aes.parent.mkdir(parents=True, exist_ok=True)
    # `.aes` legítimo cifrado com a MESMA chave da sessão: a prova de abertura
    # (docs/fix-vault-key-mismatch.md §3.2) passa e o que se testa aqui é o
    # "nunca sobrescreve".
    encrypt_profile(b"ORIGINAL", key, aes)
    original = aes.read_bytes()

    report = apply_state(vault_key=key)

    assert report.locked == []
    assert aes.read_bytes() == original
    assert d.exists()
    assert any(p["id"] == "P1" and p["reason"] == "archive_exists"
               for p in report.pending)


def test_lock_force_does_not_overwrite_existing_archive(app_env):
    from pwm.crypto import encrypt_profile

    d = _setup(app_env, enabled=False)
    key = derive_vault_key(b"pw")
    aes = profiles_io.archive_path("P1")
    aes.parent.mkdir(parents=True, exist_ok=True)
    encrypt_profile(b"ORIGINAL", key, aes)
    original = aes.read_bytes()

    report = apply_state(vault_key=key, force=True)

    assert report.locked == []
    assert aes.read_bytes() == original
    assert any(p["id"] == "P1" and p["reason"] == "archive_exists"
               for p in report.pending)
    assert (d / "cookies.sqlite").exists()


def test_get_pending_drops_active_profiles(app_env):
    """F10-D6: perfil ativo nunca é pendência; some do estado persistido."""
    d = _setup(app_env, enabled=False)
    key = derive_vault_key(b"pw")

    with InUse(d):
        apply_state(vault_key=key)
    assert get_pending()  # P1 inativo -> pendência legítima

    with get_connection() as conn:
        conn.execute("UPDATE personas SET enabled = 1 WHERE id = 'p'")

    assert get_pending() == []
    assert _get_raw_pending() == []


def test_apply_state_progress_callback(app_env):
    """F10-D7: progresso monotônico com total correto + `extra` estruturado."""
    _setup(app_env, enabled=False)
    events: list[tuple[int, int, str, dict | None]] = []

    apply_state(
        vault_key=derive_vault_key(b"pw"),
        progress_cb=lambda done, total, msg, extra=None: events.append(
            (done, total, msg, extra)
        ),
    )

    assert events
    assert [e[0] for e in events] == list(range(len(events)))
    assert all(total == len(events) for _, total, _, _ in events)
    # extra identifica perfil/ação com nome humano (Atividade sem ULID)
    assert all(e[3] is not None for e in events)
    assert all(e[3]["action"] in ("encrypt", "decrypt") for e in events)
    assert all(e[3]["profile_id"] and e[3]["label"] for e in events)