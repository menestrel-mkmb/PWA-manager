import json
import os
import stat

from db_helpers import add_persona, add_site, init_db, make_profile
from typer.testing import CliRunner

from pwm import config, external
from pwm import desktop as desktop_mod
from pwm.cli import app

runner = CliRunner()


def test_init_fresh_bootstraps_everything(app_env):
    """Fase 2: instalação nova pede a senha mestra ANTES do admin e cria o
    vault + DB já cifrado em repouso."""
    result = runner.invoke(
        app, ["init"],
        input="master-pass\nmaster-pass\nadmin-pass\nadmin-pass\n",
    )
    assert result.exit_code == 0, result.output
    assert "Vault created, database encrypted at rest" in result.output
    env_file = app_env.parent / ".env"
    assert "ADMIN_PASSWORD_HASH=$2b$" in env_file.read_text()
    assert (app_env / "persona_manager.db").exists()
    # DB em repouso é SQLCipher (header ≠ SQLite plaintext)
    from pwm.db import db_file_encrypted

    assert db_file_encrypted()


def test_init_env_owner_only(app_env):
    """Hash bcrypt é alvo de brute-force offline: .env deve ficar 0600."""
    runner.invoke(
        app, ["init"],
        input="master-pass\nmaster-pass\nadmin-pass\nadmin-pass\n",
    )
    env_file = app_env.parent / ".env"
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600


def test_init_hardens_preexisting_loose_env(app_env):
    """Self-healing: init deve endurecer .env pré-existente permissivo."""
    env_file = app_env.parent / ".env"
    env_file.write_text("ADMIN_PASSWORD_HASH=$2b$12$fixedhash\n")
    os.chmod(env_file, 0o664)
    config.get_settings.cache_clear()

    # Senha mestra é novidade da Fase 2 (cofre novo) — a de admin NÃO é pedida
    result = runner.invoke(app, ["init"], input="master-pass\nmaster-pass\n")
    assert result.exit_code == 0, result.output
    assert "Set the admin password" not in result.output
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600
    assert env_file.read_text() == "ADMIN_PASSWORD_HASH=$2b$12$fixedhash\n"


def test_init_second_run_preserves_hash(app_env):
    env_file = app_env.parent / ".env"
    env_file.write_text("ADMIN_PASSWORD_HASH=$2b$12$fixedhash\n")
    config.get_settings.cache_clear()

    result = runner.invoke(app, ["init"], input="master-pass\nmaster-pass\n")
    assert result.exit_code == 0, result.output
    assert "Set the admin password" not in result.output
    assert env_file.read_text() == "ADMIN_PASSWORD_HASH=$2b$12$fixedhash\n"


def test_crypto_command_smoke():
    result = runner.invoke(app, ["crypto-test"])
    assert result.exit_code == 0, result.output
    assert "OK" in result.output


# ------------------------------------------------------------------ Fase 2


def test_merge_command_smoke(app_env):
    init_db()
    add_persona("p1")

    result = runner.invoke(app, ["merge"])

    assert result.exit_code == 0, result.output
    out = app_env / "config.complete.json"
    assert out.exists()
    assert '"personas"' in out.read_text()


def test_sync_command_consistent(app_env):
    init_db()

    result = runner.invoke(app, ["sync"])

    assert result.exit_code == 0, result.output
    assert "consistente" in result.output.lower()


def test_sync_command_reports_anomaly(app_env):
    init_db()
    make_profile(app_env / "profiles", "unmanaged")

    result = runner.invoke(app, ["sync"])

    assert "unmanaged_decrypted" in result.output


def test_desktop_toggle_cli(app_env):
    init_db()
    add_site("app.x")
    (desktop_mod.APPS_DIR / "app.x.desktop").write_text("[Desktop Entry]\n")

    result = runner.invoke(app, ["desktop", "toggle", "app.x"])

    assert result.exit_code == 0, result.output
    assert (desktop_mod.APPS_DIR / "app.x.deskcrypt").exists()


def test_profile_edit_cli_set_pref(app_env):
    init_db()
    make_profile(app_env / "profiles", "p1")

    result = runner.invoke(
        app,
        ["profile", "edit", "p1", "--set", "browser.foo=true", "--set", "title=Olá"],
    )

    assert result.exit_code == 0, result.output
    content = (app_env / "profiles" / "p1" / "user.js").read_text()
    assert 'user_pref("browser.foo", true);' in content
    assert 'user_pref("title", "Olá");' in content


