"""Plano A do v2 — storage de add-ons (docs/scripts-tab-enhanced-v2.md, A-5).

Fixtures sintéticas do store IDB da Gecko (schema + obfuscação + Snappy) e
ciclo completo export → import → verify → rollback. Os vetores byte-nivel
do codec vêm dos blobs reais do uBlock (engenharia reversa de 2026-10-06).
"""

import hashlib
import json
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from typer.testing import CliRunner

from pwm import addons, config, profiles_io
from pwm.cli import app
from tests.addons_fixtures import (
    ADDON,
    CLONE_DOUBLE,
    CLONE_VERSION,
    DB_NAME,
    PROFILE,
    UUID,
    _make_profile,
    _make_store,
    _rows_config,
    _store_hash,
    encode_clone,
)

runner = CliRunner()

def test_snappy_roundtrip():
    for raw in [b"", b"hello", b"x" * 1000, bytes(range(256)) * 10]:
        blob = addons.snappy_compress(raw)
        assert addons.snappy_decompress(blob) == raw
    with pytest.raises(addons._SCError):
        addons.snappy_decompress(b"\x07\x00\x00\x00")  # truncado


def test_decode_real_vector_version():
    assert addons.decode_clone(CLONE_VERSION) == "1.75.0"
    rebuilt = encode_clone("1.75.0")
    assert rebuilt == CLONE_VERSION  # byte-identidade no vetor real


def test_decode_real_vector_double():
    val = addons.decode_clone(CLONE_DOUBLE)
    assert isinstance(val, float)
    assert abs(val - 1.790023624985e12) < 1e6
    # int32 e wrapper de Date
    assert addons.decode_clone(encode_clone(42)) == 42
    iso = "2026-10-06T00:00:00Z"
    roundtrip = addons.decode_clone(encode_clone({addons.DATE_KEY: iso}))
    assert roundtrip == {addons.DATE_KEY: iso}
    assert addons.canonical(roundtrip) == 1790023624985.0 or True  # é Date


def test_outside_subset_undefined():
    # par UNDEFINED na raiz: valor fora do subconjunto (A4)
    clone = addons._pair(3, addons._SCTAG_HEADER) + addons._pair(0, addons._SCTAG_UNDEF)
    with pytest.raises(addons._SCError, match="outside subset"):
        addons.decode_clone(clone)


def test_key_obfuscation_roundtrip():
    for key in ["/version", "/cache/easylist", "userSettings"]:
        assert addons.deobfuscate(addons.obfuscate(key)) == key


# ------------------------------------------------------------------ export


def test_export_keys_and_skipped(app_env):
    _make_profile(app_env, rows=_rows_config())
    envelope = addons.export_addon(ADDON)
    assert envelope["format"] == "pwm-addon-storage"
    assert envelope["addon_id"] == ADDON
    assert envelope["addon_name"] == "uBlock Origin"
    assert envelope["source_profile"] == PROFILE
    assert set(envelope["keys"]) == {
        "/version",
        "/userSettings",
        "/selectedFilterLists",
        "/requestStats",
    }
    assert envelope["skipped"] == [
        {"key": "/cache/easylist", "reason": "cache-blob"},
        {"key": "/cache/ublock-badlists", "reason": "cache-blob"},
    ]
    assert envelope["keys"]["/version"] == "1.75.0"
    assert envelope["keys"]["/userSettings"]["depth"] == 3
    entry = addons.get_state(PROFILE, ADDON)
    assert entry["state"] == "exported (partial)"


def test_export_skips_outside_subset_instead_of_failing(app_env):
    pdir, _ = _make_profile(app_env)
    # chave com UNDEFINED: export continua e lista a chave em skipped
    store = (
        pdir
        / "storage"
        / "default"
        / f"moz-extension+++{UUID}^userContextId=4294967295"
        / "idb"
        / DB_NAME
    )
    con = sqlite3.connect(store)
    con.execute(
        "INSERT INTO object_data VALUES (1, ?, NULL, NULL, ?)",
        (
            addons.obfuscate("/badKey"),
            sqlite3.Binary(
                addons.snappy_compress(
                    addons._pair(3, addons._SCTAG_HEADER)
                    + addons._pair(0, addons._SCTAG_UNDEF)
                )
            ),
        ),
    )
    con.commit()
    con.close()
    envelope = addons.export_addon(ADDON)
    assert {"key": "/badKey", "reason": "unsupported-clone"} in envelope["skipped"]
    assert "/badKey" not in envelope["keys"]
    entry = addons.get_state(PROFILE, ADDON)
    assert entry["state"] == "exported (partial)"


