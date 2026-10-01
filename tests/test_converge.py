"""Convergência do apply: geração, aborto cooperativo e rodadas.

Cobre `docs/fix-reconciliate-trigger.md`: mutações bumpam uma geração
durável, `converge_state` repete até estado estável (sem mutação durante
uma rodada), o finish é consciente de geração (sem falso "concluído", sem
bandeira esquecida) e os loops de cripto abortam entre perfis.
"""
from db_helpers import add_persona, add_site, assign, init_db

from pwm import profiles_io
from pwm.db import get_connection
from pwm.effective import (
    apply_generation,
    apply_progress,
    apply_state,
    converge_state,
    last_apply,
    reconcile_pending,
    set_reconcile_pending,
)
from pwm.vault import derive_vault_key

KEY = derive_vault_key(b"pw")


def _set_profile_id(app_id: str, pid: str) -> None:
    with get_connection() as conn:
        conn.execute(
            "UPDATE sites SET profile_id = ? WHERE app_id = ?", (pid, app_id)
        )


def _mk_profile(pid: str) -> None:
    d = profiles_io.profile_path(pid)
    d.mkdir(parents=True)
    (d / "user.js").write_text('pref("x", 1);\n')


def _site(app_id: str, pid: str, name: str, persona: str) -> None:
    add_site(app_id, name=name)
    assign(persona, app_id)
    _set_profile_id(app_id, pid)
    _mk_profile(pid)


# ------------------------------------------------------------------ geração


def test_set_reconcile_pending_bumps_generation(app_env):
    init_db()
    g0 = apply_generation()

    set_reconcile_pending(False)
    assert apply_generation() == g0  # limpar não bumpa

    set_reconcile_pending(True)
    assert apply_generation() == g0 + 1
    set_reconcile_pending(True)
    assert apply_generation() == g0 + 2

    set_reconcile_pending(False)
    assert apply_generation() == g0 + 2  # monotônico


# ------------------------------------------------------------------ convergência


def test_converge_two_rounds_and_merged_report(app_env):
    """Mutação no meio da rodada 1 -> 2 rodadas, last_apply mesclado."""
    init_db()
    add_persona("off", enabled=False)
    _site("app.one", "P1", "App Um", "off")
    add_persona("on", enabled=True)
    _site("app.two", "P2", "App Dois", "on")

    mutated = False
    replans: list[dict] = []

    def cb(done, total, msg, extra=None):
        nonlocal mutated
        if not mutated and extra and extra.get("action") == "encrypt":
            mutated = True
            # mutação real no meio da rodada: desativa a persona "on"
            with get_connection() as conn:
                conn.execute("UPDATE personas SET enabled = 0 WHERE id = 'on'")
            set_reconcile_pending(True)  # flag + geração (todo toggle faz isso)
        if extra and extra.get("action") == "replan":
            replans.append(extra)

    report = converge_state(KEY, False, cb)

    assert mutated, "o hook de mutação não disparou"
    assert report.rounds == 2, "rodada extra ou de menos"
    assert replans == [{"action": "replan", "iter": 2}]
    # P1 cifrado na rodada 1; P2 (agora inativo) na rodada 2
    assert set(report.locked) == {"P1", "P2"}
    assert profiles_io.archive_path("P1").exists()
    assert profiles_io.archive_path("P2").exists()
    # estado estável: bandeira limpa e marcador encerrado
    assert reconcile_pending() is False
    marker = apply_progress()
    assert marker is not None and marker["running"] is False
    # last_apply = relatório MESCLADO (a rodada 2 sozinha teria locked=1)
    last = last_apply()
    assert last is not None and last["ok"] is True
    assert last["locked"] == 2


def test_single_pass_finish_keeps_marker_and_flag(app_env):
    """apply_state direto (retry/sync): finish gen-aware não finge término."""
    init_db()
    add_persona("off", enabled=False)
    _site("app.one", "P1", "App Um", "off")

    mutated = False

    def cb(done, total, msg, extra=None):
        nonlocal mutated
        if not mutated and extra and extra.get("action") == "encrypt":
            mutated = True
            set_reconcile_pending(True)

    apply_state(vault_key=KEY, progress_cb=cb)

    assert mutated
    assert reconcile_pending() is True  # bandeira da mutação não é esquecida
    marker = apply_progress()
    assert marker is not None and marker["running"] is True  # sem falso "concluído"


def test_cooperative_abort_between_profiles(app_env):
    """Mutação no 1º perfil: a rodada 1 não começa os perfis restantes."""
    init_db()
    add_persona("off", enabled=False)
    _site("app.one", "P1", "Um", "off")
    _site("app.two", "P2", "Dois", "off")
    _site("app.three", "P3", "Três", "off")

    seq: list[tuple[str, str | int]] = []
    mutated = False

    def cb(done, total, msg, extra=None):
        nonlocal mutated
        if not extra:
            return
        if extra.get("action") == "replan":
            seq.append(("replan", extra["iter"]))
        elif extra.get("action") == "encrypt":
            seq.append(("encrypt", extra["profile_id"]))
            if not mutated:
                mutated = True
                set_reconcile_pending(True)

    report = converge_state(KEY, False, cb)

    # Rodada 1 foi abortada após o 1º perfil (não cifra P2/P3 numa direção
    # que já virou); o replan marca a fronteira entre as rodadas.
    first_replan = next(i for i, e in enumerate(seq) if e[0] == "replan")
    assert seq[:first_replan] == [("encrypt", "P1")]

    # Convergência completa tudo na rodada 2
    assert report.rounds == 2
    assert set(report.locked) == {"P1", "P2", "P3"}
    for pid in ("P1", "P2", "P3"):
        assert profiles_io.archive_path(pid).exists()
    assert reconcile_pending() is False


# ------------------------------------------------------------------ rotas


async def test_sites_sync_bumps_generation(client, api_env):
    """Import/sync é mutação: bump + bandeira (mesmo com reconcile=false)."""
    init_db()
    from test_phase4_api import _auth

    await _auth(client)
    g0 = apply_generation()

    resp = await client.post("/api/sites/sync?reconcile=false")

    assert resp.status_code == 200, resp.text
    assert apply_generation() > g0, "sync não bumpou a geração"
    assert reconcile_pending() is True