def test_lock_cli_encrypts_profiles(app_env):
    from db_helpers import add_site

    from pwm import profiles_io
    from pwm.db import get_connection

    init_db()
    # Fase 7: lock global opera nos profiles reais
    for pid in ("p1", "p2"):
        d = profiles_io.profile_path(pid)
        d.mkdir(parents=True)
        (d / "user.js").write_text(f'pref("{pid}", 1);\n')
        add_site(pid)
    with get_connection() as conn:
        conn.execute("UPDATE sites SET profile_id = app_id")

    result = runner.invoke(app, ["lock"], input="pw123\n")

    assert result.exit_code == 0, result.output
    assert (app_env / "real-profiles" / "p1.aes").exists()
    assert (app_env / "real-profiles" / "p2.aes").exists()
    assert not profiles_io.profile_path("p1").exists()
    assert "criptografados" in result.output


# ------------------------------------------------------------------ Aba Scripts


def test_script_list_cli_seeds(app_env):
    init_db()

    result = runner.invoke(app, ["script", "list"])

    assert result.exit_code == 0, result.output
    assert "seed-permissoes" in result.output
    assert "seed-cache-50mb" in result.output


def test_script_create_and_show_cli(app_env):
    init_db()

    result = runner.invoke(
        app,
        [
            "script",
            "create",
            "Meu script",
            "--description",
            "descrição",
            "--pref",
            "browser.cache.disk.capacity=51200",
            "--pref",
            "media.autoplay.default=5",
            "--pref",
            "dom.security.https_only_mode=true",
        ],
    )

    assert result.exit_code == 0, result.output
    assert "Script criado" in result.output

    sid = result.output.split()[-1]
    result = runner.invoke(app, ["script", "show", sid])
    assert result.exit_code == 0, result.output
    assert "template:" in result.output


def test_script_create_cli_rejects_invalid_pref(app_env):
    init_db()

    result = runner.invoke(
        app, ["script", "create", "Bad", "--pref", "k=notanumber=also"]
    )

    # key com '=' vira pref com chave 'k' e valor texto: aceito (pref é texto)
    assert result.exit_code == 0, result.output

    result = runner.invoke(app, ["script", "create", "Sem pref"])

    assert result.exit_code == 1
    assert "ao menos uma pref" in result.output


def test_script_apply_remove_cli(app_env):
    from db_helpers import add_site

    from pwm import profiles_io

    init_db()
    make_profile(profiles_io.REAL_PROFILES_DIR, "profile-site1")
    add_site("site1", name="Site 1")

    sid = runner.invoke(
        app, ["script", "create", "X", "--pref", "browser.k.k=1"]
    ).output.split()[-1]

    result = runner.invoke(app, ["script", "apply", sid, "--site", "site1"])
    assert result.exit_code == 0, result.output
    assert "Aplicado: 1 site(s)" in result.output
    content = (profiles_io.REAL_PROFILES_DIR / "profile-site1" / "user.js").read_text()
    assert 'user_pref("browser.k.k", 1);' in content

    # alvo desconhecido é pulado com razão, sem derrubar o lote
    result = runner.invoke(app, ["script", "apply", sid, "--site", "ghost"])
    assert result.exit_code == 0, result.output
    assert "site desconhecido" in result.output

    result = runner.invoke(app, ["script", "remove", sid, "--all"])
    assert result.exit_code == 0, result.output
    assert "browser.k.k" not in (
        profiles_io.REAL_PROFILES_DIR / "profile-site1" / "user.js"
    ).read_text()

    result = runner.invoke(app, ["script", "delete", sid])
    assert result.exit_code == 0, result.output
    result = runner.invoke(app, ["script", "delete", sid])
    assert result.exit_code == 1
    assert "não encontrado" in result.output


def test_script_apply_cli_requires_target(app_env):
    init_db()
    sid = runner.invoke(
        app, ["script", "create", "X", "--pref", "a.b=1"]
    ).output.split()[-1]

    result = runner.invoke(app, ["script", "apply", sid])

    assert result.exit_code == 1
    assert "--site/--all" in result.output


def test_script_export_import_cli_roundtrip(app_env, tmp_path):
    init_db()
    out = tmp_path / "scripts.json"

    result = runner.invoke(app, ["script", "export", str(out)])
    assert result.exit_code == 0, result.output
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["format"] == "pwm-scripts"
    assert {s["id"] for s in payload["scripts"]} == {
        "seed-permissoes", "seed-cache-50mb",
    }

    runner.invoke(app, ["script", "delete", "seed-permissoes"])
    runner.invoke(app, ["script", "delete", "seed-cache-50mb"])
    result = runner.invoke(app, ["script", "import", str(out)])
    assert result.exit_code == 0, result.output
    assert "criados=2" in result.output

    # merge idempotente: segunda importação só atualiza
    result = runner.invoke(app, ["script", "import", str(out)])
    assert result.exit_code == 0, result.output
    assert "criados=0" in result.output and "atualizados=2" in result.output


