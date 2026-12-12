"""Guards do enable-on-boot (docs/plans/enable-on-boot.md)."""

import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pwm import service
from pwm.cli import app

ROOT = Path(__file__).resolve().parents[1]
runner = CliRunner()


def _unit() -> str:
    return (ROOT / "systemd" / "pwa-manager.service").read_text(encoding="utf-8")


def _installer() -> str:
    return (ROOT / "scripts" / "install-service.sh").read_text(encoding="utf-8")


def test_unit_starts_on_login_not_graphical_session():
    unit = _unit()
    assert "WantedBy=default.target" in unit
    assert "WantedBy=graphical-session.target" not in unit
    assert "After=graphical-session.target" not in unit


def test_installer_purges_stale_enablement():
    script = _installer()
    disable = script.index("systemctl --user disable pwa-manager.service")
    enable = script.index("systemctl --user enable pwa-manager.service")
    restart = script.index("systemctl --user restart pwa-manager.service")
    assert disable < enable < restart
    assert "systemctl --user enable --now" not in script, (
        "upgrade precisa reiniciar o processo"
    )


def test_installer_writes_and_removes_autostart():
    script = _installer()
    assert "autostart/pwa-manager.desktop" in script
    assert "Exec=$VENV_BIN/pwm service enable" in script
    assert 'rm -f "$SHIM_DST" "$AUTOSTART_DST"' in script


class FakeSystemctl:
    def __init__(
        self,
        fragment: Path | None,
        *,
        enabled: str = "enabled",
        active: str = "inactive",
        start_ok: bool = True,
    ):
        self.fragment = fragment
        self.enabled = enabled
        self.active = active
        self.start_ok = start_ok
        self.calls: list[list[str]] = []

    def __call__(self, cmd: list[str]) -> subprocess.CompletedProcess[str]:
        self.calls.append(cmd)
        if cmd[0] == "loginctl":
            return subprocess.CompletedProcess(cmd, 0, "yes\n", "")
        sub = cmd[2]
        if sub == "daemon-reload":
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if sub == "show":
            if self.fragment is None:
                return subprocess.CompletedProcess(cmd, 1, "", "Unit not found")
            return subprocess.CompletedProcess(cmd, 0, f"{self.fragment}\n", "")
        if sub == "is-enabled":
            code = 0 if self.enabled == "enabled" else 1
            return subprocess.CompletedProcess(cmd, code, f"{self.enabled}\n", "")
        if sub == "enable":
            self.enabled = "enabled"
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if sub == "is-active":
            code = 0 if self.active == "active" else 3
            return subprocess.CompletedProcess(cmd, code, f"{self.active}\n", "")
        if sub == "reset-failed":
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if sub == "start":
            if self.start_ok:
                self.active = "active"
                return subprocess.CompletedProcess(cmd, 0, "", "")
            return subprocess.CompletedProcess(cmd, 1, "", "boom")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    def subs(self) -> list[str]:
        return [call[2] for call in self.calls if call[0] == "systemctl"]


@pytest.fixture
def unit_file(tmp_path):
    def write(wanted: str = "default.target") -> Path:
        path = tmp_path / "pwa-manager.service"
        path.write_text(
            f"[Service]\nExecStart=/bin/true\n\n[Install]\nWantedBy={wanted}\n",
            encoding="utf-8",
        )
        return path

    return write


@pytest.fixture
def fake_bin(monkeypatch):
    monkeypatch.setattr(service.shutil, "which", lambda name: f"/usr/bin/{name}")


def test_ensure_enables_and_starts(fake_bin, unit_file):
    fake = FakeSystemctl(unit_file(), enabled="disabled")

    result = service.ensure(run=fake)

    assert result.enabled_now
    assert result.started_now
    assert result.enabled == "enabled"
    assert result.active == "active"
    assert result.wanted_by == "default.target"
    assert result.linger == "yes"
    assert fake.subs() == [
        "daemon-reload",
        "show",
        "is-enabled",
        "enable",
        "is-active",
        "reset-failed",
        "start",
        "is-active",
    ]


def test_ensure_is_idempotent(fake_bin, unit_file):
    fake = FakeSystemctl(unit_file(), enabled="enabled", active="active")

    result = service.ensure(run=fake)

    assert not result.enabled_now
    assert not result.started_now
    assert "enable" not in fake.subs()
    assert "start" not in fake.subs()


def test_ensure_rejects_outdated_unit(fake_bin, unit_file):
    fake = FakeSystemctl(unit_file("graphical-session.target"))

    with pytest.raises(service.ServiceError, match="default.target"):
        service.ensure(run=fake)

    assert "enable" not in fake.subs()
    assert "start" not in fake.subs()


def test_ensure_reports_missing_unit(fake_bin):
    fake = FakeSystemctl(None)

    with pytest.raises(service.ServiceError, match="install-service.sh"):
        service.ensure(run=fake)


def test_ensure_reports_start_failure(fake_bin, unit_file):
    fake = FakeSystemctl(unit_file(), start_ok=False)

    with pytest.raises(service.ServiceError, match="journalctl"):
        service.ensure(run=fake)


def test_cli_service_enable_prints_status(monkeypatch):
    result = service.ServiceResult(
        enabled="enabled",
        active="active",
        wanted_by="default.target",
        linger="yes",
        enabled_now=False,
        started_now=False,
    )
    monkeypatch.setattr(service, "ensure", lambda: result)
    monkeypatch.setattr(service, "log_to_journal", lambda summary: None)

    out = runner.invoke(app, ["service", "enable"])

    assert out.exit_code == 0, out.output
    assert "default.target" in out.output
    assert "active" in out.output


def test_cli_service_enable_reports_outdated_unit(monkeypatch):
    def boom():
        raise service.ServiceError("run scripts/install-service.sh to refresh")

    monkeypatch.setattr(service, "ensure", boom)

    out = runner.invoke(app, ["service", "enable"])

    assert out.exit_code == 1, out.output
    assert "install-service.sh" in out.output


def test_service_command_never_escalates():
    source = (ROOT / "pwm" / "service.py").read_text(encoding="utf-8")
    assert "sudo" not in source
    assert "shell=True" not in source
    assert "enable-linger" not in source
