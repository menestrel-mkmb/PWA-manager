"""Aba "Resultante" + progresso durável (docs/uxui-enhance-loading-state.md).

Cobre `effective_view()` (sites/pendências/resumo), o marcador
`apply_progress`/`last_apply` no `runtime_state` e os contratos novos das
rotas: install-mode rápido, `/status` com marcador, SSE com identidade de
perfil e toggle de persona sem apply inline.
"""
import pytest
from db_helpers import InUse, add_persona, add_site, assign, init_db
from test_phase4_api import _auth

from pwm import profiles_io
from pwm.db import get_connection, set_runtime_state
from pwm.effective import (
    apply_progress,
    apply_state,
    effective_view,
    last_apply,
    reconcile_pending,
)
from pwm.session import lock_profile
from pwm.vault import derive_vault_key

KEY = b"\x02" * 32


def _set_profile_id(app_id: str, pid: str) -> None:
    with get_connection() as conn:
        conn.execute(
            "UPDATE sites SET profile_id = ? WHERE app_id = ?", (pid, app_id)
        )


# ------------------------------------------------------------------
# effective_view(): sites + pendências + resumo
# ------------------------------------------------------------------


def test_view_active_decrypted_site(app_env):
    init_db()
    add_persona("p", enabled=True)
    add_site("app.one", name="App Um")
    assign("p", "app.one")
    _set_profile_id("app.one", "P1")
    d = profiles_io.profile_path("P1")
    d.mkdir(parents=True)
    (d / "user.js").write_text("x")

    view = effective_view()

    row = next(s for s in view["sites"] if s["app_id"] == "app.one")
    assert row["active"] is True
    assert row["profile_state"] == "decrypted"
    assert row["personas"] == ["P"]
    assert row["orphan"] is False
    assert row["name"] == "App Um"
    assert view["pending_encrypt"] == []
    assert view["pending_decrypt"] == []
    assert view["summary"]["active"] == 1
    assert view["summary"]["decrypted"] == 1


def test_view_inactive_profile_pending_encrypt(app_env):
    init_db()
    add_persona("p", enabled=False)
    add_site("app.one", name="App Um")
    assign("p", "app.one")
    _set_profile_id("app.one", "P1")
    d = profiles_io.profile_path("P1")
    d.mkdir(parents=True)
    (d / "user.js").write_text("x")

    view = effective_view()

    row = next(s for s in view["sites"] if s["app_id"] == "app.one")
    assert row["active"] is False
    assert len(view["pending_encrypt"]) == 1
    pend = view["pending_encrypt"][0]
    assert pend["profile_id"] == "P1"
    assert pend["label"] == "App Um"  # nome humano, nunca ULID
    assert pend["in_use"] is False
    assert view["summary"]["pending_encrypt"] == 1
    assert view["summary"]["inactive"] == 1


def test_view_active_encrypted_profile_pending_decrypt(app_env):
    init_db()
    add_persona("p", enabled=True)
    add_site("app.one", name="App Um")
    assign("p", "app.one")
    _set_profile_id("app.one", "P1")
    d = profiles_io.profile_path("P1")
    d.mkdir(parents=True)
    (d / "user.js").write_text("x")
    lock_profile("P1", derive_vault_key(b"pw"), force=True)
    assert not d.exists()

    view = effective_view()

    row = next(s for s in view["sites"] if s["app_id"] == "app.one")
    assert row["profile_state"] == "encrypted"
    assert len(view["pending_decrypt"]) == 1
    assert view["pending_decrypt"][0]["profile_id"] == "P1"
    assert view["pending_decrypt"][0]["label"] == "App Um"
    assert view["summary"]["pending_decrypt"] == 1
    assert view["summary"]["encrypted"] == 1


def _seed_site(app_id: str, name: str) -> str:
    """Site + profile dir de verdade; devolve o profile_id."""
    add_site(app_id, name=name)
    pid = f"profile-{app_id}"
    d = profiles_io.profile_path(pid)
    d.mkdir(parents=True)
    (d / "user.js").write_text("x")
    return pid


def test_view_sites_and_pending_encrypt_sorted_az(app_env):
    """A→Z por nome nos sites e nos pendentes de cripto
    (docs/refactor-async-life-cycles.md, §1.2)."""
    init_db()
    add_persona("off", enabled=False)
    for app_id, name in [
        ("app.zebra", "Zebra"),
        ("app.apple", "Apple"),
        ("app.mango", "Mango"),
        ("app.banana", "Banana"),
    ]:
        _seed_site(app_id, name)
        assign("off", app_id)

    view = effective_view()

    assert [s["name"] for s in view["sites"]] == ["Apple", "Banana", "Mango", "Zebra"]
    assert [p["label"] for p in view["pending_encrypt"]] == [
        "Apple", "Banana", "Mango", "Zebra",
    ]


