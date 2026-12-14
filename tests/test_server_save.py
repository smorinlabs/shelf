"""The local server's save endpoints for stars and star order, and the checks that keep any
page but the library's own from using them."""

import json
import re
import socket
import urllib.error
import urllib.request

import pytest
from click.testing import CliRunner

from shelf.cli.main import cli
from shelf.core.paths import default_library_path

_PAGE_RE = re.compile(r"const PAGE = (.*?);\n", re.DOTALL)


def run(args, **kw):
    return CliRunner().invoke(cli, args, **kw)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _catalog(root):
    return json.loads((root / "catalog.json").read_text())


def _stars(root):
    return {d["id"]: d["star"] for d in _catalog(root)["documents"]}


@pytest.fixture
def library_root(isolated_env, tmp_path):
    assert run(["init"]).exit_code == 0
    assert run(["topic", "add", "guides"]).exit_code == 0
    for slug in ("alpha", "beta", "gamma"):
        src = tmp_path / f"{slug}.md"
        src.write_text(f"# {slug}\n")
        r = run(
            [
                "doc",
                "add",
                str(src),
                "--topic",
                "guides",
                "--kind",
                "reference",
                "--title",
                slug,
                "--description",
                "d",
                "--slug",
                f"2026-01-01-{slug}",
            ]
        )
        assert r.exit_code == 0, r.output
    return default_library_path()


@pytest.fixture
def server(library_root):
    from shelf.server.serve import serve

    srv, port = serve(library_root, _free_port())
    base = f"http://127.0.0.1:{port}"
    try:
        yield base
    finally:
        srv.shutdown()
        srv.server_close()


def _page(html):
    match = _PAGE_RE.search(html)
    assert match is not None
    return json.loads(match.group(1))


def _token(base):
    with urllib.request.urlopen(base + "/") as resp:
        return _page(resp.read().decode())["token"]


def _post(base, path, body, *, token=None, origin=None, host=None, raw=None):
    """POST, returning (status, parsed JSON or None)."""
    data = raw if raw is not None else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    if token is not None:
        req.add_header("X-Shelf-Token", token)
    if origin is not None:
        req.add_header("Origin", origin)
    if host is not None:
        req.add_header("Host", host)
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, None


def _save(base, path, body, **kw):
    kw.setdefault("token", _token(base))
    kw.setdefault("origin", base)
    return _post(base, path, body, **kw)


def test_the_page_gets_a_token_that_never_reaches_the_file(server, library_root):
    token = _token(server)
    assert len(token) >= 32
    assert token not in (library_root / "index.html").read_text()
    assert '"token": ""' in (library_root / "index.html").read_text()


def test_each_server_start_has_its_own_token(library_root):
    from shelf.server.serve import serve

    tokens = []
    for _ in range(2):
        srv, port = serve(library_root, _free_port())
        try:
            tokens.append(_token(f"http://127.0.0.1:{port}"))
        finally:
            srv.shutdown()
            srv.server_close()
    assert tokens[0] != tokens[1]


def test_star_and_unstar(server, library_root):
    status, body = _save(server, "/api/star", {"id": "2026-01-01-beta", "starred": True})
    assert status == 200
    assert body["stars"] == {"2026-01-01-beta": 1}
    _save(server, "/api/star", {"id": "2026-01-01-alpha", "starred": True})
    assert _stars(library_root)["2026-01-01-alpha"] == 2

    status, body = _save(server, "/api/star", {"id": "2026-01-01-beta", "starred": False})
    assert status == 200
    assert body["stars"] == {"2026-01-01-alpha": 2}
    assert _stars(library_root)["2026-01-01-beta"] is None


