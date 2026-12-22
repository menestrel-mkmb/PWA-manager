"""Guardas do estado efetivo (Fase 6, decisão D3): OU por site.

Regra: site ativo se QUALQUER persona habilitada o contém; `all` não conta;
a unidade criptográfica é o profile real (cai só quando todos os sites caem).
"""
from db_helpers import add_persona, add_site, assign, init_db

from pwm import profiles_io
from pwm.db import set_runtime_state
from pwm.effective import (
    apply_state,
    compute_effective_state,
    install_mode_active,
    lock_all,
    plan_actions,
)


def _state():
    return compute_effective_state()


def test_site_in_three_personas_one_enabled_stays_active(app_env):
    """Caso WhatsApp: 3 personas, só 1 habilitada -> site permanece ativo."""
    init_db()
    add_persona("pessoal", enabled=False)
    add_persona("estudo", enabled=False)
    add_persona("trabalho", enabled=True)
    add_site("whatsapp")
    assign("pessoal", "whatsapp")
    assign("estudo", "whatsapp")
    assign("trabalho", "whatsapp")

    state = _state()

    assert "whatsapp" in state.active_sites
    assert "whatsapp" not in state.inactive_sites


def test_site_inactive_only_when_all_personas_disabled(app_env):
    init_db()
    add_persona("p1", enabled=False)
    add_persona("p2", enabled=False)
    add_site("wpp")
    assign("p1", "wpp")
    assign("p2", "wpp")

    state = _state()

    assert "wpp" in state.inactive_sites


def test_all_persona_is_ignored_in_calculation(app_env):
    """`all` é view auto-gerenciada; se contasse, nada nunca desativaria."""
    init_db()
    add_persona("all", name="All", enabled=True)
    add_persona("trabalho", enabled=False)
    add_site("s1")
    assign("all", "s1")
    assign("trabalho", "s1")

    state = _state()

    assert "s1" in state.inactive_sites


def test_shared_profile_inactive_only_when_all_sites_inactive(app_env):
    """Dois sites no MESMO profile: cai só quando ambos caem."""
    init_db()
    add_persona("on", enabled=True)
    add_persona("off", enabled=False)
    add_site("a", url="https://a")
    add_site("b", url="https://b")
    # ambos apontam para o mesmo profile real
    from pwm.db import get_connection
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id = 'REAL_A'")
    assign("on", "a")
    assign("off", "b")

    state = _state()

    assert "REAL_A" in state.active_profiles
    assert "REAL_A" not in state.inactive_profiles


def test_profile_inactive_when_all_its_sites_inactive(app_env):
    init_db()
    add_persona("off", enabled=False)
    add_site("a")
    add_site("b")
    from pwm.db import get_connection
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id = 'REAL_B'")
    assign("off", "a")
    assign("off", "b")

    state = _state()

    assert "REAL_B" in state.inactive_profiles


def test_install_mode_activates_everything(app_env):
    init_db()
    add_persona("off", enabled=False)
    add_site("s1")
    assign("off", "s1")

    set_runtime_state("install_mode", {"enabled": True})
    try:
        state = _state()
        assert install_mode_active() is True
        assert "s1" in state.active_sites
        assert state.inactive_sites == frozenset()
        assert state.inactive_profiles == frozenset()
    finally:
        set_runtime_state("install_mode", {"enabled": False})


def test_plan_actions_encrypts_real_profile_dir(app_env):
    init_db()
    add_persona("off", enabled=False)
    add_site("s1")
    from pwm.db import get_connection
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id = 'P1'")
    assign("off", "s1")

    from pwm import profiles_io
    (profiles_io.REAL_PROFILES_DIR / "P1").mkdir()

    plan = plan_actions(_state())

    assert "P1" in plan.encrypt_profiles


def test_plan_actions_decrypts_when_reactivated(app_env):
    init_db()
    add_persona("on", enabled=True)
    add_site("s1")
    from pwm.db import get_connection
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id = 'P1'")
    assign("on", "s1")

    from pwm import profiles_io
    profiles_io.archive_path("P1").write_bytes(b"PWM2\x01" + b"\x00" * 48)

    plan = plan_actions(_state())

    assert "P1" in plan.decrypt_profiles


def test_plan_actions_hides_desktop_for_inactive_site(app_env):
    init_db()
    add_persona("off", enabled=False)
    add_site("app.one")
    assign("off", "app.one")

    from pwm.desktop import APPS_DIR
    (APPS_DIR / "app.one.desktop").write_text("[Desktop Entry]\n")

    plan = plan_actions(_state())

    assert "app.one" in plan.hide_sites


