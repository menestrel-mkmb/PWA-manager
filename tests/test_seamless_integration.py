"""Fase 12: integração seamless de sites instalados fora do manager.

Incidente real (2026-09-24 21:54:52, data/pwm.log — "Catálogo atualizado:
2 suspensos, 2 profiles removidos"): Mercado Livre e hanime foram instalados
pelo runtime do firefoxpwa com o manager desligado. Nasceram sem persona,
ficaram inativos, tiveram a entrada suspensa no config.json do firefoxpwa e,
por não existirem no backup de 11/09, o sync os marcou como `stale_site`
("Site removido do Firefox PWA").

Modelo atual: "sem persona" é visão derivada sempre ativa (sem linha/`all`
nem `temp-new` no DB). Suspensão do catálogo é reversível; remoção externa
sai do DB com evento de histórico (reinstalável); o que ainda tem launcher
não é removido.
"""
import base64
import json

from db_helpers import add_persona, add_site, assign, init_db

from pwm.db import get_connection

KEY_B64 = base64.b64encode(b"\x02" * 32).decode()


# ------------------------------------------------------------------ helpers


def _entry(app_id: str, name: str, url: str, profile: str | None = None) -> dict:
    return {
        "ulid": app_id,
        "profile": profile or f"P-{app_id}",
        "config": {
            "name": name,
            "description": None,
            "start_url": None,
            "icon_url": None,
            "document_url": url,
            "manifest_url": "data:application/manifest+json;base64,e30=",
            "categories": None,
            "keywords": None,
            "enabled_url_handlers": [],
            "enabled_protocol_handlers": [],
            "custom_protocol_handlers": [],
            "launch_on_login": False,
            "launch_on_browser": False,
        },
        "manifest": {"name": name, "start_url": url, "scope": url},
    }


def _profiles(entries: dict[str, dict]) -> dict:
    out = {}
    for app_id, entry in entries.items():
        pid = entry["profile"]
        out[pid] = {
            "ulid": pid,
            "name": entry["config"]["name"],
            "description": None,
            "sites": [app_id],
        }
    return out


def _write_fw(path, sites: dict[str, dict]) -> None:
    path.write_text(
        json.dumps(
            {"sites": sites, "profiles": _profiles(sites), "config": {},
             "arguments": [], "variables": {}},
            ensure_ascii=False,
        )
    )


def _fw_path(tmp_path, monkeypatch):
    path = tmp_path / "fw-config.json"
    monkeypatch.setenv("PWM_FIREFOX_CONFIG", str(path))
    return path


def _stale(sync) -> list[dict]:
    return [a for a in sync.anomalies if a["type"] == "stale_site"]


# ------------------------------------------------------------------ F12-D1/D3


def test_new_external_sites_are_integrated_not_stale(app_env, tmp_path, monkeypatch):
    """Site novo: casa na `all`, entra no complete JSON, ativo e não stale."""
    from adapter.routes.system import _import_sites_from_config
    from pwm import catalog
    from pwm.effective import apply_state, compute_effective_state, plan_actions
    from pwm.merge import generate_config
    from pwm.sync import run_sync

    init_db()
    add_persona("freela", enabled=True)
    add_site("known", name="Conhecido", url="https://known.example")
    assign("freela", "known")

    cfg_path = _fw_path(tmp_path, monkeypatch)
    _write_fw(cfg_path, {"known": _entry("known", "Conhecido", "https://known.example")})
    catalog.apply_catalog(set())  # snapshot do backup ANTES dos sites novos
    assert catalog.backup_path().exists()

    # usuário instala 2 sites com o manager DESLIGADO
    _write_fw(
        cfg_path,
        {
            "known": _entry("known", "Conhecido", "https://known.example"),
            "01M360X9J1SDDC2G9NQR02Y3MG": _entry(
                "01M360X9J1SDDC2G9NQR02Y3MG", "Mercado Livre",
                "https://www.mercadolivre.com.br/",
            ),
            "01M361157QYE953CSQD38NJ30A": _entry(
                "01M361157QYE953CSQD38NJ30A", "hanime", "https://hanime.tv/",
            ),
        },
    )

    result = _import_sites_from_config()

    assert result["imported"] == 2
    assert result["removed"] == 0
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT persona_id FROM persona_sites WHERE app_id = ?",
            ("01M360X9J1SDDC2G9NQR02Y3MG",),
        ).fetchall()
        ids = {r["id"] for r in conn.execute("SELECT id FROM personas").fetchall()}
    assert rows == []
    assert "all" not in ids and "temp-new" not in ids

    # snapshot das personas reais não inventa balde sintético
    complete = json.loads((app_env / "config.complete.json").read_text())
    assert "all" not in complete["personas"]
    assert "all" not in generate_config()["personas"]

    # F12-D3: ativos (não há plano de ocultar nem de cifrar)
    state = compute_effective_state()
    assert {"01M360X9J1SDDC2G9NQR02Y3MG", "01M361157QYE953CSQD38NJ30A"} <= set(
        state.active_sites
    )
    plan = plan_actions(state)
    assert plan.encrypt_profiles == []
    assert plan.hide_sites == []

    report = apply_state()
    assert report.locked == []
    assert report.hidden == []
    assert {"01M360X9J1SDDC2G9NQR02Y3MG", "01M361157QYE953CSQD38NJ30A"} <= set(
        catalog.load_catalog()["sites"]
    )

    assert _stale(run_sync()) == []