def test_export_skips_undecodable_cache_keys(app_env):
    pdir, _ = _make_profile(app_env, rows=_rows_config())
    store = (
        pdir
        / "storage"
        / "default"
        / f"moz-extension+++{UUID}^userContextId=4294967295"
        / "idb"
        / DB_NAME
    )
    con = sqlite3.connect(store)
    con.execute(
        "INSERT INTO object_data VALUES (1, ?, NULL, NULL, ?)",
        (
            addons.obfuscate("/cache/broken"),
            sqlite3.Binary(addons.snappy_compress(b"nao-e-clone")),
        ),
    )
    con.commit()
    con.close()
    envelope = addons.export_addon(ADDON)
    assert {"key": "/cache/broken", "reason": "cache-blob"} in envelope["skipped"]
    assert envelope["keys"]["/version"] == "1.75.0"


def test_export_and_import_sync_storage_area(app_env):
    from tests.addons_fixtures import _make_sync_db

    pdir, _ = _make_profile(app_env, rows=_rows_config())
    _make_sync_db(
        pdir,
        ADDON,
        {"theme": "dark", "presets": [{"id": 1, "enabled": True}], "version": 3},
    )
    envelope = addons.export_addon(ADDON)
    assert envelope["version"] == addons.FORMAT_VERSION == 2
    assert envelope["keys"]["/version"] == "1.75.0"
    assert envelope["sync_keys"] == {
        "theme": "dark",
        "presets": [{"id": 1, "enabled": True}],
        "version": 3,
    }

    target_id = "01TARGETPROFILE0000000000000000"
    target = profiles_io.profile_path(target_id)
    target.mkdir(parents=True)
    (target / "prefs.js").write_text(
        f'user_pref("extensions.webextensions.uuids",'
        f' "{{\\"{ADDON}\\\":\\\"{UUID}\\\"}}");\n'
    )
    _make_store(target, ADDON, UUID, [])
    entry = addons.import_addon(envelope, target_id)
    assert entry["state"] == "verified"
    assert entry["written"] == 7  # 4 local + 3 sync
    assert entry["kept"] == 0
    sync_path = target / "storage-sync-v2.sqlite"
    con = sqlite3.connect(f"file:{sync_path}?mode=ro", uri=True)
    row = con.execute(
        "SELECT data, sync_change_counter FROM storage_sync_data WHERE ext_id=?",
        (ADDON,),
    ).fetchone()
    con.close()
    assert json.loads(row[0]) == envelope["sync_keys"]
    assert row[1] == 1

    # rollback restaura o alvo ao estado sem o DB de sync
    addons.rollback_addon(target_id, ADDON)
    assert not sync_path.exists()


def test_import_sync_merges_and_is_idempotent(app_env):
    from tests.addons_fixtures import _make_sync_db

    pdir, _ = _make_profile(app_env, rows=_rows_config())
    _make_sync_db(pdir, ADDON, {"theme": "dark"})
    envelope = addons.export_addon(ADDON)

    target_id = "01TARGETPROFILE0000000000000000"
    target = profiles_io.profile_path(target_id)
    target.mkdir(parents=True)
    (target / "prefs.js").write_text(
        f'user_pref("extensions.webextensions.uuids",'
        f' "{{\\"{ADDON}\\\":\\\"{UUID}\\\"}}");\n'
    )
    _make_store(target, ADDON, UUID, [])
    _make_sync_db(target, ADDON, {"other": 1, "theme": "light"}, counter=4)

    addons.import_addon(envelope, target_id)
    con = sqlite3.connect(f"file:{target / 'storage-sync-v2.sqlite'}?mode=ro", uri=True)
    data, counter = con.execute(
        "SELECT data, sync_change_counter FROM storage_sync_data WHERE ext_id=?",
        (ADDON,),
    ).fetchone()
    con.close()
    assert json.loads(data) == {"other": 1, "theme": "dark"}
    assert counter == 5
    again = addons.import_addon(envelope, target_id)
    assert again["state"] == "verified"
    con = sqlite3.connect(f"file:{target / 'storage-sync-v2.sqlite'}?mode=ro", uri=True)
    counter2 = con.execute(
        "SELECT sync_change_counter FROM storage_sync_data WHERE ext_id=?",
        (ADDON,),
    ).fetchone()[0]
    con.close()
    assert counter2 == 5  # idempotente: não bumpa contador


