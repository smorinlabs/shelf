"""Hardened local HTTP server for a generated Shelf library."""

import hmac
import json
import re
import secrets
import socket
import threading
import urllib.parse
from collections.abc import Callable
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import click

from shelf.core.atomic import library_lock
from shelf.core.catalog import Catalog, commit_library, load_catalog, next_star

TOKEN_HEADER = "X-Shelf-Token"
MAX_BODY = 64 * 1024
LOCK_TIMEOUT = 5.0


class Refused(Exception):
    """A save request turned away with an HTTP status and a short reason."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def _set_star(catalog: Catalog, body: dict) -> None:
    doc_id, starred = body.get("id"), body.get("starred")
    if not isinstance(doc_id, str) or not isinstance(starred, bool):
        raise Refused(400, "expected {id: string, starred: boolean}")
    doc = next((d for d in catalog.documents if d.id == doc_id), None)
    if doc is None:
        raise Refused(404, f"no document '{doc_id}'")
    if starred and doc.star is None:
        doc.star = next_star(catalog.documents)
    elif not starred:
        doc.star = None


def _set_star_order(catalog: Catalog, body: dict) -> None:
    ids = body.get("ids")
    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
        raise Refused(400, "expected {ids: [string]}")
    starred = {d.id: d for d in catalog.documents if d.star is not None}
    # The page sends the whole order; a stale page (stars changed elsewhere) must reload.
    if len(ids) != len(set(ids)) or set(ids) != set(starred):
        raise Refused(409, "the starred documents changed — reload and try again")
    for position, doc_id in enumerate(ids, start=1):
        starred[doc_id].star = position


SAVES: dict[str, Callable[[Catalog, dict], None]] = {
    "/api/star": _set_star,
    "/api/star-order": _set_star_order,
}


def find_free_port(preferred: int) -> int:
    """Return the preferred loopback port when free, otherwise an ephemeral port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind(("127.0.0.1", preferred))
        except OSError:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as fallback:
                fallback.bind(("127.0.0.1", 0))
                return fallback.getsockname()[1]
    return preferred


