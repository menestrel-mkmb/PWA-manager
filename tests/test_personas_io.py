"""Núcleo de backup portátil de personas (docs/plans/personas-backup.md).

Cobre export (exclusão do balde `all` + órfãos + estados de perfil) e
import (validação two-pass, merge/replace, religação de vínculos).
"""
import json

import pytest
from db_helpers import add_persona, add_site, assign, init_db, make_profile

from pwm import config, profiles_io
from pwm.crypto import encrypt_profile
from pwm.db import get_connection
from pwm.personas import (
    EXPORT_FORMAT,
    EXPORT_VERSION,
    PersonaError,
    export_personas,
    import_personas,
)

KEY = b"\x03" * 32


def _seed():
    init_db()
    add_persona("trab", "Trabalho", enabled=True, sort=1)
    add_persona("pessoal", "Pessoal", enabled=False, sort=2)
    add_site("site-a", "Site A")
    add_site("site-orph", "Órfão (sem persona)")
    assign("trab", "site-a")


# ------------------------------------------------------------------ export


def test_export_excludes_all_and_orphans(app_env):
    _seed()
    payload = export_personas()
    ids = {p["id"] for p in payload["personas"]}
    assert ids == {"trab", "pessoal"}
    assert "all" not in ids
    site_ids = {s["app_id"] for s in payload["sites"]}
    assert "site-a" in site_ids
    assert "site-orph" not in site_ids  # órfão (só em all) fica de fora
    assert payload["format"] == EXPORT_FORMAT
    assert payload["version"] == EXPORT_VERSION
    assert payload["exported_at"]
    assert "profiles" not in payload  # export simples não leva vínculos


def test_export_profile_states(app_env):
    _seed()
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id='p1' WHERE app_id='site-a'")
    # p1: só dir plaintext → decrypted; p2: só .aes → locked; p3: nada → missing
    make_profile(profiles_io.REAL_PROFILES_DIR, "p1")
    p2 = profiles_io.archive_path("p2")
    p2.parent.mkdir(parents=True, exist_ok=True)
    encrypt_profile(b"segredo", KEY, p2)
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO sites (app_id, profile_id, name, url) VALUES"
            " ('site-b', 'p2', 'B', 'https://b'), ('site-c', 'p3', 'C', 'https://c')"
        )
        conn.execute(
            "INSERT INTO persona_sites (persona_id, app_id) VALUES"
            " ('trab', 'site-b'), ('pessoal', 'site-c')"
        )
    payload = export_personas(include_profiles=True)
    states = {p["app_id"]: p["state"] for p in payload["profiles"]}
    assert states == {"site-a": "decrypted", "site-b": "locked", "site-c": "missing"}


# --------------------------------------------------------------- import


def test_import_merge_creates_and_updates(app_env):
    init_db()
    add_persona("trab", "Trabalho Velho", enabled=True, sort=1)
    add_site("site-a", "Nome Velho")
    payload = {
        "format": EXPORT_FORMAT,
        "version": EXPORT_VERSION,
        "personas": [
            {"id": "trab", "name": "Trabalho Novo", "enabled": True,
             "sort_order": 1, "site_ids": ["site-a"]},
            {"id": "nova", "name": "Nova", "site_ids": []},
        ],
        "sites": [
            {"app_id": "site-a", "name": "Nome Novo", "url": "https://novo"},
            {"app_id": "site-b", "name": "B", "url": "https://b"},
        ],
    }
    r = import_personas(payload)
    assert r["created"] == 1 and r["updated"] == 1 and r["removed"] == 0
    assert r["sites_created"] == 1 and r["sites_updated"] == 1
    with get_connection() as conn:
        row = conn.execute("SELECT name, enabled FROM personas WHERE id='trab'").fetchone()
        assert row["name"] == "Trabalho Novo" and row["enabled"] == 1
        nova = conn.execute("SELECT enabled FROM personas WHERE id='nova'").fetchone()
        assert nova["enabled"] == 0  # default: inativa
        site = conn.execute("SELECT name, source FROM sites WHERE app_id='site-b'").fetchone()
        assert site["source"] == "imported"
        kept = conn.execute("SELECT name FROM sites WHERE app_id='site-a'").fetchone()
        assert kept["name"] == "Nome Novo"


def test_import_defaults_sort_order_next(app_env):
    init_db()
    add_persona("a", "A", sort=1)
    add_persona("b", "B", sort=5)
    payload = {
        "format": EXPORT_FORMAT,
        "version": EXPORT_VERSION,
        "personas": [{"name": "Sem id"}, {"name": "Sem ordem", "sort_order": 9}],
        "sites": [],
    }
    r = import_personas(payload)
    assert r["created"] == 2
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT name, sort_order FROM personas WHERE id NOT IN ('a','b')"
            " ORDER BY sort_order"
        ).fetchall()
    assert [(x["name"], x["sort_order"]) for x in rows] == [("Sem id", 6), ("Sem ordem", 9)]