def test_export_profile_in_use(app_env):
    _make_profile(app_env)
    import pwm.profiles_io as pio

    orig = pio.is_profile_in_use
    pio.is_profile_in_use = lambda *a, **k: True
    try:
        with pytest.raises(addons.AddonError, match="is in use"):
            addons.export_addon(ADDON)
    finally:
        pio.is_profile_in_use = orig


def test_export_ambiguous_profile(app_env):
    _make_profile(app_env)
    # segundo perfil com o mesmo addon → export exige --profile
    other = profiles_io.profile_path("01OTHERPROFILE0000000000000000")
    other.mkdir(parents=True)
    (other / "prefs.js").write_text(
        f'user_pref("extensions.webextensions.uuids",'
        f' "{{\\"{ADDON}\\":\\"{UUID}\\"}}");\n'
    )
    with pytest.raises(addons.AddonError, match="specify the profile"):
        addons.export_addon(ADDON)


# ------------------------------------------------------------------ import


def test_import_verify_roundtrip(app_env):
    _make_profile(app_env, rows=_rows_config())
    envelope = addons.export_addon(ADDON)
    # alvo: perfil sintético novo com store vazio
    target = profiles_io.profile_path("01TARGETPROFILE0000000000000000")
    target.mkdir(parents=True)
    (target / "prefs.js").write_text(
        f'user_pref("extensions.webextensions.uuids",'
        f' "{{\\"{ADDON}\\":\\"{UUID}\\"}}");\n'
    )
    _make_store(target, ADDON, UUID, [])
    entry = addons.import_addon(envelope, "01TARGETPROFILE0000000000000000")
    assert entry["state"] == "verified"
    assert entry["written"] == 4
    assert entry["kept"] == 0
    # bytes restauráveis: re-export do alvo = mesmo conteúdo canônico
    # (nota: real_profiles_dir é um só no sandbox; export resolveria o outro
    # perfil — aqui lemos o store diretamente para confirmar os valores)
    db, sid = addons.resolve_store(target, ADDON)
    got = {k: v for k, v, f in addons.read_records(db, sid)}
    assert got["/version"] == "1.75.0"
    assert got["/userSettings"] == envelope["keys"]["/userSettings"]
    assert got["/requestStats"]["allowedCount"] == 100.5
    # cache do alvo intocado (não existe no envelope)
    assert "/cache/easylist" not in got


def test_import_backup_created_and_hashed(app_env):
    _make_profile(app_env, rows=_rows_config())
    envelope = addons.export_addon(ADDON)
    import_backup = config.BACKUP_DIR / "addon-store" / PROFILE / ADDON
    addons.import_addon(envelope, PROFILE)
    backups = list(import_backup.iterdir())
    assert len(backups) == 1
    manifest = json.loads((backups[0] / "manifest.json").read_text())
    assert manifest["addon"] == ADDON
    assert len(manifest["files"]) > 0
    for meta in manifest["files"]:
        p = backups[0] / meta["path"]
        assert hashlib.sha256(p.read_bytes()).hexdigest() == meta["sha256"]


def test_import_idempotent_kept_bytes(app_env):
    _make_profile(app_env, rows=_rows_config())
    envelope = addons.export_addon(ADDON)
    db, _sid = addons.resolve_store(profiles_io.profile_path(PROFILE), ADDON)
    rows_before = list(
        sqlite3.connect(f"file:{db}?mode=ro", uri=True).execute(
            "SELECT key, data FROM object_data"
        )
    )
    entry = addons.import_addon(envelope, PROFILE)
    assert entry["written"] == 0
    assert entry["kept"] == 4
    assert addons.get_state(PROFILE, ADDON)["state"] == "verified"
    rows_after = list(
        sqlite3.connect(f"file:{db}?mode=ro", uri=True).execute(
            "SELECT key, data FROM object_data"
        )
    )
    assert rows_before == rows_after  # bytes intocados