# ------------------------------------------------------------------ F12-D2


def test_unassigned_new_site_stays_active_without_temp_persona(
    app_env, tmp_path, monkeypatch
):
    """Sem persona: ativo por definição; nenhuma persona sintética é criada."""
    from adapter.routes.system import _import_sites_from_config
    from pwm.effective import compute_effective_state, plan_actions

    init_db()
    add_persona("all", name="All", enabled=False)  # linha legada ignorada

    cfg_path = _fw_path(tmp_path, monkeypatch)
    _write_fw(cfg_path, {"novo": _entry("novo", "Novo", "https://novo.example")})

    result = _import_sites_from_config()

    assert result["imported"] == 1
    with get_connection() as conn:
        assert conn.execute(
            "SELECT 1 FROM personas WHERE id = 'temp-new'"
        ).fetchone() is None
        assert conn.execute(
            "SELECT 1 FROM persona_sites WHERE app_id = 'novo'"
        ).fetchone() is None
    state = compute_effective_state()
    assert "novo" in state.active_sites
    assert plan_actions(state).encrypt_profiles == []


# ------------------------------------------------------------------ F12-D4a


def test_new_site_suspension_is_visible_and_reversible(app_env, tmp_path, monkeypatch):
    """Suspensão de site pós-backup entra no backup: não vira stale e volta."""
    from pwm import catalog
    from pwm.effective import compute_effective_state
    from pwm.sync import run_sync

    init_db()
    add_persona("trabalho", enabled=True)
    add_persona("outra", enabled=True)
    add_site("old", name="Velho", url="https://velho.example")
    assign("trabalho", "old")
    assign("outra", "old")  # "old" tem outro lar: segue ativo

    cfg_path = _fw_path(tmp_path, monkeypatch)
    _write_fw(cfg_path, {"old": _entry("old", "Velho", "https://velho.example")})
    catalog.apply_catalog(set())  # backup de 11/09: só "old"

    # site novo entra no catálogo (instalado fora) e recebe casa
    add_site("novo", name="Novo", url="https://novo.example")
    assign("trabalho", "novo")
    _write_fw(
        cfg_path,
        {
            "old": _entry("old", "Velho", "https://velho.example"),
            "novo": _entry("novo", "Novo", "https://novo.example"),
        },
    )

    # usuário desativa a persona -> "novo" inativo, "old" segue ativo
    with get_connection() as conn:
        conn.execute("UPDATE personas SET enabled = 0 WHERE id = 'trabalho'")

    state = compute_effective_state()
    assert state.inactive_sites == frozenset({"novo"})

    result = catalog.apply_catalog(state.inactive_sites)
    assert result["suspended"] == ["novo"]
    assert "novo" not in catalog.load_catalog()["sites"]

    # F12-D4a: o backup passou a conhecer a entrada suspensa
    assert "novo" in catalog.suspended_sites()
    assert _stale(run_sync()) == []

    # reativação devolve a entrada do backup byte-a-byte
    with get_connection() as conn:
        conn.execute("UPDATE personas SET enabled = 1 WHERE id = 'trabalho'")
    catalog.apply_catalog(compute_effective_state().inactive_sites)
    assert "novo" in catalog.load_catalog()["sites"]
    assert _stale(run_sync()) == []


# ------------------------------------------------------------------ F12-D4b/D5


