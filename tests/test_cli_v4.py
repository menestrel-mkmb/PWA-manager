"""v4: guard de mutações no CLI e recuperação via comandos locais."""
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