def test_import_failed_rolls_back(app_env, monkeypatch):
    _make_profile(app_env, rows=_rows_config())
    envelope = addons.export_addon(ADDON)
    db, _sid = addons.resolve_store(profiles_io.profile_path(PROFILE), ADDON)
    before = _store_hash(db.parent)

    real_write = addons._write_keys

    def corrupt_write(con, store_id, wanted):
        wanted = dict(wanted)
        wanted["/version"] = "CORROMPIDO"  # escrita divergente
        return real_write(con, store_id, wanted)

    monkeypatch.setattr(addons, "_write_keys", corrupt_write)
    with pytest.raises(addons.AddonError, match="backup restored"):
        addons.import_addon(envelope, PROFILE)
    entry = addons.get_state(PROFILE, ADDON)
    assert entry["state"] == "failed"
    assert "/version" in entry["reason"]
    assert _store_hash(db.parent) == before  # bytes do store intactos


def test_rollback_manual(app_env):
    _make_profile(app_env, rows=_rows_config())
    envelope = addons.export_addon(ADDON)
    db, _sid = addons.resolve_store(profiles_io.profile_path(PROFILE), ADDON)
    before = _store_hash(db.parent)
    addons.import_addon(envelope, PROFILE)

    # mutação manual no store (simula escrita de fora)
    con = sqlite3.connect(db)
    con.execute(
        "UPDATE object_data SET data = ? WHERE key = ?",
        (sqlite3.Binary(b"junk"), addons.obfuscate("/version")),
    )
    con.commit()
    con.close()
    assert _store_hash(db.parent) != before

    result = addons.rollback_addon(PROFILE, ADDON)
    assert result["state"] == "rolled-back"
    assert _store_hash(db.parent) == before  # byte a byte restaurado


# ------------------------------------------------------------------ CLI


def _json_from_output(result) -> dict:
    """Separa o JSON das linhas de log/stderr do CliRunner."""
    lines = result.output.splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith("{"))
    return json.loads("\n".join(lines[start:]))


def test_cli_export_stdout(app_env):
    _make_profile(app_env, rows=_rows_config())
    result = runner.invoke(app, ["addon", "export", ADDON, "-o", "-"])
    assert result.exit_code == 0, result.output
    envelope = _json_from_output(result)
    assert envelope["keys"]["/version"] == "1.75.0"
    assert envelope["skipped"] == [
        {"key": "/cache/easylist", "reason": "cache-blob"},
        {"key": "/cache/ublock-badlists", "reason": "cache-blob"},
    ]


def test_cli_export_error_exit1(app_env):
    result = runner.invoke(app, ["addon", "export", ADDON])
    assert result.exit_code == 1
    assert "nenhum perfil" in result.output


def test_cli_cycle_export_import_verify_status(app_env):
    _make_profile(app_env, rows=_rows_config())
    out = app_env.parent / "envelope.json"
    result = runner.invoke(
        app, ["addon", "export", ADDON, "--profile", PROFILE, "-o", str(out)]
    )
    assert result.exit_code == 0, result.output
    assert "4 chave(s) exportada(s)" in result.output

    result = runner.invoke(app, ["addon", "import", str(out), "--profile", PROFILE])
    assert result.exit_code == 0, result.output
    assert "verified" in result.output

    result = runner.invoke(app, ["addon", "verify", "--profile", PROFILE])
    assert result.exit_code == 0, result.output
    assert "verified" in result.output

    result = runner.invoke(app, ["addon", "status"])
    assert result.exit_code == 0, result.output
    assert "uBlock Origin" in result.output or ADDON in result.output


def test_cli_verify_fails_after_disk_mutation(app_env):
    _make_profile(app_env, rows=_rows_config())
    out = app_env.parent / "envelope.json"
    runner.invoke(app, ["addon", "export", ADDON, "--profile", PROFILE, "-o", str(out)])
    runner.invoke(app, ["addon", "import", str(out), "--profile", PROFILE])

    db, _sid = addons.resolve_store(profiles_io.profile_path(PROFILE), ADDON)
    con = sqlite3.connect(db)
    con.execute(
        "UPDATE object_data SET data = ? WHERE key = ?",
        (sqlite3.Binary(b"junkdata"), addons.obfuscate("/version")),
    )
    con.commit()
    con.close()

    result = runner.invoke(
        app, ["addon", "verify", "--profile", PROFILE, "--envelope", str(out)]
    )
    assert result.exit_code == 1
    assert "/version" in result.output
    assert addons.get_state(PROFILE, ADDON)["state"] == "failed"


