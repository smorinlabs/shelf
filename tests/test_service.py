"""shelf service: a macOS LaunchAgent that keeps the user library served at login."""

import plistlib
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from shelf.cli import service_cmd
from shelf.cli.main import cli

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="launchd is macOS-only")


def run(args):
    return CliRunner().invoke(cli, args)


@pytest.fixture
def launchctl(monkeypatch, tmp_path):
    """Fake launchctl, and a throwaway HOME so no test touches the real ~/Library."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    calls: list[list[str]] = []

    def fake(args, **_kw):
        calls.append(list(args))

        class Done:
            returncode = 0
            stdout = ""
            stderr = ""

        return Done()

    monkeypatch.setattr(service_cmd.subprocess, "run", fake)
    return calls


def test_plist_serves_the_user_library_without_a_browser():
    data = plistlib.loads(service_cmd.plist_bytes("/opt/bin/shelf", Path("/tmp/c.log")))
    assert data["Label"] == service_cmd.LABEL
    assert data["ProgramArguments"] == [
        "/opt/bin/shelf",
        "open",
        "--scope",
        "user",
        "--no-browser",
    ]
    assert data["RunAtLoad"] is True
    # restart only after a crash: a second copy that finds the port served exits 0 and stays down
    assert data["KeepAlive"] == {"SuccessfulExit": False}
    assert data["StandardOutPath"] == data["StandardErrorPath"] == "/tmp/c.log"


def test_install_writes_the_agent_and_loads_it(isolated_env, launchctl):
    r = run(["service", "install"])
    assert r.exit_code == 0, r.output
    plist = service_cmd.plist_path()
    assert plist.is_file()
    assert plistlib.loads(plist.read_bytes())["Label"] == service_cmd.LABEL
    assert any(c[:2] == ["launchctl", "bootstrap"] and c[-1] == str(plist) for c in launchctl)


def test_uninstall_unloads_and_removes_the_agent(isolated_env, launchctl):
    assert run(["service", "install"]).exit_code == 0
    r = run(["service", "uninstall"])
    assert r.exit_code == 0, r.output
    assert not service_cmd.plist_path().exists()
    assert any(c[:2] == ["launchctl", "bootout"] for c in launchctl)


def test_uninstall_without_an_agent_is_a_no_op(isolated_env, launchctl):
    r = run(["service", "uninstall"])
    assert r.exit_code == 0
    assert "not installed" in r.output
    assert launchctl == []


def test_no_browser_exits_cleanly_when_the_port_is_already_served(isolated_env, monkeypatch):
    from shelf.cli import open_cmd

    assert run(["init", "--scope", "user"]).exit_code == 0
    launched: list[str] = []
    monkeypatch.setattr(open_cmd, "_probe", lambda _port: True)
    monkeypatch.setattr(open_cmd, "_launch", lambda url, _b: launched.append(url))
    r = run(["open", "--scope", "user", "--no-browser"])
    assert r.exit_code == 0, r.output
    assert "already serving" in r.output
    assert launched == []  # no browser, ever
