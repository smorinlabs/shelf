"""Open the generated Shelf UI."""

import subprocess
import sys
import urllib.request
import webbrowser
from socketserver import BaseServer

import click

from shelf.cli.library import regen_cmd
from shelf.cli.runtime import get_config, get_library, scope_option
from shelf.server.serve import make_server, serve


def _launch(url: str, browser: str | None) -> None:
    """Open a URL in the configured browser, or the system default when unset."""
    if browser is None:
        webbrowser.open(url)
        return
    if sys.platform == "darwin":
        try:
            subprocess.run(["open", "-a", browser, url], check=True, capture_output=True, text=True)
        except subprocess.CalledProcessError as exc:
            detail = (exc.stderr or "").strip() or "open exited with a non-zero status"
            raise click.ClickException(f"cannot open browser '{browser}': {detail}") from exc
        return
    try:
        webbrowser.get(browser).open(url)
    except webbrowser.Error as exc:
        raise click.ClickException(f"cannot open browser '{browser}': {exc}") from exc


def _probe(port: int) -> bool:
    """Return whether a Shelf server is already answering on the port."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=0.5) as response:
            return response.status == 200 and b"shelf:fingerprint" in response.read()
    except Exception:
        return False


def _serve_blocking(server: BaseServer) -> None:
    """Serve in the foreground until interrupted, then shut down cleanly."""
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()


@click.command("open")
@click.option("--static", "static_", is_flag=True, help="Open the on-disk static index.")
@click.option(
    "--no-browser",
    is_flag=True,
    help="Serve on the configured port without opening a browser (used by 'shelf service').",
)
@scope_option()
@click.pass_context
def open_cmd(ctx: click.Context, static_: bool, no_browser: bool) -> None:
    """Open the library UI."""
    root = get_library(ctx)
    cfg = get_config(ctx)
    if not (root / "index.html").is_file():  # gitignored in project scope; a fresh clone lacks it
        ctx.invoke(regen_cmd)
    if static_:
        _launch((root / "index.html").resolve().as_uri(), cfg.browser)
        return

    port = cfg.server_port
    if no_browser:
        if _probe(port):
            click.echo(f"already serving on http://127.0.0.1:{port}")
            return
        try:  # a background service must own its fixed port, never fall back to a random one
            server = make_server(root, port)
        except OSError as exc:
            raise click.ClickException(f"port {port} is in use by another program: {exc}") from exc
        click.echo(f"serving {root} on http://127.0.0.1:{port}")
        _serve_blocking(server)
        return
    if _probe(port):
        _launch(f"http://127.0.0.1:{port}", cfg.browser)
        return

    server, actual = serve(root, port)
    _launch(f"http://127.0.0.1:{actual}", cfg.browser)
    _serve_blocking(server)