def test_import_rejects_bad_envelope(app_env):
    init_db()
    with pytest.raises(PersonaError, match="Unknown format"):
        import_personas({"format": "outra", "version": 1, "personas": [], "sites": []})
    with pytest.raises(PersonaError, match="Unsupported version"):
        import_personas({"format": EXPORT_FORMAT, "version": 99,
                         "personas": [], "sites": []})
    with pytest.raises(PersonaError, match="expected a"):
        import_personas(["nao", "objeto"])
    with pytest.raises(PersonaError, match="personas"):
        import_personas({"format": EXPORT_FORMAT, "version": 1, "sites": []})


def test_import_rejects_all_persona_and_duplicates(app_env):
    init_db()
    base = {"format": EXPORT_FORMAT, "version": EXPORT_VERSION, "sites": []}
    with pytest.raises(PersonaError, match="synthetic"):
        import_personas({**base, "personas": [{"id": "all", "name": "X"}]})
    with pytest.raises(PersonaError, match="synthetic"):
        import_personas({**base, "personas": [{"id": "unassigned", "name": "X"}]})
    with pytest.raises(PersonaError, match="Duplicate ID"):
        import_personas({**base, "personas": [
            {"id": "x", "name": "Um"}, {"id": "x", "name": "Dois"}]})
    with pytest.raises(PersonaError, match="Duplicate site"):
        import_personas({**base, "personas": [],
                         "sites": [{"app_id": "s", "name": "S"},
                                   {"app_id": "s", "name": "S2"}]})


def test_import_entry_errors_point_at_index(app_env):
    init_db()
    base = {"format": EXPORT_FORMAT, "version": EXPORT_VERSION, "sites": []}
    with pytest.raises(PersonaError, match="Entry #2: name is required"):
        import_personas({**base, "personas": [
            {"name": "Ok"}, {"name": ""}]})
    with pytest.raises(PersonaError, match="Site #1: app_id"):
        import_personas({**base, "personas": [],
                         "sites": [{"name": "sem id"}]})
    with pytest.raises(PersonaError, match="Profile #1: profile_id"):
        import_personas({**base, "personas": [], "profiles": [
            {"app_id": "s", "profile_id": ""}]})


def test_import_unknown_site_ref_writes_nothing(app_env):
    """Two-pass: ref a site desconhecido aborta ANTES de qualquer escrita."""
    init_db()
    payload = {
        "format": EXPORT_FORMAT,
        "version": EXPORT_VERSION,
        "personas": [{"name": "X", "site_ids": ["fantasma"]}],
        "sites": [],
    }
    with pytest.raises(PersonaError, match="fantasma"):
        import_personas(payload)
    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM personas").fetchone()[0] == 0


def test_import_replace_removes_others_and_ignores_legacy_all(app_env):
    _seed()
    payload = {
        "format": EXPORT_FORMAT,
        "version": EXPORT_VERSION,
        "personas": [{"id": "trab", "name": "Trabalho", "enabled": True,
                      "sort_order": 1, "site_ids": ["site-a"]}],
        "sites": [],
    }
    r = import_personas(payload, replace=True)
    assert r["removed"] == 1  # pessoal some
    with get_connection() as conn:
        ids = {x["id"] for x in conn.execute("SELECT id FROM personas").fetchall()}
    assert ids == {"trab"}
    # site órfão não é removido pelo replace
    with get_connection() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM sites WHERE app_id='site-orph'"
        ).fetchone()[0] == 1


def test_import_ignores_legacy_all_enabled_field(app_env):
    _seed()
    payload = {"format": EXPORT_FORMAT, "version": EXPORT_VERSION,
               "all_enabled": False, "personas": [], "sites": []}
    import_personas(payload)
    with get_connection() as conn:
        assert conn.execute(
            "SELECT 1 FROM personas WHERE id='all'"
        ).fetchone() is None
        ids = {x["id"] for x in conn.execute("SELECT id FROM personas").fetchall()}
    assert ids == {"trab", "pessoal"}


# ------------------------------------------------- vínculos site→perfil


def _link_payload(profile_id="p1"):
    return {
        "format": EXPORT_FORMAT,
        "version": EXPORT_VERSION,
        "personas": [{"id": "trab", "name": "Trabalho", "site_ids": ["site-a"]}],
        "sites": [{"app_id": "site-a", "name": "A", "url": "https://a"}],
        "profiles": [{"app_id": "site-a", "profile_id": profile_id}],
    }


def test_link_plaintext_dir_without_key(app_env):
    init_db()
    make_profile(profiles_io.REAL_PROFILES_DIR, "p1")
    r = import_personas(_link_payload("p1"), key=None)
    assert r["linked"] == 1 and r["unlinked"] == 0
    with get_connection() as conn:
        pid = conn.execute(
            "SELECT profile_id FROM sites WHERE app_id='site-a'"
        ).fetchone()["profile_id"]
    assert pid == "p1"


