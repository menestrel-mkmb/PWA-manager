"""Fixtures do store IDB sintético (Plano A + addon-tab D-5)."""
import hashlib
import json
import sqlite3
from pathlib import Path

from pwm import addons, profiles_io

ADDON = "uBlock0@raymondhill.net"
UUID = "dd5233b1-0c93-4963-ae82-7d66cec583c7"
PROFILE = "01KVATX7SSE5Z7Z0T58RSPB0E3"
DB_NAME = "3647222921wleabcEoxlt-eengsairo.sqlite"
SYNC_DB_NAME = "storage-sync-v2.sqlite"


def encode_clone(value):
    return addons._pair(3, addons._SCTAG_HEADER) + addons._encode(value)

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
                addons.snappy_compress(encode_clone({"x": "cache"}))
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
                    sqlite3.Binary(addons.snappy_compress(encode_clone(value))),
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




def store_hash(store: Path) -> str:
    return _store_hash(store)


def _make_sync_db(profile_dir: Path, addon_id: str, data: dict, counter: int = 1) -> Path:
    """Fixture do storage.sync: `<profile>/storage-sync-v2.sqlite`."""
    path = profile_dir / SYNC_DB_NAME
    con = sqlite3.connect(path)
    con.executescript(addons._SYNC_SCHEMA)
    con.execute(
        "INSERT OR REPLACE INTO storage_sync_data"
        " (ext_id, data, sync_change_counter) VALUES (?, ?, ?)",
        (addon_id, json.dumps(data, ensure_ascii=False), counter),
    )
    con.commit()
    con.close()
    return path