def test_view_pending_decrypt_sorted_az(app_env):
    """Grupos cripto/descripto separados; A→Z dentro do grupo de descripto."""
    init_db()
    add_persona("on", enabled=True)
    key = derive_vault_key(b"pw")
    for app_id, name in [("app.zulu", "Zulu"), ("app.apple", "Apple")]:
        pid = _seed_site(app_id, name)
        assign("on", app_id)
        lock_profile(pid, key, force=True)
        assert not profiles_io.profile_path(pid).exists()

    view = effective_view()

    assert [p["label"] for p in view["pending_decrypt"]] == ["Apple", "Zulu"]
    assert view["pending_encrypt"] == []


def test_view_orphan_only_in_all_bucket(app_env):
    """Órfão (só balde `all`) é ativo quando `all` está habilitada."""
    init_db()
    add_persona("all", enabled=True)
    add_site("app.one", name="Órfão")
    assign("all", "app.one")
    _set_profile_id("app.one", "P1")
    profiles_io.profile_path("P1").mkdir(parents=True)

    view = effective_view()

    row = next(s for s in view["sites"] if s["app_id"] == "app.one")
    assert row["orphan"] is True
    assert row["personas"] == []
    assert row["active"] is True


def test_view_orphan_inactive_when_all_disabled(app_env):
    init_db()
    add_persona("all", enabled=False)
    add_site("app.one", name="Órfão")
    assign("all", "app.one")
    _set_profile_id("app.one", "P1")

    view = effective_view()

    row = next(s for s in view["sites"] if s["app_id"] == "app.one")
    assert row["orphan"] is True
    assert row["active"] is False
    assert view["summary"]["inactive"] == 1


def test_view_summary_counts_sites_vs_unique_profiles(app_env):
    """Resolve o "77 dos 90": sites, profiles únicos e estado FS num relance."""
    init_db()
    add_persona("p", enabled=True)
    add_site("app.one", name="Um")
    add_site("app.two", name="Dois")
    assign("p", "app.one")
    assign("p", "app.two")
    _set_profile_id("app.one", "P1")
    _set_profile_id("app.two", "P1")  # dois sites, UM profile
    profiles_io.profile_path("P1").mkdir(parents=True)
    add_site("app.three", name="Três")  # profile default sem dir/aes
    _set_profile_id("app.three", "P2")

    view = effective_view()
    s = view["summary"]

    assert s["sites_total"] == 3
    assert s["profiles_unicos"] == 2
    assert s["decrypted"] == 1
    assert s["missing"] == 1
    assert s["active"] == 2  # os dois da persona `p`; órfão sem `all` fica fora


def test_view_in_use_conflict_marked(app_env):
    init_db()
    add_persona("p", enabled=False)
    add_site("app.one", name="App Um")
    assign("p", "app.one")
    _set_profile_id("app.one", "P1")
    d = profiles_io.profile_path("P1")
    d.mkdir(parents=True)
    (d / "user.js").write_text("x")

    with InUse(d):
        apply_state(vault_key=derive_vault_key(b"pw"))  # vira pendência
        view = effective_view()

    pend = view["pending_encrypt"][0]
    assert pend["in_use"] is True
    assert pend["reason"] == "in_use"
    assert view["summary"]["conflicts"] == 1


def test_view_install_mode_flag_and_override(app_env):
    init_db()
    add_persona("p", enabled=False)
    add_site("app.one")
    assign("p", "app.one")
    _set_profile_id("app.one", "P1")
    profiles_io.profile_path("P1").mkdir(parents=True)
    set_runtime_state("install_mode", {"enabled": True})
    try:
        view = effective_view()
    finally:
        set_runtime_state("install_mode", {"enabled": False})

    assert view["install_mode"] is True
    assert view["sites"][0]["active"] is True  # override: tudo ativo
    assert view["pending_encrypt"] == []


# ------------------------------------------------------------------
# Marcador durável: apply_progress / last_apply / reconcile
# ------------------------------------------------------------------


def test_apply_marker_lifecycle_on_success(app_env):
    init_db()
    add_persona("p", enabled=False)
    add_site("app.one", name="App Um")
    assign("p", "app.one")
    _set_profile_id("app.one", "P1")
    d = profiles_io.profile_path("P1")
    d.mkdir(parents=True)
    (d / "user.js").write_text("x")

    seen_running: list[dict] = []

    def cb(done, total, msg, extra=None):
        seen_running.append(apply_progress() or {})

    report = apply_state(vault_key=derive_vault_key(b"pw"), progress_cb=cb)

    # Durante a execução o marcador está vivo e coerente
    assert seen_running and all(m.get("running") is True for m in seen_running)
    assert all(m.get("total") == len(seen_running) for m in seen_running)

    marker = apply_progress()
    assert marker is not None and marker["running"] is False

    last = last_apply()
    assert last is not None and last["ok"] is True
    assert last["locked"] == len(report.locked) == 1
    assert last["failed"] == []
    assert reconcile_pending() is False  # convergiu -> sem banner