def test_star_order_renumbers_in_the_given_order(server, library_root):
    for slug in ("alpha", "beta", "gamma"):
        _save(server, "/api/star", {"id": f"2026-01-01-{slug}", "starred": True})
    order = ["2026-01-01-gamma", "2026-01-01-alpha", "2026-01-01-beta"]
    status, body = _save(server, "/api/star-order", {"ids": order})
    assert status == 200
    assert body["stars"] == {order[0]: 1, order[1]: 2, order[2]: 3}
    assert _stars(library_root) == body["stars"]


def test_star_order_must_name_exactly_the_starred_documents(server, library_root):
    _save(server, "/api/star", {"id": "2026-01-01-alpha", "starred": True})
    _save(server, "/api/star", {"id": "2026-01-01-beta", "starred": True})
    before = _stars(library_root)
    for ids in (
        ["2026-01-01-alpha"],
        ["2026-01-01-alpha", "2026-01-01-beta", "2026-01-01-gamma"],
        ["2026-01-01-alpha", "2026-01-01-alpha"],
    ):
        status, _ = _save(server, "/api/star-order", {"ids": ids})
        assert status == 409, ids
    assert _stars(library_root) == before


@pytest.mark.parametrize(
    "kw",
    [
        {"token": None},
        {"token": "wrong"},
        {"origin": None},
        {"origin": "https://evil.example"},
        {"origin": "null"},
    ],
    ids=["no-token", "wrong-token", "no-origin", "foreign-origin", "null-origin"],
)
def test_a_save_from_anywhere_but_the_library_page_is_refused(server, library_root, kw):
    before = (library_root / "catalog.json").read_text()
    status, _ = _save(server, "/api/star", {"id": "2026-01-01-alpha", "starred": True}, **kw)
    assert status == 403
    assert (library_root / "catalog.json").read_text() == before


def test_a_foreign_host_is_refused(server, library_root):
    before = (library_root / "catalog.json").read_text()
    status, _ = _save(
        server, "/api/star", {"id": "2026-01-01-alpha", "starred": True}, host="evil.example"
    )
    assert status == 403
    assert (library_root / "catalog.json").read_text() == before


def test_cross_origin_preflight_is_never_granted(server):
    req = urllib.request.Request(server + "/api/star", method="OPTIONS")
    req.add_header("Origin", "https://evil.example")
    req.add_header("Access-Control-Request-Method", "POST")
    req.add_header("Access-Control-Request-Headers", "x-shelf-token")
    try:
        with urllib.request.urlopen(req) as resp:
            headers = resp.headers
    except urllib.error.HTTPError as e:
        headers = e.headers
    assert headers.get("Access-Control-Allow-Origin") is None


@pytest.mark.parametrize(
    ("path", "body", "raw", "status"),
    [
        ("/api/star", {"id": "nope", "starred": True}, None, 404),
        ("/api/star", {"id": "2026-01-01-alpha"}, None, 400),
        ("/api/star", {"id": "2026-01-01-alpha", "starred": "yes"}, None, 400),
        ("/api/star", None, b"{not json", 400),
        ("/api/star-order", {"ids": "2026-01-01-alpha"}, None, 400),
        ("/api/archive", {"id": "2026-01-01-alpha"}, None, 404),
    ],
)
def test_bad_requests_change_nothing(server, library_root, path, body, raw, status):
    before = (library_root / "catalog.json").read_text()
    got, _ = _save(server, path, body, raw=raw)
    assert got == status
    assert (library_root / "catalog.json").read_text() == before


def test_an_oversized_body_is_refused(server, library_root):
    before = (library_root / "catalog.json").read_text()
    got, _ = _save(server, "/api/star", None, raw=b'{"pad": "' + b"x" * 70_000 + b'"}')
    assert got == 413
    assert (library_root / "catalog.json").read_text() == before


def test_a_save_regenerates_the_index(server, library_root):
    _save(server, "/api/star", {"id": "2026-01-01-alpha", "starred": True})
    page = _page((library_root / "index.html").read_text())
    assert next(d for d in page["docs"] if d["id"] == "2026-01-01-alpha")["star"] == 1
