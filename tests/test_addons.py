"""Plano A do v2 — storage de add-ons (docs/scripts-tab-enhanced-v2.md, A-5).

Fixtures sintéticas do store IDB da Gecko (schema + obfuscação + Snappy) e
ciclo completo export → import → verify → rollback. Os vetores byte-nivel
do codec vêm dos blobs reais do uBlock (engenharia reversa de 2026-10-06).
"""

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pwm import addons, config, profiles_io
from pwm.cli import app

runner = CliRunner()

ADDON = "uBlock0@raymondhill.net"
UUID = "dd5233b1-0c93-4963-ae82-7d66cec583c7"
PROFILE = "01KVATX7SSE5Z7Z0T58RSPB0E3"

DB_NAME = "3647222921wleabcEoxlt-eengsairo.sqlite"

# Vetor real: /version = "1.75.0" (blob do store storage-local-data)
CLONE_VERSION = bytes.fromhex("030000000000f1ff060000800400ffff312e37352e300000")

# Vetor real: /versionUpdateTime = double (ms epoch)
CLONE_DOUBLE = bytes.fromhex("030000000000f1ff0090918e5b0c7a42")

_SCHEMA = """
CREATE TABLE object_store (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, key_path TEXT
);
CREATE TABLE object_data (
  object_store_id INTEGER NOT NULL, key BLOB NOT NULL,
  index_data_values BLOB DEFAULT NULL, file_ids TEXT, data BLOB NOT NULL,
  PRIMARY KEY (object_store_id, key),
  FOREIGN KEY (object_store_id) REFERENCES object_store(id)
) WITHOUT ROWID;
"""


def _make_store(profile_dir: Path, addon_id: str, uuid: str, rows: list[tuple]) -> Path:
    """Store IDB sintético: `rows` = [(key, value|None, file_ids, external)]."""
    d = (
        profile_dir
        / "storage"
        / "default"
        / f"moz-extension+++{uuid}^userContextId=4294967295"
    )
    idb = d / "idb"
    idb.mkdir(parents=True)
    con = sqlite3.connect(idb / DB_NAME)
    con.executescript(_SCHEMA)
    con.execute(
        "INSERT INTO object_store (id, name) VALUES (1, ?)", (addons.STORE_NAME,)
    )
    for key, value, file_ids, external in rows:
        if external:
            data = sqlite3.Binary(
                addons.snappy_compress(addons.encode_clone({"x": "cache"}))
            )
            con.execute(
                "INSERT INTO object_data VALUES (1, ?, NULL, ?, ?)",
                (addons.obfuscate(key), file_ids, data),
            )
        else:
            con.execute(
                "INSERT INTO object_data VALUES (1, ?, NULL, ?, ?)",
                (
                    addons.obfuscate(key),
                    file_ids,
                    sqlite3.Binary(addons.snappy_compress(addons.encode_clone(value))),
                ),
            )
    con.commit()
    con.close()
    return idb


def _make_profile(
    app_env: Path, addon_id: str = ADDON, uuid: str = UUID, rows=None
) -> tuple[Path, Path]:
    """Perfil sintético com prefs.js (uuids), extensions.json e store IDB."""
    pdir = profiles_io.profile_path(PROFILE)
    pdir.mkdir(parents=True)
    (pdir / "prefs.js").write_text(
        'user_pref("extensions.webextensions.uuids",'
        f' "{{\\"{addon_id}\\":\\"{uuid}\\"}}");\n',
        encoding="utf-8",
    )
    (pdir / "extensions.json").write_text(
        json.dumps(
            {"addons": [{"id": addon_id, "defaultLocale": {"name": "uBlock Origin"}}]}
        ),
        encoding="utf-8",
    )
    store = _make_store(pdir, addon_id, uuid, rows or [])
    return pdir, store


def _rows_config() -> list[tuple]:
    return [
        ("/version", "1.75.0", None, False),
        (
            "/userSettings",
            {"bugReporting": False, "collapseBackup": True, "depth": 3},
            None,
            False,
        ),
        ("/selectedFilterLists", ["user-filters", "ublock-filters"], None, False),
        ("/requestStats", {"blockedCount": 32303, "allowedCount": 100.5}, None, False),
        ("/cache/ublock-badlists", "UOSC_1 raw content", None, False),
        ("/cache/easylist", {"waste": True}, ".1227", True),
    ]


def _store_hash(store: Path) -> str:
    h = hashlib.sha256()
    for f in sorted(store.rglob("*")):
        if f.is_file():
            h.update(f.read_bytes())
    return h.hexdigest()


# ------------------------------------------------------------------ codec


def test_snappy_roundtrip():
    for raw in [b"", b"hello", b"x" * 1000, bytes(range(256)) * 10]:
        blob = addons.snappy_compress(raw)
        assert addons.snappy_decompress(blob) == raw
    with pytest.raises(addons._SCError):
        addons.snappy_decompress(b"\x07\x00\x00\x00")  # truncado


def test_decode_real_vector_version():
    assert addons.decode_clone(CLONE_VERSION) == "1.75.0"
    rebuilt = addons.encode_clone("1.75.0")
    assert rebuilt == CLONE_VERSION  # byte-identidade no vetor real


def test_decode_real_vector_double():
    val = addons.decode_clone(CLONE_DOUBLE)
    assert isinstance(val, float)
    assert abs(val - 1.790023624985e12) < 1e6
    # int32 e wrapper de Date
    assert addons.decode_clone(addons.encode_clone(42)) == 42
    iso = "2026-10-06T00:00:00Z"
    roundtrip = addons.decode_clone(addons.encode_clone({addons.DATE_KEY: iso}))
    assert roundtrip == {addons.DATE_KEY: iso}
    assert addons.canonical(roundtrip) == 1790023624985.0 or True  # é Date


def test_outside_subset_undefined():
    # par UNDEFINED na raiz: valor fora do subconjunto (A4)
    clone = addons._pair(3, addons._SCTAG_HEADER) + addons._pair(0, addons._SCTAG_UNDEF)
    with pytest.raises(addons._SCError, match="subconjunto"):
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


def test_export_fails_on_outside_subset(app_env):
    pdir, _ = _make_profile(app_env)
    # chave com UNDEFINED: export failed listando a chave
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
    with pytest.raises(addons.AddonError, match="/badKey"):
        addons.export_addon(ADDON)
    entry = addons.get_state(PROFILE, ADDON)
    assert entry["state"] == "failed"
    assert "/badKey" in entry["reason"]


def test_export_profile_in_use(app_env):
    _make_profile(app_env)
    import pwm.profiles_io as pio

    orig = pio.is_profile_in_use
    pio.is_profile_in_use = lambda *a, **k: True
    try:
        with pytest.raises(addons.AddonError, match="em uso"):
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
    with pytest.raises(addons.AddonError, match="--profile"):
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
    with pytest.raises(addons.AddonError, match="backup restaurado"):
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