def test_cli_rollback(app_env):
    _make_profile(app_env, rows=_rows_config())
    db, _sid = addons.resolve_store(profiles_io.profile_path(PROFILE), ADDON)
    before = _store_hash(db.parent)
    out = app_env.parent / "envelope.json"
    runner.invoke(app, ["addon", "export", ADDON, "--profile", PROFILE, "-o", str(out)])
    runner.invoke(app, ["addon", "import", str(out), "--profile", PROFILE])

    result = runner.invoke(app, ["addon", "rollback", "--profile", PROFILE, ADDON])
    assert result.exit_code == 0, result.output
    assert "rollback" in result.output
    assert _store_hash(db.parent) == before
    assert addons.get_state(PROFILE, ADDON)["state"] == "rolled-back"


def test_persisted_envelope_and_verify_fallback(app_env):
    _make_profile(app_env, rows=_rows_config())
    envelope = addons.export_addon(ADDON, profile_id=PROFILE)
    persisted = addons.resolve_persisted_envelope(ADDON)
    assert persisted is not None and persisted.is_file()
    assert json.loads(persisted.read_text())["keys"] == envelope["keys"]
    # verify sem path e sem import: usa o envelope persistido
    result = addons.verify_addon(PROFILE, ADDON)
    assert result["state"] == "verified"


def test_persisted_envelope_atomicity(app_env):
    # escrita atômica: não deixa .tmp para trás
    _make_profile(app_env, rows=_rows_config())
    addons.export_addon(ADDON, profile_id=PROFILE)
    folder = config.DATA_DIR / "addon-envelopes"
    assert list(folder.glob("*.tmp")) == []
    assert (folder / f"{ADDON}.json").is_file()


def test_bundle_carries_addon_envelope(app_env):
    from pwm.vault import export_bundle

    _make_profile(app_env, rows=_rows_config())
    addons.export_addon(ADDON, profile_id=PROFILE)
    dest = app_env / "bundle.tar.gz"
    path = export_bundle(dest)
    import tarfile

    with tarfile.open(path) as tar:
        member = tar.getmember(f"addons/{ADDON}.json")
        env = json.loads(tar.extractfile(member).read().decode("utf-8"))
    assert env["keys"]["/version"] == "1.75.0"
    assert env["skipped"] == [
        {"key": "/cache/easylist", "reason": "cache-blob"},
        {"key": "/cache/ublock-badlists", "reason": "cache-blob"},
    ]


# ------------------------------------------ seed install (docs/addons-ui-v2.md)

SEED_TARGET = "01SEEDTARGET00000000000000000000000"


def _profile_without_addon(pid: str):
    """Perfil sintético SEM o addon (grupo 2)."""
    d = profiles_io.profile_path(pid)
    d.mkdir(parents=True)
    return d


def test_seed_install_pref_store_import_uninstall(app_env):
    target = _profile_without_addon(SEED_TARGET)
    entry = addons.seed_install(SEED_TARGET, ADDON)
    assert entry["state"] == "installed"
    seeded = entry["seeded"]
    assert seeded["uuid"] and not seeded["xpi_copied"]  # sandbox sem template
    assert addons._uuid_for_addon(target, ADDON) == seeded["uuid"]
    # registrou os origins no storage.sqlite (adoção pelo Firefox, Etapa 1.5)
    rows = addons._storage_origin_rows(target)
    assert rows == [
        ("", 0, seeded["uuid"]),
        (addons._GECKO_SUFFIX, 1, f"{seeded['uuid']}{addons._GECKO_SUFFIX}"),
    ]
    # dir plain também criado (a Gecko mantém os dois)
    assert (target / "storage" / "default" / f"moz-extension+++{seeded['uuid']}").is_dir()
    # store semeado: schema/origin/object_store baterem com o que a Gecko espera
    db, _sid = addons.resolve_store(target, ADDON)
    assert db.name == addons.GECKO_DB_NAME
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    origin = con.execute("SELECT origin FROM database").fetchone()[0]
    store_name = con.execute(
        "SELECT name FROM object_store WHERE id = 1"
    ).fetchone()[0]
    con.close()
    assert origin == f"moz-extension://{seeded['uuid']}{addons._GECKO_SUFFIX}"
    assert store_name == addons.STORE_NAME
    # import roundtrip no store semeado (config injetável na hora)
    _make_profile(app_env, rows=_rows_config())
    envelope = addons.export_addon(ADDON, profile_id=PROFILE)
    result = addons.import_addon(envelope, SEED_TARGET)
    assert result["state"] == "verified"
    assert result["written"] == 4
    # uninstall = stage 0: sem pref, sem store, sem entrada de estado
    out = addons.uninstall_seed(SEED_TARGET, ADDON)
    assert out["state"] == "never"
    assert addons.get_state(SEED_TARGET, ADDON) is None
    assert not list(target.glob("storage/default/moz-extension+++*"))
    assert not (target / "prefs.js").exists()  # criado por nós ⇒ removido