def test_plan_actions_hides_ffpwa_named_desktop(app_env):
    """Caso real: a entrada do firefoxpwa é FFPWA-<app_id>.desktop."""
    init_db()
    add_persona("off", enabled=False)
    add_site("01ABC")
    assign("off", "01ABC")

    from pwm.desktop import APPS_DIR
    (APPS_DIR / "FFPWA-01ABC.desktop").write_text("[Desktop Entry]\n")

    plan = plan_actions(_state())

    assert "01ABC" in plan.hide_sites


def test_all_only_site_is_active_while_all_enabled(app_env):
    """F12-D3: `all` é o balde de não atribuídos — site só nela fica ativo."""
    init_db()
    add_persona("all", name="All", enabled=True)
    add_site("novo")
    assign("all", "novo")

    state = _state()

    assert "novo" in state.active_sites
    assert state.inactive_sites == frozenset()


def test_all_only_site_is_inactive_when_all_disabled(app_env):
    """F12-D2/D3: desligar `all` desliga o balde (master switch dos órfãos)."""
    init_db()
    add_persona("all", name="All", enabled=False)
    add_site("novo")
    assign("all", "novo")

    assert "novo" in _state().inactive_sites


# ------------------- guarda de chave (docs/fix-vault-key-mismatch) -----------
# §3.2: toda cifragem em lote prova a chave contra o cofre ANTES de começar.
# Uma chave divergente nunca pode virar `.aes` inabrirável — é exatamente o
# incidente de 2026-10-02 (admin ≠ master).


def _setup_cipherable_profile(pid: str = "P1") -> None:
    """Persona desligada com profile real em claro — candidato à cifragem."""
    init_db()
    add_persona("p", enabled=False)
    add_site("app.one", name="App Um")
    from pwm.db import get_connection

    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id = ? WHERE app_id = ?", (pid, "app.one"))
    assign("p", "app.one")

    d = profiles_io.profile_path(pid)
    d.mkdir(parents=True)
    (d / "user.js").write_text('pref("x", 1);\n')


def _foreign_archive(key: bytes, pid: str = "P0") -> None:
    """.aes que NÃO abre com a chave da sessão (sentinel/`.aes` órfão)."""
    from pwm import config
    from pwm.crypto import encrypt_profile

    config.REAL_ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    encrypt_profile(
        b"conteudo de outra chave", key, profiles_io.archive_path(pid)
    )


def test_apply_state_aborts_encryption_when_key_opens_nothing(app_env):
    """Chave divergente: nada é cifrado, o dir em claro fica intacto e o
    relatório carrega UMA entrada `vault_key` (não um erro por perfil)."""
    _setup_cipherable_profile()
    _foreign_archive(b"\x09" * 32)

    report = apply_state(vault_key=b"\x01" * 32)

    assert report.locked == []
    assert report.pending == []
    assert [f["id"] for f in report.failed] == ["vault_key"]
    assert "does not open the already encrypted profiles" in report.failed[0]["error"]
    assert profiles_io.profile_path("P1").is_dir()


def test_apply_state_without_reference_key_proceeds_as_usual(app_env):
    """Instalação nova (0 `.aes`, 0 sentinel): não há o que provar."""
    _setup_cipherable_profile()

    report = apply_state(vault_key=b"\x01" * 32)

    assert "P1" in report.locked
    assert [f["id"] for f in report.failed] == []
    assert profiles_io.archive_path("P1").exists()


def test_lock_all_aborts_before_touching_any_profile(app_env):
    """`pwm lock` com a senha errada: exit 1 com a razão, zero cifragem —
    o caminho que transformaria uma troca de senha em perda de dados."""
    _setup_cipherable_profile()
    _foreign_archive(b"\x09" * 32)

    results = lock_all(b"\x01" * 32)

    assert results["encrypted"] == []
    assert [f["id"] for f in results["failed"]] == ["vault_key"]
    assert profiles_io.profile_path("P1").is_dir()
    assert not profiles_io.archive_path("P1").exists()


def test_lock_all_with_matching_key_still_encrypts(app_env):
    """Prova de abertura positiva: cofre aberto pela chave -> fluxo intacto."""
    _setup_cipherable_profile()
    _foreign_archive(b"\x01" * 32)

    results = lock_all(b"\x01" * 32)

    assert "P1" in results["encrypted"]
    assert results["failed"] == []
