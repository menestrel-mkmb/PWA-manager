"""v4: guard de mutações no CLI e recuperação via comandos locais."""
import pytest

from pwm import maintenance


def test_cli_mutation_guard_and_discard(app_env):
    from typer.testing import CliRunner

    from pwm import cli

    runner = CliRunner()
    maintenance.write_marker("failed", operation_id="op-cli")
    r = runner.invoke(cli.app, ["script", "create", "X", "--pref", "a=1"])
    assert r.exit_code == 1
    assert "Manutenção" in r.output

    r = runner.invoke(
        cli.app, ["vault", "discard-pre-switch"], input="DESCARTAR\n"
    )
    assert r.exit_code == 0, r.output
    assert maintenance.read_marker() is None


def test_cli_recovery_reconciles_crash_marker(app_env):
    from db_helpers import init_db
    from typer.testing import CliRunner

    from pwm import cli

    init_db()
    runner = CliRunner()
    maintenance.write_marker("active", operation_id="op-crash")
    try:
        r = runner.invoke(cli.app, ["recovery", "--full-scan", "--strict"])
        assert r.exit_code == 0, r.output
        assert (maintenance.read_marker() or {}).get("state") == "interrupted"
        # Estado de recuperação continua permitindo o scan do ExecStartPre.
        r = runner.invoke(cli.app, ["recovery", "--full-scan"])
        assert r.exit_code == 0, r.output
        # Mutações continuam bloqueadas até resolver/descartar.
        r = runner.invoke(cli.app, ["script", "create", "X", "--pref", "a=1"])
        assert r.exit_code == 1
    finally:
        maintenance.clear_marker()


@pytest.mark.parametrize("argv", [
    ["catalog", "restore"],
    ["profile", "edit", "someid", "--set", "a=1"],
    ["addon", "export", "x@y", "-o", "-"],
    ["addon", "verify", "--profile", "P", "x@y"],
    ["desktop", "toggle", "APPID"],
    ["desktop", "fix-kde", "--no-rebuild"],
])
def test_cli_mutating_commands_respect_maintenance_guard(app_env, argv):
    from typer.testing import CliRunner

    from pwm import cli

    maintenance.write_marker("failed", operation_id="op-cli")
    try:
        r = CliRunner().invoke(cli.app, argv)
        assert r.exit_code == 1, r.output
        assert "Manutenção" in r.output, r.output
    finally:
        maintenance.clear_marker()