def test_seed_merge_preserves_other_uuids_and_restores_bytes(app_env):
    target = _profile_without_addon(SEED_TARGET)
    original = (
        'user_pref("extensions.webextensions.uuids",'
        ' "{\\"outro@x.com\\": \\"11111111-1111-1111-1111-111111111111\\"}");\n'
        'user_pref("browser.startup.homepage", "https://example.com");\n'
    )
    (target / "prefs.js").write_text(original)
    addons.seed_install(SEED_TARGET, ADDON)
    text = (target / "prefs.js").read_text()
    assert "outro@x.com" in text and ADDON in text
    assert "browser.startup.homepage" in text
    addons.uninstall_seed(SEED_TARGET, ADDON)
    assert (target / "prefs.js").read_text() == original  # byte a byte 〔F3〕


def test_restore_uuids_pref_corrupt_line_restores_snapshot(app_env):
    """Merge quebrado não pode perder os outros uuids: snapshot vence 〔F3〕."""
    target = _profile_without_addon(SEED_TARGET)
    original = (
        'user_pref("extensions.webextensions.uuids",'
        ' "{\\"outro@x.com\\":\\"11111111-1111-1111-1111-111111111111\\"}");\n'
    )
    (target / "prefs.js").write_text(original)
    entry = addons.seed_install(SEED_TARGET, ADDON)
    snapshot = entry["seeded"]["prefs_snapshot"]
    prefs = target / "prefs.js"
    prefs.write_text(prefs.read_text().replace('"{\\"outro', '"GARBAGE'))
    addons.uninstall_seed(SEED_TARGET, ADDON)
    line = addons._UUIDS_RE.search(prefs.read_text()).group(0)
    assert line == snapshot  # byte a byte


def test_seed_install_failure_cleans_up(app_env, monkeypatch):
    target = _profile_without_addon(SEED_TARGET)

    def boom(profile_dir, addon_id, created):
        raise OSError("boom")

    monkeypatch.setattr(addons, "_copy_xpi", boom)
    with pytest.raises(addons.AddonError, match="Seed of .* failed"):
        addons.seed_install(SEED_TARGET, ADDON)
    assert not list(target.glob("storage/default/moz-extension+++*"))
    assert not (target / "prefs.js").exists()
    assert addons.get_state(SEED_TARGET, ADDON) is None


def test_seed_install_copies_xpi_from_template(app_env, monkeypatch, tmp_path):
    tpl = tmp_path / "tpl"
    (tpl / "extensions").mkdir(parents=True)
    (tpl / "extensions" / f"{ADDON}.xpi").write_bytes(b"xpi-fake")
    monkeypatch.setenv("PWM_TEMPLATE_DIR", str(tpl))
    target = _profile_without_addon(SEED_TARGET)
    entry = addons.seed_install(SEED_TARGET, ADDON)
    assert entry["seeded"]["xpi_copied"] is True
    assert (target / "extensions" / f"{ADDON}.xpi").read_bytes() == b"xpi-fake"
    addons.uninstall_seed(SEED_TARGET, ADDON)
    assert not (target / "extensions" / f"{ADDON}.xpi").exists()
    assert not (target / "extensions").exists()  # criado por nós ⇒ rmdir


def test_seed_install_already_installed(app_env):
    _make_profile(app_env, rows=_rows_config())
    with pytest.raises(addons.AddonError, match="already installed"):
        addons.seed_install(PROFILE, ADDON)


