"""shelf service — keep the user library served at login (macOS LaunchAgent)."""

import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

import click

LABEL = "com.smorinlabs.shelf"


def plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def log_path() -> Path:
    return Path.home() / "Library" / "Logs" / "shelf.log"


def plist_bytes(executable: str, log: Path) -> bytes:
    return plistlib.dumps(
        {
            "Label": LABEL,
            "ProgramArguments": [executable, "open", "--scope", "user", "--no-browser"],
            "RunAtLoad": True,
            # Restart after a crash only. A copy that finds the port already served exits 0.
            "KeepAlive": {"SuccessfulExit": False},
            "StandardOutPath": str(log),
            "StandardErrorPath": str(log),
        }
    )


def _domain() -> str:
    return f"gui/{os.getuid()}"


def _require_macos() -> None:
    if sys.platform != "darwin":
        raise click.ClickException("shelf service uses launchd and runs on macOS only")


@click.group("service")
def service_group() -> None:
    """Keep the library viewer running in the background (macOS)."""


@service_group.command("install")
def install_cmd() -> None:
    """Serve the user library at login, on the configured port."""
    _require_macos()
    exe = shutil.which("shelf") or sys.argv[0]
    plist = plist_path()
    plist.parent.mkdir(parents=True, exist_ok=True)
    log_path().parent.mkdir(parents=True, exist_ok=True)
    if plist.exists():  # reinstall: unload the old definition first
        subprocess.run(["launchctl", "bootout", _domain(), str(plist)], capture_output=True)
    plist.write_bytes(plist_bytes(str(Path(exe).resolve()), log_path()))
    done = subprocess.run(
        ["launchctl", "bootstrap", _domain(), str(plist)], capture_output=True, text=True
    )
    if done.returncode != 0:
        raise click.ClickException(f"launchctl bootstrap failed: {done.stderr.strip()}")
    click.echo(f"installed {LABEL}; the viewer now starts at login (log: {log_path()})")


@service_group.command("uninstall")
def uninstall_cmd() -> None:
    """Stop the background viewer and remove it from login."""
    _require_macos()
    plist = plist_path()
    if not plist.exists():
        click.echo(f"{LABEL} is not installed")
        return
    subprocess.run(["launchctl", "bootout", _domain(), str(plist)], capture_output=True)
    plist.unlink()
    click.echo(f"uninstalled {LABEL}")


@service_group.command("status")
def status_cmd() -> None:
    """Show whether the background viewer is installed and running."""
    _require_macos()
    if not plist_path().exists():
        click.echo("not installed")
        return
    done = subprocess.run(
        ["launchctl", "print", f"{_domain()}/{LABEL}"], capture_output=True, text=True
    )
    state = next(
        (ln.split("=", 1)[1].strip() for ln in done.stdout.splitlines() if "state =" in ln),
        "not loaded",
    )
    click.echo(f"installed · {state} · log: {log_path()}")