def test_apply_marker_on_failure_keeps_reconcile_pending(app_env):
    init_db()
    add_persona("p", enabled=False)
    add_site("app.one")
    assign("p", "app.one")
    _set_profile_id("app.one", "P1")
    profiles_io.profile_path("P1").mkdir(parents=True)

    def boom(done, total, msg, extra=None):
        raise RuntimeError("progresso explode")

    with pytest.raises(RuntimeError, match="progresso explode"):
        apply_state(vault_key=derive_vault_key(b"pw"), progress_cb=boom)

    marker = apply_progress()
    assert marker is not None and marker["running"] is False  # finally limpa
    last = last_apply()
    assert last is not None and last["ok"] is False
    assert reconcile_pending() is True  # banner de recuperação aparece


# ------------------------------------------------------------------
# Contratos de rota
# ------------------------------------------------------------------


async def test_install_mode_post_is_fast_and_does_not_apply_inline(client, api_env):
    """POST não cifra nada (era o bug do POST que sumia por minutos)."""
    init_db()
    add_persona("p", enabled=False)
    add_site("app.one", name="App Um")
    assign("p", "app.one")
    _set_profile_id("app.one", "P1")
    d = profiles_io.profile_path("P1")
    d.mkdir(parents=True)
    (d / "user.js").write_text("x")


    await _auth(client)
    resp = await client.post("/api/settings/install-mode", json={"enabled": False})

    assert resp.status_code == 200
    body = resp.json()
    assert body["enabled"] is False
    assert body["reconcile_pending"] is True
    assert "locked" not in body  # apply inline removido
    assert d.is_dir()  # perfil intacto: apply fica para /actions/apply


async def test_status_exposes_apply_marker_and_last_apply(client, api_env):
    init_db()


    await _auth(client)
    body = (await client.get("/api/status")).json()

    assert "apply" in body
    assert "last_apply" in body


async def test_status_localizes_durable_apply_progress(client, api_env):
    init_db()
    await _auth(client)

    set_runtime_state(
        "apply_progress",
        {
            "running": True,
            "current": 1,
            "total": 3,
            "message": "Criptografando Trabalho...",
        },
    )
    en = (
        await client.get(
            "/api/status", headers={"Accept-Language": "en-US"}
        )
    ).json()
    assert en["apply"]["message"] == "Encrypting Trabalho..."

    pt = (
        await client.get(
            "/api/status", headers={"Accept-Language": "pt-BR"}
        )
    ).json()
    assert pt["apply"]["message"] == "Criptografando Trabalho..."

    set_runtime_state(
        "apply_progress",
        {"running": True, "message": "Iniciando reconciliação..."},
    )
    en = (
        await client.get(
            "/api/status", headers={"Accept-Language": "en-US"}
        )
    ).json()
    assert en["apply"]["message"] == "Starting reconciliation..."

    set_runtime_state(
        "apply_progress",
        {"running": True, "message": "Mudanças detectadas — replanejando..."},
    )
    en = (
        await client.get(
            "/api/status", headers={"Accept-Language": "en-US"}
        )
    ).json()
    assert en["apply"]["message"] == "Changes detected — replanning..."

    set_runtime_state(
        "apply_progress",
        {"running": True, "message": "custom progress"},
    )
    en = (
        await client.get(
            "/api/status", headers={"Accept-Language": "en-US"}
        )
    ).json()
    assert en["apply"]["message"] == "custom progress"


async def test_apply_sse_progress_carries_profile_identity(client, api_env):
    """Progresso estruturado: profile_id/action/label no payload do SSE."""
    init_db()
    add_persona("p", enabled=False)
    add_site("app.one", name="App Um")
    assign("p", "app.one")
    _set_profile_id("app.one", "P1")
    d = profiles_io.profile_path("P1")
    d.mkdir(parents=True)
    (d / "user.js").write_text("x")


    await _auth(client)
    resp = await client.post("/api/actions/apply")

    assert resp.status_code == 200, resp.text
    assert "event: progress" in resp.text
    assert '"profile_id": "P1"' in resp.text
    assert '"action": "encrypt"' in resp.text
    assert "Criptografando App Um" in resp.text  # label humano na mensagem

    status = (await client.get("/api/status")).json()
    assert status["apply"]["running"] is False
    assert status["last_apply"]["ok"] is True
    assert status["reconcile_pending"] is False


async def test_persona_toggle_flags_reconcile_without_inline_apply(client, api_env):
    init_db()
    add_persona("p", enabled=True)
    add_site("app.one", name="App Um")
    assign("p", "app.one")
    _set_profile_id("app.one", "P1")
    d = profiles_io.profile_path("P1")
    d.mkdir(parents=True)
    (d / "user.js").write_text("x")


    await _auth(client)
    resp = await client.post("/api/personas/p/toggle")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["reconcile_pending"] is True
    assert "locked" not in body  # apply inline removido (decisão 3)
    assert d.is_dir()  # nada cifrado no POST
