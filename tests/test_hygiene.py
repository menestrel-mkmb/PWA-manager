"""Guardas de higiene da auditoria (achados 8, 11 e 13).

Testes estáticos/estruturais: não rodam servidor, só conferem que o código
morto e os padrões inseguros apontados não voltaram.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_dead_public_symbols_removed() -> None:
    """Achado 8: símbolos só de teste ou sem chamador foram removidos."""
    from adapter import warmup
    from pwm import (
        addons,
        desktop,
        firefoxpwa,
        i18n,
        meta,
        oplock,
        profiles_io,
        session,
    )

    dead = {
        session: [
            "secure_lock",
            "restore_profiles",
            "_pack_profile",
            "_unpack_profile",
            "_verify_pack",
            "_tar_manifest",
        ],
        desktop: ["desktop_path"],
        oplock: ["reset_for_tests"],
        firefoxpwa: ["list_profiles_cli"],
        profiles_io: ["clear_scanner_cache"],
        i18n: ["tr_for_request", "DEFAULT_LOCALE", "available_languages"],
        meta: ["JSON_AES_SUFFIX"],
        addons: ["xpi_cache_path", "encode_clone"],
        warmup: ["warmup_pending"],
    }
    leftovers = [
        f"{mod.__name__}.{name}"
        for mod, names in dead.items()
        for name in names
        if hasattr(mod, name)
    ]
    assert leftovers == [], f"audit #8: dead/test-only symbols still exist: {leftovers}"


def test_legacy_phase_scripts_removed() -> None:
    """Achado 11: validadores de fase antigos e cmds.txt foram removidos."""
    legacy = [
        "scripts/validate_phase1.sh",
        "scripts/validate_phase2.sh",
        "scripts/validate_phase3.sh",
        "scripts/validate_phase4.sh",
        "scripts/benchmark_phase5.py",
        "cmds.txt",
    ]
    leftovers = [rel for rel in legacy if (ROOT / rel).exists()]
    assert leftovers == [], f"audit #11: legacy files still exist: {leftovers}"


def test_shell_scripts_do_not_pass_secrets_in_argv() -> None:
    """Achado 13: senha/chave não podem ir em `curl -d` (argv visível em ps)."""
    smoke = (ROOT / "scripts" / "smoke-test.sh").read_text(encoding="utf-8")
    install = (ROOT / "scripts" / "install-service.sh").read_text(
        encoding="utf-8"
    )

    assert '-d "{\\"password\\"' not in smoke, (
        "audit #13: smoke-test.sh passes the password in curl argv"
    )
    assert "--data-binary @-" in smoke, (
        "audit #13: smoke-test.sh should send the login body via stdin"
    )
    assert '-d "$BODY"' not in install, (
        "audit #13: install-service.sh passes the admin password in curl argv"
    )
    assert '-d "{\\"aes_key_b64\\"' not in install, (
        "audit #13: install-service.sh passes the aes key in curl argv"
    )
    assert install.count("--data-binary @-") >= 2, (
        "audit #13: install-service.sh should send login/unlock bodies via stdin"
    )
