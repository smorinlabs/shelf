"""The page data behind the viewer's Details tab: file sizes, dates and document fields,
and the seeded kinds."""

import json
import re
from pathlib import Path

from click.testing import CliRunner

from shelf.cli.main import cli
from shelf.core.catalog import SEED_KINDS
from shelf.core.paths import default_library_path

_PAGE_RE = re.compile(r"const PAGE = (.*?);\n", re.DOTALL)
BASE = ["--topic", "dev", "--kind", "reference", "--description", "d", "--no-remove-source"]


def run(args, **kw):
    return CliRunner().invoke(cli, args, **kw)


def _catalog(root):
    return json.loads((root / "catalog.json").read_text())


def _page(root):
    match = _PAGE_RE.search((root / "index.html").read_text())
    assert match is not None
    return json.loads(match.group(1))


def _init():
    assert run(["init"]).exit_code == 0
    assert run(["topic", "add", "dev"]).exit_code == 0
    return default_library_path()


def _add(tmp_path, title, *extra, body=None):
    src = tmp_path / f"{title.lower().replace(' ', '-')}.md"
    src.write_text(body or f"# {title}\n")
    r = run(["doc", "add", str(src), "--title", title, *BASE, *extra])
    assert r.exit_code == 0, r.output
    return [d for d in _catalog(default_library_path())["documents"] if d["title"] == title][0]


def test_seed_kinds_include_the_new_ones(isolated_env):
    root = _init()
    for kind in ("proposal", "report", "plan", "review"):
        assert kind in SEED_KINDS
        assert kind in _catalog(root)["kinds"]


def test_page_data_carries_the_details_tab_fields(isolated_env, tmp_path):
    root = _init()
    body = "# Sized\n\nSome body text.\n"
    doc = _add(tmp_path, "Sized", "--doc-date", "2025-12-31", body=body)
    page = _page(root)["docs"][0]
    assert page["doc_date"] == "2025-12-31"
    assert page["publish"] is False
    assert page["imported_from"] == str(tmp_path / "sized.md")
    assert page["folder"] == str(Path(doc["files"][0]["path"]).parent)
    (fmt,) = page["formats"]
    assert fmt["size"] == len(body.encode())
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", fmt["modified"])
    assert page["updated"] == fmt["modified"]  # the primary file's last-modified date


def test_a_missing_file_has_no_size(isolated_env, tmp_path):
    root = _init()
    doc = _add(tmp_path, "Gone")
    (root / doc["files"][0]["path"]).unlink()
    assert run(["regen"]).exit_code == 0
    page = _page(root)["docs"][0]
    assert page["formats"][0]["size"] is None and page["formats"][0]["modified"] is None
    assert page["updated"] is None