def test_script_export_stdout_cli(app_env):
    init_db()

    result = runner.invoke(app, ["script", "export", "-"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["format"] == "pwm-scripts"
    assert len(payload["scripts"]) == 2


def test_script_import_replace_cli(app_env, tmp_path):
    init_db()
    out = tmp_path / "scripts.json"
    runner.invoke(app, ["script", "export", str(out)])
    runner.invoke(app, ["script", "create", "Extra", "--pref", "a.b=1"])

    result = runner.invoke(app, ["script", "import", str(out), "--replace"])

    assert result.exit_code == 0, result.output
    assert "removidos=1" in result.output
    from pwm.scripts import list_scripts

    assert {s["id"] for s in list_scripts()} == {
        "seed-permissoes", "seed-cache-50mb",
    }


def test_script_import_errors_cli(app_env, tmp_path):
    init_db()

    result = runner.invoke(app, ["script", "import", str(tmp_path / "nope.json")])
    assert result.exit_code == 1
    assert "não encontrado" in result.output

    bad = tmp_path / "bad.json"
    bad.write_text("{nao é json", encoding="utf-8")
    result = runner.invoke(app, ["script", "import", str(bad)])
    assert result.exit_code == 1
    assert "JSON inválido" in result.output

    invalid = tmp_path / "invalid.json"
    invalid.write_text(
        json.dumps(
            {
                "format": "pwm-scripts",
                "version": 1,
                "scripts": [{"title": "", "prefs": [{"key": "a", "value": 1}]}],
            }
        ),
        encoding="utf-8",
    )
    result = runner.invoke(app, ["script", "import", str(invalid)])
    assert result.exit_code == 1
    assert "título" in result.output


def test_script_doctor_cli_exit_codes(app_env):
    from pwm import profiles_io

    root = profiles_io.REAL_PROFILES_DIR
    prof = root / "PROF1"
    prof.mkdir()
    (prof / "user.js").write_text('user_pref("a", 1);\n', encoding="utf-8")

    result = runner.invoke(app, ["script", "doctor"])
    assert result.exit_code == 0, result.output
    assert "Nenhum conflito" in result.output

    (prof / "user.js").write_text(
        'user_pref("a", 1);\nuser_pref("a", 2);\n', encoding="utf-8"
    )
    result = runner.invoke(app, ["script", "doctor"])
    assert result.exit_code == 1, result.output
    assert "PROF1" in result.output and "chave(s) conflituosa(s)" in result.output

    # filtro: perfil que não existe = limpo (template fora com --profile)
    result = runner.invoke(app, ["script", "doctor", "--profile", "NAOEXISTE"])
    assert result.exit_code == 0, result.output


# ------------------------------------------- backup portátil de personas


def test_persona_export_import_cli_roundtrip(app_env, tmp_path):
    init_db()
    add_persona("trab", "Trabalho", enabled=True, sort=1)
    add_persona("pessoal", "Pessoal", enabled=False, sort=2)
    add_persona("all", "Todos os sites", enabled=True, sort=0)
    add_site("site-a", "Site A")
    from pwm.db import get_connection

    with get_connection() as conn:
        conn.execute(
            "INSERT INTO persona_sites (persona_id, app_id) VALUES ('trab','site-a')"
        )
    out = tmp_path / "pwm-personas.json"

    result = runner.invoke(app, ["persona", "export", str(out)])
    assert result.exit_code == 0, result.output
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["format"] == "pwm-personas" and payload["version"] == 1
    assert {p["id"] for p in payload["personas"]} == {"trab", "pessoal"}
    assert "all" not in {p["id"] for p in payload["personas"]}
    assert payload["all_enabled"] is True
    assert {s["app_id"] for s in payload["sites"]} == {"site-a"}

    with get_connection() as conn:
        conn.execute("DELETE FROM persona_sites")
        conn.execute("DELETE FROM personas WHERE id != 'all'")
        conn.execute("DELETE FROM sites")
    result = runner.invoke(app, ["persona", "import", str(out)])
    assert result.exit_code == 0, result.output
    assert "criados=2" in result.output

    # merge idempotente: segunda importação só atualiza
    result = runner.invoke(app, ["persona", "import", str(out)])
    assert result.exit_code == 0, result.output
    assert "criados=0" in result.output and "atualizados=2" in result.output


def test_persona_export_stdout_cli(app_env):
    init_db()
    add_persona("trab", "Trabalho")

    result = runner.invoke(app, ["persona", "export", "-"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["format"] == "pwm-personas"
    assert [p["id"] for p in payload["personas"]] == ["trab"]


def test_persona_export_with_profiles_cli(app_env, tmp_path):
    from pwm import profiles_io
    from pwm.db import get_connection

    init_db()
    add_persona("trab", "Trabalho")
    add_site("site-a", "Site A")
    make_profile(profiles_io.REAL_PROFILES_DIR, "p1")
    with get_connection() as conn:
        conn.execute(
            "UPDATE sites SET profile_id='p1' WHERE app_id='site-a'"
        )
        conn.execute(
            "INSERT INTO persona_sites (persona_id, app_id) VALUES ('trab','site-a')"
        )
    out = tmp_path / "full.json"

    result = runner.invoke(
        app, ["persona", "export", str(out), "--with-profiles"]
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["profiles"] == [
        {"app_id": "site-a", "profile_id": "p1", "state": "decrypted"}
    ]


def test_persona_import_links_plaintext_profile_cli(app_env, tmp_path):
    from pwm import profiles_io
    from pwm.db import get_connection

    init_db()
    make_profile(profiles_io.REAL_PROFILES_DIR, "p1")
    src = tmp_path / "backup.json"
    src.write_text(
        json.dumps(
            {
                "format": "pwm-personas",
                "version": 1,
                "personas": [
                    {"id": "trab", "name": "Trabalho", "site_ids": ["site-a"]}
                ],
                "sites": [
                    {"app_id": "site-a", "name": "A", "url": "https://a"}
                ],
                "profiles": [
                    {"app_id": "site-a", "profile_id": "p1"}
                ],
            }
        ),
        encoding="utf-8",
    )

    result = runner.invoke(app, ["persona", "import", str(src)])

    assert result.exit_code == 0, result.output
    assert "vinculados=1" in result.output
    with get_connection() as conn:
        pid = conn.execute(
            "SELECT profile_id FROM sites WHERE app_id='site-a'"
        ).fetchone()["profile_id"]
    assert pid == "p1"


def test_persona_import_replace_cli(app_env, tmp_path):
    from pwm.db import get_connection

    init_db()
    add_persona("trab", "Trabalho")
    add_persona("pessoal", "Pessoal")
    add_persona("all", "Todos os sites", enabled=True)
    out = tmp_path / "pwm-personas.json"
    runner.invoke(app, ["persona", "export", str(out)])
    add_persona("extra", "Extra")

    result = runner.invoke(app, ["persona", "import", str(out), "--replace"])

    assert result.exit_code == 0, result.output
    assert "removidos=1" in result.output  # extra some; all protegida
    with get_connection() as conn:
        ids = {x["id"] for x in conn.execute("SELECT id FROM personas").fetchall()}
    assert ids == {"trab", "pessoal", "all"}


def test_persona_import_errors_cli(app_env, tmp_path):
    init_db()

    missing = runner.invoke(app, ["persona", "import", "nao-existe.json"])
    assert missing.exit_code == 1
    assert "Arquivo não encontrado" in missing.output

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{nao é json", encoding="utf-8")
    result = runner.invoke(app, ["persona", "import", str(bad_json)])
    assert result.exit_code == 1
    assert "JSON inválido" in result.output

    invalid = tmp_path / "invalid.json"
    invalid.write_text(
        json.dumps(
            {
                "format": "pwm-personas",
                "version": 99,
                "personas": [],
                "sites": [],
            }
        ),
        encoding="utf-8",
    )
    result = runner.invoke(app, ["persona", "import", str(invalid)])
    assert result.exit_code == 1
    assert "Versão não suportada" in result.output


# ---------------------------------------------------- KDE Plasma 6.8: grouping


def _prepare_kde_collision(app_env):
    runtime = external.runtime_dir()
    runtime.mkdir(parents=True, exist_ok=True)
    (runtime / "application.ini").write_text(
        "[App]\nName=LibreWolf\nRemotingName=librewolf\n"
    )
    system_apps = app_env.parent / "system-share" / "applications"
    system_apps.mkdir(parents=True, exist_ok=True)
    system_apps.joinpath("librewolf.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=LibreWolf\n"
        "Exec=/usr/lib/librewolf/librewolf %u\n"
        "StartupWMClass=librewolf\n"
    )
    return system_apps


def test_desktop_doctor_json_reports_collision(app_env):
    _prepare_kde_collision(app_env)

    result = runner.invoke(app, ["desktop", "doctor", "--json"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["runtime_name"] == "librewolf"
    assert payload["needs_fix"] is True
    assert payload["collisions"][0]["desktop_id"] == "librewolf.desktop"


def test_desktop_fix_kde_cli_is_reversible(app_env):
    _prepare_kde_collision(app_env)

    fixed = runner.invoke(app, ["desktop", "fix-kde", "--no-rebuild"])
    assert fixed.exit_code == 0, fixed.output
    target = desktop_mod.APPS_DIR / "librewolf.desktop"
    assert target.exists()
    assert desktop_mod.read_startup_wmclass(target) is None

    restored = runner.invoke(
        app, ["desktop", "fix-kde", "--restore", "--no-rebuild"]
    )
    assert restored.exit_code == 0, restored.output
    assert not target.exists()