class LibraryRequestHandler(SimpleHTTPRequestHandler):
    """Serve one library without allowing resolved paths to leave its root."""

    library_root = Path()
    allowed_hosts: frozenset[str] = frozenset()
    token = ""  # new each server start; handed only to the page this server serves
    _translated_target: Path | None = None

    def _host_allowed(self) -> bool:
        """Refuse any Host but loopback on our port: a DNS-rebound page must not read it."""
        host = (self.headers.get("Host") or "").strip().lower()
        if host in self.allowed_hosts:
            return True
        self.send_error(403, "Host not allowed")
        return False

    def do_HEAD(self) -> None:
        if self._host_allowed():
            super().do_HEAD()

    def do_POST(self) -> None:
        """Save stars. Only the library's own page can: it must come from this server's
        origin and carry this server's token, in a custom header no other site may send
        (the cross-origin preflight it needs is never answered)."""
        if not self._host_allowed():
            return
        try:
            self._check_caller()
            save = SAVES.get(urllib.parse.urlsplit(self.path).path)
            if save is None:
                raise Refused(404, "no such endpoint")
            body = self._read_json()
            with library_lock(self.library_root, timeout=LOCK_TIMEOUT):
                catalog = load_catalog(self.library_root, for_write=True)
                save(catalog, body)
                commit_library(self.library_root, catalog)
        except Refused as e:
            self._send_json(e.status, {"error": e.message})
            return
        except click.ClickException as e:  # schema too old, lock held, invalid catalog
            self._send_json(409, {"error": e.format_message()})
            return
        stars = {d.id: d.star for d in catalog.documents if d.star is not None}
        self._send_json(200, {"stars": stars})

    def _check_caller(self) -> None:
        host = (self.headers.get("Host") or "").strip().lower()
        if (self.headers.get("Origin") or "").lower() != f"http://{host}":
            raise Refused(403, "request did not come from this library's page")
        given = self.headers.get(TOKEN_HEADER) or ""
        if not self.token or not hmac.compare_digest(given.encode(), self.token.encode()):
            raise Refused(403, "missing or wrong token — reload the page")

    def _read_json(self) -> dict:
        if self.headers.get_content_type() != "application/json":
            raise Refused(415, "expected application/json")
        try:
            length = int(self.headers.get("Content-Length") or "")
        except ValueError:
            raise Refused(411, "Content-Length required") from None
        if length < 0 or length > MAX_BODY:
            raise Refused(413, "request body too large")
        try:
            body = json.loads(self.rfile.read(length))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise Refused(400, "body is not JSON") from None
        if not isinstance(body, dict):
            raise Refused(400, "body must be a JSON object")
        return body

    def _send_json(self, status: int, payload: dict) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if status >= 400:
            self.send_header("Connection", "close")  # an unread body must not poison the next
            self.close_connection = True
        self.end_headers()
        self.wfile.write(data)

    def log_request(self, code="-", size="-") -> None:
        """Skip the viewer's live-reload polls (HEAD every few seconds) so logs stay readable."""
        if self.command == "HEAD" and str(code) in {"200", "304"}:
            return
        super().log_request(code, size)

    def _resolve_url_path(self, url: str) -> Path | None:
        request_path = urllib.parse.urlsplit(url).path
        decoded_path = urllib.parse.unquote(request_path)
        relative_path = decoded_path.lstrip("/")

        try:
            target = (self.library_root / relative_path).resolve()
            target.relative_to(self.library_root)
        except (OSError, RuntimeError, ValueError):
            return None
        return target

    def translate_path(self, path: str) -> str:
        """Translate a URL to its already-validated path below the library root."""
        target = self._translated_target or self._resolve_url_path(path)
        if target is None:
            return str(self.library_root / ".shelf-forbidden-path")
        return str(target)

    def send_head(self):
        """Reject traversal before the standard handler opens or lists a path."""
        target = self._resolve_url_path(self.path)
        if target is None:
            self.send_error(403, "Path resolves outside the library root")
            return None

        self._translated_target = target
        try:
            return super().send_head()
        finally:
            self._translated_target = None

    def do_GET(self) -> None:
        """Serve the live index with response-only PAGE.root injection."""
        if not self._host_allowed():
            return
        if urllib.parse.urlsplit(self.path).path != "/":
            super().do_GET()
            return

        index_path = self._resolve_url_path("/index.html")
        if index_path is None:
            self.send_error(403, "Path resolves outside the library root")
            return

        try:
            body = index_path.read_bytes()
        except OSError:
            self.send_error(404, "File not found")
            return

        escaped_root = json.dumps(str(self.library_root), ensure_ascii=True)
        escaped_root = (
            escaped_root.replace("&", r"\u0026").replace("<", r"\u003c").replace(">", r"\u003e")
        )
        escaped_root_bytes = escaped_root.encode()
        body, _ = re.subn(
            rb'"root"\s*:\s*""',
            lambda _: b'"root": ' + escaped_root_bytes,
            body,
            count=1,
        )

        # token_urlsafe is [A-Za-z0-9_-] only, so it needs no escaping inside the JSON.
        token_bytes = json.dumps(self.token).encode()
        body, _ = re.subn(rb'"token"\s*:\s*""', lambda _: b'"token": ' + token_bytes, body, count=1)

        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")  # the token is per server start
        self.end_headers()
        self.wfile.write(body)


def make_server(root: Path, port: int) -> ThreadingHTTPServer:
    """Build a loopback-only threaded HTTP server rooted at the library."""
    resolved_root = root.resolve()

    class RootedLibraryRequestHandler(LibraryRequestHandler):
        pass

    RootedLibraryRequestHandler.library_root = resolved_root
    RootedLibraryRequestHandler.token = secrets.token_urlsafe(32)
    server = ThreadingHTTPServer(("127.0.0.1", port), RootedLibraryRequestHandler)
    bound = server.server_address[1]  # port 0 binds an ephemeral port; allow the real one
    RootedLibraryRequestHandler.allowed_hosts = frozenset(
        f"{name}:{bound}" for name in ("127.0.0.1", "localhost", "[::1]")
    )
    return server


def serve(root: Path, port: int) -> tuple[ThreadingHTTPServer, int]:
    """Start a daemon server thread and return the server and bound port."""
    selected_port = find_free_port(port)
    server = make_server(root, selected_port)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, server.server_address[1]
