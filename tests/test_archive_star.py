"""Schema 3: the `archived` and `star` fields, the v2 -> v3 migration, and the CLI flags."""

import json
import re

from click.testing import CliRunner

from shelf.cli.main import cli
from shelf.core.catalog import CURRENT_SCHEMA_VERSION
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


def _doc(root, doc_id):
    return next(d for d in _catalog(root)["documents"] if d["id"] == doc_id)


def test_new_documents_start_unarchived_and_unstarred(isolated_env, tmp_path):
    _init()
    doc = _add(tmp_path, "Fresh")
    assert doc["archived"] is False
    assert doc["star"] is None


def test_migration_from_v2_adds_the_fields_and_changes_nothing_else(isolated_env, tmp_path):
    root = _init()
    _add(tmp_path, "Old", "--tag", "keep")
    raw = _catalog(root)
    raw["schema_version"] = 2
    for d in raw["documents"]:
        d.pop("archived")
        d.pop("star")
    (root / "catalog.json").write_text(json.dumps(raw))
    before = raw["documents"][0]

    r = run(["migrate"])
    assert r.exit_code == 0, r.output
    assert _catalog(root)["schema_version"] == 3 == CURRENT_SCHEMA_VERSION
    after = _catalog(root)["documents"][0]
    assert after["archived"] is False and after["star"] is None
    assert {k: after[k] for k in before} == before


def test_page_data_carries_archive_and_star(isolated_env, tmp_path):
    root = _init()
    doc = _add(tmp_path, "Marked")
    assert run(["doc", "update", doc["id"], "--archive", "--star"]).exit_code == 0
    page = _page(root)["docs"][0]
    assert page["archived"] is True and page["star"] == 1
    assert _page(root)["token"] == ""  # only the server's response carries a token


def test_archive_and_unarchive(isolated_env, tmp_path):
    root = _init()
    doc = _add(tmp_path, "Shelve me")
    r = run(["doc", "update", doc["id"], "--archive"])
    assert r.exit_code == 0, r.output
    assert _doc(root, doc["id"])["archived"] is True
    assert _page(root)["docs"][0]["archived"] is True
    assert run(["doc", "update", doc["id"], "--unarchive"]).exit_code == 0
    assert _doc(root, doc["id"])["archived"] is False


def test_star_appends_last_and_unstar_clears(isolated_env, tmp_path):
    root = _init()
    a, b, c = (_add(tmp_path, t) for t in ("Alpha", "Beta", "Gamma"))
    for d in (b, a, c):
        assert run(["doc", "update", d["id"], "--star"]).exit_code == 0
    assert [_doc(root, d["id"])["star"] for d in (b, a, c)] == [1, 2, 3]

    # Starring a starred document keeps its place.
    assert run(["doc", "update", b["id"], "--star"]).exit_code == 0
    assert _doc(root, b["id"])["star"] == 1

    assert run(["doc", "update", a["id"], "--unstar"]).exit_code == 0
    assert _doc(root, a["id"])["star"] is None
    # A new star lands after every existing one, gaps included.
    assert run(["doc", "update", a["id"], "--star"]).exit_code == 0
    assert _doc(root, a["id"])["star"] == 4


def test_a_star_survives_a_rename(isolated_env, tmp_path):
    root = _init()
    doc = _add(tmp_path, "Named")
    assert run(["doc", "update", doc["id"], "--star"]).exit_code == 0
    r = run(["doc", "rename", doc["id"], "2026-01-01-renamed"])
    assert r.exit_code == 0, r.output
    assert _doc(root, "2026-01-01-renamed")["star"] == 1