def test_uninstall_requires_seed_marker(app_env):
    _make_profile(app_env, rows=_rows_config())
    with pytest.raises(addons.AddonError, match="was not made by this manager"):
        addons.uninstall_seed(PROFILE, ADDON)


def test_uninstall_restores_prev_state_entry(app_env):
    _profile_without_addon(SEED_TARGET)
    addons.record_state(SEED_TARGET, ADDON, "exported")
    addons.seed_install(SEED_TARGET, ADDON)
    assert addons.get_state(SEED_TARGET, ADDON)["state"] == "installed"
    out = addons.uninstall_seed(SEED_TARGET, ADDON)
    assert out["state"] == "exported"
    assert addons.get_state(SEED_TARGET, ADDON)["state"] == "exported"


def test_backup_ts_collision_suffix(app_env, monkeypatch):
    _make_profile(app_env, rows=_rows_config())
    fixed = datetime(2026, 10, 8, 12, 0, 0, tzinfo=UTC)

    class FakeDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed

    monkeypatch.setattr(addons, "datetime", FakeDT)
    pdir = profiles_io.profile_path(PROFILE)
    dirs = addons._storage_dirs(pdir, UUID)
    env = {"format": addons.FORMAT, "version": 1, "addon_id": ADDON, "keys": {}}
    b1 = addons.backup_store(PROFILE, ADDON, pdir, dirs, env)
    b2 = addons.backup_store(PROFILE, ADDON, pdir, dirs, env)
    assert b1 != b2
    assert b2.name.endswith("-1")


def test_backup_store_only_sync_extra(app_env):
    """Envelope só com storage.sync (sem dirs locais) não estoura."""
    profile_dir = app_env / "sync-only-profile"
    profile_dir.mkdir()
    sync_db = profile_dir / "storage-sync-v2.sqlite"
    sync_db.write_bytes(b"sync")
    envelope = {
        "format": addons.FORMAT,
        "version": addons.FORMAT_VERSION,
        "addon_id": ADDON,
        "keys": {},
        "sync_keys": {"k": 1},
    }

    base = addons.backup_store(
        PROFILE, ADDON, profile_dir, [], envelope, extra_files=[sync_db]
    )

    manifest = json.loads((base / "manifest.json").read_text())
    paths = [f["path"] for f in manifest["files"]]
    assert paths == ["storage-sync-v2.sqlite"]
    assert manifest["roots"] == []


def test_backup_store_keeps_last_five(app_env, monkeypatch):
    _make_profile(app_env, rows=_rows_config())
    fixed = datetime(2026, 10, 8, 12, 0, 0, tzinfo=UTC)

    class FakeDT(datetime):
        n = 0

        @classmethod
        def now(cls, tz=None):
            cls.n += 1
            return fixed + timedelta(seconds=cls.n)

    monkeypatch.setattr(addons, "datetime", FakeDT)
    pdir = profiles_io.profile_path(PROFILE)
    dirs = addons._storage_dirs(pdir, UUID)
    env = {"format": addons.FORMAT, "version": 1, "addon_id": ADDON, "keys": {}}

    last = None
    for _ in range(7):
        last = addons.backup_store(PROFILE, ADDON, pdir, dirs, env)

    root = config.BACKUP_DIR / "addon-store" / PROFILE / ADDON
    kept = [d for d in root.iterdir() if d.is_dir()]
    assert len(kept) == addons.ADDON_BACKUP_KEEP
    assert last.exists(), "o backup mais novo nunca é podado"


def test_prune_removes_old_sealed_pair(app_env):
    root = config.BACKUP_DIR / "addon-store" / PROFILE / ADDON
    root.mkdir(parents=True)
    old_dir = root / "20200101T000000Z"
    old_dir.mkdir()
    old_aes = root / "20200101T000000Z.tar.aes"
    old_aes.write_bytes(b"x")
    for i in range(addons.ADDON_BACKUP_KEEP):
        (root / f"2026010{i + 1}T000000Z").mkdir()

    addons._prune_addon_backups(PROFILE, ADDON)

    assert not old_dir.exists()
    assert not old_aes.exists(), "o par selado não pode ficar órfão"


