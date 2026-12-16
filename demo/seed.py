"""Cria o sandbox `.demo/` e popula um manager isolado com dados fictícios.

Rodar somente via `demo/run.sh` — o script depende das variáveis
`PWM_DATA_DIR`, `PWM_EXTERNAL_HOME` e `PWM_ENV_FILE` apontando para `.demo/`.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from pwm import config, db, desktop, external, profiles_io, vault
from pwm.db import get_connection
from pwm.effective import converge_state
from pwm.merge import publish_config
from pwm.personas import import_personas

PASSWORD = "pwa-demo-2026"
FIXTURES = {
    "en-US": "personas.enus.json",
    "pt-BR": "personas.ptbr.json",
}
ADDON_PERSONA_IDS = {
    "en-US": "family",
    "pt-BR": "familiar",
}
EXPECTED_SITES = 29
EXPECTED_PERSONAS = 7
EXPECTED_PROFILES = 29
ADDON_ID = "uBlock0@raymondhill.net"
ADDON_NAME = "uBlock Origin"


def _fail(message: str) -> None:
    raise SystemExit(f"demo seed: {message}")


def _demo_lang() -> str:
    lang = os.environ.get("PWM_DEMO_LANG", "en-US")
    if lang not in FIXTURES:
        _fail(f"idioma do demo não suportado: {lang} (use en-US ou pt-BR)")
    return lang


def _fixture_path() -> Path:
    return Path(__file__).resolve().parent / FIXTURES[_demo_lang()]


def _addon_persona(payload: dict) -> dict | None:
    persona_id = ADDON_PERSONA_IDS[_demo_lang()]
    return next((p for p in payload["personas"] if p.get("id") == persona_id), None)


def _under_demo(path: Path, demo_root: Path) -> bool:
    try:
        return Path(path).resolve().is_relative_to(demo_root)
    except OSError:
        return False


def _assert_paths(demo_root: Path) -> None:
    repo_root = Path(config.BASE_DIR).resolve()
    expected = (repo_root / ".demo").resolve()
    if demo_root != expected:
        _fail(f"raiz do demo inesperada: {demo_root} (esperado {expected})")
    if not external.external_home_declared():
        _fail("PWM_EXTERNAL_HOME não declarado — abortando para não tocar no host")
    if external.is_authorized():
        _fail("PWM_HOST_STORES=1 presente — remova antes de rodar o demo")

    paths: dict[str, Path] = {
        "DATA_DIR": config.DATA_DIR,
        "PROFILES_DIR": config.PROFILES_DIR,
        "BACKUP_DIR": config.BACKUP_DIR,
        "DB_PATH": config.DB_PATH,
        "ENV_FILE": config.ENV_FILE,
        "VAULT_PATH": config.VAULT_PATH,
        "SENTINEL_PATH": config.SENTINEL_PATH,
        "REAL_ARCHIVE_DIR": config.REAL_ARCHIVE_DIR,
        "LIVE_CONFIG_PATH": config.LIVE_CONFIG_PATH,
        "REAL_PROFILES_DIR": profiles_io.REAL_PROFILES_DIR,
        "APPS_DIR": desktop.APPS_DIR,
        **{f"store:{k}": v for k, v in external.store_paths().items()},
    }
    escaped = [f"{name}={path}" for name, path in paths.items()
               if not _under_demo(path, demo_root)]
    if escaped:
        _fail("caminhos fora de .demo/: " + ", ".join(escaped))


def _load_fixture() -> dict:
    fixture_path = _fixture_path()
    try:
        payload = json.loads(fixture_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        _fail(f"fixture ilegível ({fixture_path}): {e}")
    if payload.get("format") != "pwm-personas" or payload.get("version") != 1:
        _fail("fixture precisa ser envelope pwm-personas v1")
    sites = payload.get("sites") or []
    personas = payload.get("personas") or []
    app_ids = [s.get("app_id") for s in sites]
    if len(sites) != EXPECTED_SITES or len(set(app_ids)) != EXPECTED_SITES:
        _fail(f"fixture deve ter {EXPECTED_SITES} sites únicos")
    if len(personas) != EXPECTED_PERSONAS:
        _fail(f"fixture deve ter {EXPECTED_PERSONAS} personas")
    known = set(app_ids)
    for persona in personas:
        missing = set(persona.get("site_ids") or []) - known
        if missing:
            _fail(f"persona {persona.get('id')} referencia sites ausentes: {missing}")
    return payload


def _profile_id(app_id: str) -> str:
    return "prof-" + app_id.removeprefix("demo-")


def _write_fake_firefoxpwa(payload: dict) -> None:
    catalog_path = external.firefoxpwa_config_path()
    real_profiles = profiles_io.REAL_PROFILES_DIR
    apps_dir = desktop.APPS_DIR
    for path in (catalog_path, real_profiles, apps_dir):
        external.assert_writable(path)
    apps_dir.mkdir(parents=True, exist_ok=True)

    catalog: dict = {"sites": {}, "profiles": {}}
    for site in payload["sites"]:
        app_id = site["app_id"]
        name = site["name"]
        url = site["url"]
        pid = _profile_id(app_id)
        catalog["sites"][app_id] = {
            "ulid": app_id,
            "profile": pid,
            "config": {
                "name": name,
                "document_url": url,
                "icon_url": site.get("icon_url") or "",
            },
            "manifest": {
                "name": name,
                "start_url": url,
                "icons": [],
            },
        }
        catalog["profiles"][pid] = {
            "ulid": pid,
            "name": name,
            "description": None,
            "sites": [app_id],
        }

        profile_dir = real_profiles / pid
        (profile_dir / "storage" / "default").mkdir(parents=True, exist_ok=True)
        (profile_dir / "prefs.js").write_text(
            f'// demo profile for {app_id}\n', encoding="utf-8"
        )
        (profile_dir / "times.json").write_text(
            json.dumps({"created": 0, "firstUse": 0}) + "\n", encoding="utf-8"
        )

        launcher = apps_dir / f"FFPWA-{app_id}.desktop"
        launcher.write_text(
            "[Desktop Entry]\n"
            f"Name={name}\n"
            f"Exec=firefoxpwa site launch {app_id}\n"
            "Type=Application\n"
            f"StartupWMClass=FFPWA-{app_id}\n",
            encoding="utf-8",
        )
        os.chmod(launcher, 0o644)

    catalog_path.parent.mkdir(parents=True, exist_ok=True)
    catalog_path.write_text(
        json.dumps(catalog, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    os.chmod(catalog_path, 0o600)

    bin_dir = Path(config.DATA_DIR).resolve().parent / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    stub = bin_dir / "firefoxpwa"
    profile_ids = "\n".join(
        _profile_id(s["app_id"]) for s in payload["sites"]
    )
    stub.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "profile" ] && [ "$2" = "list" ]; then\n'
        "  cat <<'EOF'\n"
        f"{profile_ids}\n"
        "EOF\n"
        "  exit 0\n"
        "fi\n"
        'echo "firefoxpwa demo stub"\n'
        "exit 0\n",
        encoding="utf-8",
    )
    os.chmod(stub, 0o755)


def _setup_crypto_and_db() -> bytes:
    config.ensure_directories()
    vault.load_or_create_vault()
    key = vault.derive_vault_key(PASSWORD.encode())
    db_key = db.derive_db_key(key)
    if config.DB_PATH.exists() and not db.key_opens_database(db_key):
        _fail("DB existente não abre com a senha do demo — use demo/run.sh")
    db.set_database_key(db_key)
    db.initialize_db()
    if vault.sentinel_exists():
        if not vault.verify_sentinel(key):
            _fail("sentinela existente não corresponde à senha do demo")
    else:
        vault.create_sentinel(key)
    config.overwrite_admin_hash(PASSWORD)
    return key


def _seed_fake_addon(payload: dict) -> None:
    """Instala o uBlock Origin fake nos perfis da persona de add-on."""
    from pwm.addons import installed_uuid, seed_install

    familiar = _addon_persona(payload)
    if not familiar:
        expected = ADDON_PERSONA_IDS[_demo_lang()]
        _fail(f"fixture sem persona {expected} para semear o add-on fake")
    for app_id in familiar["site_ids"]:
        profile_id = _profile_id(app_id)
        if installed_uuid(profile_id, ADDON_ID) is None:
            seed_install(profile_id, ADDON_ID)
        ext = profiles_io.profile_path(profile_id) / "extensions.json"
        ext.write_text(
            json.dumps(
                {"addons": [{
                    "id": ADDON_ID,
                    "defaultLocale": {"name": ADDON_NAME},
                }]},
                ensure_ascii=False,
            ) + "\n",
            encoding="utf-8",
        )


def _validate_final_state(payload: dict) -> None:
    from pwm.addons import installed_uuid

    with get_connection() as conn:
        personas = conn.execute("SELECT COUNT(*) FROM personas").fetchone()[0]
        sites = conn.execute("SELECT COUNT(*) FROM sites").fetchone()[0]
        profiles = conn.execute(
            "SELECT COUNT(DISTINCT profile_id) FROM sites"
        ).fetchone()[0]
        without_real = conn.execute(
            "SELECT COUNT(*) FROM sites s WHERE NOT EXISTS ("
            "  SELECT 1 FROM persona_sites ps"
            "  WHERE ps.app_id = s.app_id AND ps.persona_id != 'all'"
            ")"
        ).fetchone()[0]
        all_links = conn.execute(
            "SELECT COUNT(*) FROM persona_sites WHERE persona_id = 'all'"
        ).fetchone()[0]
        rows = conn.execute(
            "SELECT app_id, profile_id FROM sites"
        ).fetchall()

    if personas != EXPECTED_PERSONAS + 1:
        _fail(f"esperadas {EXPECTED_PERSONAS + 1} personas, encontradas {personas}")
    if sites != EXPECTED_SITES:
        _fail(f"esperados {EXPECTED_SITES} sites, encontrados {sites}")
    if profiles != EXPECTED_PROFILES:
        _fail(f"esperados {EXPECTED_PROFILES} perfis, encontrados {profiles}")
    if without_real:
        _fail(f"{without_real} site(s) sem persona real")
    if all_links:
        _fail(f"{all_links} vínculo(s) redundante(s) no balde all")
    missing_dirs = [
        r["profile_id"] for r in rows
        if not (profiles_io.REAL_PROFILES_DIR / r["profile_id"]).is_dir()
    ]
    if missing_dirs:
        _fail(f"diretórios de perfil ausentes: {missing_dirs}")
    if any(config.REAL_ARCHIVE_DIR.glob("*.aes")):
        _fail("encontrado .aes em real-profiles após seed")
    familiar = _addon_persona(payload)
    familiar_pids = [_profile_id(s) for s in (familiar or {}).get("site_ids", [])]
    missing_addon = [
        pid for pid in familiar_pids if installed_uuid(pid, ADDON_ID) is None
    ]
    if missing_addon:
        _fail(f"add-on fake ausente nos perfis: {missing_addon}")


def main() -> None:
    data_dir = os.environ.get("PWM_DATA_DIR")
    if not data_dir:
        _fail("PWM_DATA_DIR não definido")
    demo_root = Path(data_dir).resolve().parent
    _assert_paths(demo_root)
    payload = _load_fixture()
    _write_fake_firefoxpwa(payload)

    key = _setup_crypto_and_db()
    try:
        from adapter.routes.system import _import_sites_from_config

        imported = _import_sites_from_config()
        if imported.get("error"):
            _fail(f"import do config falhou: {imported['error']}")
        import_personas(payload, replace=True, key=key)
        with get_connection() as conn:
            conn.execute(
                "DELETE FROM persona_sites"
                " WHERE persona_id = 'all'"
                " AND app_id IN ("
                "   SELECT app_id FROM persona_sites WHERE persona_id != 'all'"
                " )"
            )
            persona_ids = [
                r["id"] for r in conn.execute("SELECT id FROM personas").fetchall()
            ]
        for persona_id in persona_ids:
            (config.PROFILES_DIR / persona_id).mkdir(parents=True, exist_ok=True)
        publish_config()
        report = converge_state(key)
        if report.locked or report.unlocked or report.failed or report.pending:
            _fail(
                "reconciliação inicial inesperada: "
                f"locked={report.locked} unlocked={report.unlocked} "
                f"failed={report.failed} pending={report.pending}"
            )
        _seed_fake_addon(payload)
        _validate_final_state(payload)
    finally:
        db.clear_database_key()

    lang = _demo_lang()
    print("demo pronto (dados fictícios)")
    print(f"  demo:      {demo_root}")
    print(f"  senha:     {PASSWORD}")
    print(f"  idioma:    {lang}")
    print(f"  personas:  {EXPECTED_PERSONAS + 1} (inclui All)")
    print(f"  sites:     {EXPECTED_SITES}")
    print(f"  perfis:    {EXPECTED_PROFILES}")
    print(f"  add-on:    {ADDON_NAME}")


if __name__ == "__main__":
    main()