def test_lost_entry_is_restored_when_launcher_remains(app_env, tmp_path, monkeypatch):
    """Entrada ativa perdida (caso do 24/09) é reconstruída do DB."""
    from pwm import catalog
    from pwm.sync import run_sync

    init_db()
    add_persona("trabalho", enabled=True)
    add_site("01ML", name="Mercado Livre", url="https://www.mercadolivre.com.br/")
    assign("trabalho", "01ML")

    cfg_path = _fw_path(tmp_path, monkeypatch)
    # config.json sem a entrada, mas o launcher do firefoxpwa continua lá
    _write_fw(cfg_path, {"outro": _entry("outro", "Outro", "https://outro.example")})
    from pwm.desktop import APPS_DIR

    (APPS_DIR / "FFPWA-01ML.desktop").write_text("[Desktop Entry]\n")

    result = catalog.apply_catalog(set())

    assert result["restored"] == ["01ML"]
    entry = catalog.load_catalog()["sites"]["01ML"]
    assert entry["config"]["document_url"] == "https://www.mercadolivre.com.br/"
    assert entry["config"]["manifest_url"].startswith(
        "data:application/manifest+json;base64,"
    )
    # manifest decodifica como JSON válido (formato que o firefoxpwa lê)
    manifest = json.loads(
        base64.b64decode(entry["config"]["manifest_url"].split(",", 1)[1])
    )
    assert manifest["start_url"] == "https://www.mercadolivre.com.br/"
    assert "01ML" in catalog.load_catalog()["profiles"][entry["profile"]]["sites"]

    assert _stale(run_sync()) == []


def test_site_removed_from_runtime_is_pruned_with_event(
    app_env, tmp_path, monkeypatch
):
    """Sumiu do runtime sem launcher: sai do DB e vira evento reinstalável."""
    from adapter.routes.system import _import_sites_from_config
    from pwm.runtime_sync import load_events

    init_db()
    add_site("sumiu", name="Sumiu", url="https://sumiu.example")

    _fw_path(tmp_path, monkeypatch)
    (tmp_path / "fw-config.json").write_text(
        json.dumps({"sites": {}, "profiles": {}, "config": {}})
    )

    result = _import_sites_from_config()

    assert result["removed"] == 1
    with get_connection() as conn:
        assert conn.execute(
            "SELECT 1 FROM sites WHERE app_id = 'sumiu'"
        ).fetchone() is None
    event = next(e for e in load_events() if e["app_id"] == "sumiu")
    assert event["kind"] == "removed"
    assert event["name"] == "Sumiu"
    assert event["url"] == "https://sumiu.example"


# ------------------------------------------------------------------ API


async def test_api_sites_flags_site_without_persona(client):
    from db_helpers import add_persona as _add
    from db_helpers import add_site as _add_site
    from db_helpers import assign as _assign
    from db_helpers import init_db as _init

    _init()
    _add("pa", name="Pessoal")
    _add_site("com-persona", name="Com", url="https://com.example")
    _assign("pa", "com-persona")
    _add_site("sem-persona", name="Sem", url="https://sem.example")

    await client.post("/api/auth/login", json={"password": "testpw"})
    await client.post(
        "/api/auth/unlock", json={"aes_key_b64": KEY_B64}
    )

    payload = (await client.get("/api/sites")).json()
    by_id = {s["app_id"]: s for s in payload}

    assert by_id["sem-persona"]["unassigned"] is True
    assert by_id["sem-persona"]["persona_count"] == 0
    assert by_id["sem-persona"]["persona_names"] == []
    assert by_id["com-persona"]["unassigned"] is False
    assert by_id["com-persona"]["persona_count"] == 1
    assert by_id["com-persona"]["persona_names"] == ["Pessoal"]


# ------------------------------------------------------------------ F12-D2 delete


async def test_delete_persona_unassigns_site_keeps_active_no_recovery(
    client, api_env, tmp_path, monkeypatch
):
    """Excluir persona não deixa anomalia; site vira "sem persona" ativo."""
    from test_phase4_api import _auth

    from adapter.routes.system import _import_sites_from_config
    from pwm import profiles_io
    from pwm.effective import set_reconcile_pending

    init_db()
    add_persona("qa", name="QA", enabled=True)
    add_site("novo", name="Novo", url="https://novo.example")
    assign("qa", "novo")
    cfg_path = _fw_path(tmp_path, monkeypatch)
    _write_fw(cfg_path, {"novo": _entry("novo", "Novo", "https://novo.example")})
    _import_sites_from_config()
    real_profile = profiles_io.profile_path("P-novo")
    real_profile.mkdir(parents=True)
    (real_profile / "cookies.sqlite").write_bytes(b"cookies")

    await _auth(client)
    set_reconcile_pending(False)
    resp = await client.post("/api/personas/qa/delete")

    assert resp.status_code == 200, resp.text
    assert resp.json()["reconcile_pending"] is True
    with get_connection() as conn:
        assert conn.execute(
            "SELECT 1 FROM persona_sites WHERE persona_id = 'qa'"
        ).fetchone() is None
    manifest = (await client.get("/api/recovery/manifest")).json()
    assert manifest["requires_auth"] is False