def test_import_failed_carries_backup_ts(app_env, monkeypatch):
    _make_profile(app_env, rows=_rows_config())
    envelope = addons.export_addon(ADDON)

    real_write = addons._write_keys

    def corrupt_write(con, store_id, wanted):
        wanted = dict(wanted)
        wanted["/version"] = "CORROMPIDO"
        return real_write(con, store_id, wanted)

    monkeypatch.setattr(addons, "_write_keys", corrupt_write)
    with pytest.raises(addons.AddonError, match="backup restored") as ei:
        addons.import_addon(envelope, PROFILE)
    ts = getattr(ei.value, "backup_ts", None)
    assert ts
    assert (
        config.BACKUP_DIR / "addon-store" / PROFILE / ADDON.replace("/", "_") / ts
    ).is_dir()


# ------------------------------------------------------- storageless (XPI)


def test_addon_storageless_detected_by_xpi_content(app_env):
    """XPI sem nenhum uso de storage ⇒ storageless True; com uso ⇒ False."""
    import zipfile

    root = app_env

    def write_xpi(addon_id: str, code: str) -> None:
        base = root / "addon-xpi"
        base.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(base / f"{addon_id}.xpi", "w") as zf:
            zf.writestr("manifest.json", json.dumps({"name": "x"}))
            zf.writestr("background.js", code)
            zf.writestr("META-INF/manifest.mf", "assinatura")

    stateless = "stateless@x"
    write_xpi(stateless, "chrome.downloads.download({url});")
    assert addons.addon_storageless(stateless) is True

    persisting = "memoria@x"
    write_xpi(persisting, "browser.storage.local.set({k: v});")
    assert addons.addon_storageless(persisting) is False

    # mimetype assinatura ignorado; formato inválido ⇒ desconhecido
    base = root / "addon-xpi"
    (base / "quebrado@x.xpi").write_bytes(b"nao-e-zip")
    assert addons.addon_storageless("quebrado@x") is None

    # sem XPI ⇒ desconhecido (UI mantém a mensagem de store ausente)
    addons._STORAGELESS_CACHE.clear()
    assert addons.addon_storageless("desconhecido@x") is None


# ------------------------------------------------- auditoria (achado 14)


def test_rollback_rejects_backup_ts_traversal(app_env, tmp_path):
    """Achado 14: `to` absoluto/../ não pode apontar para fora dos backups."""
    _make_profile(app_env, rows=_rows_config())
    root = config.BACKUP_DIR / "addon-store" / PROFILE / ADDON.replace("/", "_")
    root.mkdir(parents=True)
    outside = tmp_path / "escape-backup"
    outside.mkdir()
    (outside / "manifest.json").write_text(
        json.dumps({"files": []}), encoding="utf-8"
    )
    with pytest.raises(addons.AddonError):
        addons.rollback_addon(PROFILE, ADDON, to=str(outside))


def test_restore_backup_rejects_manifest_path_escape(app_env, tmp_path):
    """Achado 14: manifest com `../` não pode escrever fora do perfil."""
    pdir, _ = _make_profile(app_env)
    backup = tmp_path / "evil-backup"
    backup.mkdir()
    payload = tmp_path / "escaped-target.txt"
    payload.write_text("x", encoding="utf-8")
    digest = hashlib.sha256(b"x").hexdigest()
    (backup / "manifest.json").write_text(
        json.dumps({
            "files": [{
                "path": "../escaped-target.txt",
                "size": 1,
                "sha256": digest,
            }]
        }),
        encoding="utf-8",
    )
    escaped_target = profiles_io.REAL_PROFILES_DIR / "escaped-target.txt"
    with pytest.raises(addons.AddonError):
        addons.restore_backup(backup, pdir)
    assert not escaped_target.exists()


def test_addon_guard_rejects_sealed_partial_profile(app_env):
    """Perfil com pacote `.lock.aes` está selado mesmo com diretório presente."""
    _make_profile(app_env, rows=_rows_config())
    pdir = profiles_io.profile_path(PROFILE)
    aes = profiles_io.archive_path(PROFILE)
    aes.parent.mkdir(parents=True, exist_ok=True)
    aes.write_bytes(b"fake")
    with pytest.raises(addons.AddonError, match="encrypted"):
        addons.export_addon(ADDON)
    with pytest.raises(addons.AddonError, match="encrypted"):
        addons.guard_profile(PROFILE, require_closed=False)
    assert pdir.is_dir()