def test_link_encrypted_with_correct_key(app_env):
    init_db()
    p2 = profiles_io.archive_path("p2")
    p2.parent.mkdir(parents=True, exist_ok=True)
    encrypt_profile(b"perfil cifrado", KEY, p2)
    r = import_personas(_link_payload("p2"), key=KEY)
    assert r["linked"] == 1 and r["unlinked"] == 0


def test_link_locked_skipped_without_or_wrong_key(app_env):
    init_db()
    p3 = profiles_io.archive_path("p3")
    p3.parent.mkdir(parents=True, exist_ok=True)
    encrypt_profile(b"perfil cifrado", KEY, p3)
    # sem chave
    r = import_personas(_link_payload("p3"), key=None)
    assert r["linked"] == 0 and r["unlinked"] == 1
    # chave errada
    r = import_personas(_link_payload("p3"), key=b"\x09" * 32)
    assert r["linked"] == 0 and r["unlinked"] == 1
    # nenhum dos dois escreve profile_id
    with get_connection() as conn:
        pid = conn.execute(
            "SELECT profile_id FROM sites WHERE app_id='site-a'"
        ).fetchone()["profile_id"]
    assert pid == ""


def test_link_missing_data_skipped(app_env):
    init_db()
    r = import_personas(_link_payload("p404"), key=KEY)
    assert r["linked"] == 0 and r["unlinked"] == 1


def test_conflict_keeps_local_profile_id_until_verified(app_env):
    """site existente com vínculo local: só religa se o dado novo é prova."""
    init_db()
    add_site("site-a")
    with get_connection() as conn:
        conn.execute(
            "UPDATE sites SET profile_id='local-antigo' WHERE app_id='site-a'"
        )
    # dado novo NÃO existe → vínculo local sobrevive
    r = import_personas(_link_payload("p999"), key=KEY)
    assert r["unlinked"] == 1
    with get_connection() as conn:
        pid = conn.execute(
            "SELECT profile_id FROM sites WHERE app_id='site-a'"
        ).fetchone()["profile_id"]
    assert pid == "local-antigo"
    # dado novo existe (dir) → religa por cima
    make_profile(profiles_io.REAL_PROFILES_DIR, "p1")
    r = import_personas(_link_payload("p1"), key=KEY)
    assert r["linked"] == 1
    with get_connection() as conn:
        pid = conn.execute(
            "SELECT profile_id FROM sites WHERE app_id='site-a'"
        ).fetchone()["profile_id"]
    assert pid == "p1"


# ------------------------------------------- roundtrip arquivo→import


def test_import_rejects_traversal_persona_and_profile_ids(app_env):
    from pwm.personas import PersonaError

    with pytest.raises(PersonaError) as exc:
        import_personas({
            "format": EXPORT_FORMAT, "version": EXPORT_VERSION,
            "personas": [{"id": "../escape", "name": "Bad", "site_ids": []}],
            "sites": [],
        })
    assert exc.value.code == "personas.persona.id_invalid"
    assert not (app_env.parent / "escape").exists()

    with pytest.raises(PersonaError) as exc:
        import_personas({
            "format": EXPORT_FORMAT, "version": EXPORT_VERSION,
            "personas": [], "sites": [],
            "profiles": [{"app_id": "s1", "profile_id": "../escape"}],
        })
    assert exc.value.code == "personas.profile.profile_id_invalid"


def test_export_import_roundtrip(app_env, tmp_path):
    _seed()
    payload = export_personas()
    dump = tmp_path / "pwm-personas.json"
    dump.write_text(json.dumps(payload), encoding="utf-8")
    # "novo banco": limpa personas/sites e religa a partir do arquivo
    with get_connection() as conn:
        conn.execute("DELETE FROM persona_sites")
        conn.execute("DELETE FROM personas")
        conn.execute("DELETE FROM sites")
    r = import_personas(json.loads(dump.read_text(encoding="utf-8")))
    assert r["created"] == 2
    with get_connection() as conn:
        ids = {x["id"] for x in conn.execute("SELECT id FROM personas").fetchall()}
    assert ids == {"trab", "pessoal"}


def test_import_replace_retires_removed_persona_artifacts(app_env):
    _seed()
    pdir = config.PROFILES_DIR / "pessoal"
    pdir.mkdir()
    (pdir / "user.js").write_text("x")
    payload = {
        "format": EXPORT_FORMAT,
        "version": EXPORT_VERSION,
        "personas": [{"id": "trab", "name": "Trabalho", "enabled": True,
                      "sort_order": 1, "site_ids": ["site-a"]}],
        "sites": [],
    }
    key = b"\x07" * 32
    r = import_personas(payload, replace=True, key=key)
    assert r["removed"] == 1
    assert not pdir.exists()
    assert not (config.BACKUP_DIR / "deleted-personas").exists()
    from pwm import quarantine

    items = quarantine.list_capsules()["items"]
    assert len(items) == 1
    assert items[0]["anomaly_type"] == "deleted_persona"
    quarantine.restore_capsule(items[0]["id"], key)
    assert (pdir / "user.js").read_text() == "x"
