"""The viewer's inline script: it parses, and its pure layout helpers (pane width, rubber
band, sizes, sorting, star order) behave. Runs the page's own code under node."""

import re
import shutil
import subprocess

import pytest
from click.testing import CliRunner

from shelf.cli.main import cli
from shelf.core.paths import default_library_path

_SCRIPT_RE = re.compile(r"<script>(.*?)</script>", re.DOTALL)
_LAYOUT_RE = re.compile(r"/\* layout:start \*/(.*?)/\* layout:end \*/", re.DOTALL)


def run(args, **kw):
    return CliRunner().invoke(cli, args, **kw)


@pytest.fixture
def node():
    path = shutil.which("node")
    if path is None:
        pytest.skip("node not on PATH")
    return path


@pytest.fixture
def index_html(isolated_env, tmp_path):
    assert run(["init"]).exit_code == 0
    assert run(["topic", "add", "guides"]).exit_code == 0
    src = tmp_path / "a.md"
    src.write_text("# A\n\nBody.\n")
    r = run(
        [
            "doc",
            "add",
            str(src),
            "--topic",
            "guides",
            "--kind",
            "proposal",
            "--title",
            "A",
            "--description",
            "d",
        ]
    )
    assert r.exit_code == 0, r.output
    return (default_library_path() / "index.html").read_text()


def _node(node, tmp_path, name, code, *args):
    script = tmp_path / name
    script.write_text(code, encoding="utf-8")
    return subprocess.run([node, *args, str(script)], capture_output=True, text=True)


def test_every_inline_script_parses(node, tmp_path, index_html):
    scripts = _SCRIPT_RE.findall(index_html)
    assert scripts, "the page has no inline script"
    for i, code in enumerate(scripts):
        result = _node(node, tmp_path, f"inline_{i}.js", code, "--check")
        assert result.returncode == 0, result.stderr


_LAYOUT_CHECKS = r"""
const assert = (cond, msg) => { if (!cond) { console.error("FAIL: " + msg); process.exit(1); } };

// pane width rules
let b = prevBounds(2400, 236);
assert(b.min === 320 && b.max === 2400 - 236 - 420, "the list keeps at least 420px");
assert(clampPrev(PREV_DEFAULT, b) === 1200, "the default fits a wide window");
b = prevBounds(1440, 236);
assert(clampPrev(PREV_DEFAULT, b) === 784, "the default shrinks on a smaller window");
assert(clampPrev(100, b) === 320, "never narrower than the minimum");
assert(prevBounds(600, 236).max === 320, "a tiny window still allows the minimum");

// rubber band
b = {min: 320, max: 800};
assert(rubberBand(500, b) === 500, "inside the limits the edge follows exactly");
const over = rubberBand(900, b), further = rubberBand(2000, b);
assert(over > 800 && over < 900, "past the max it moves, but less than the pointer");
assert(further > over && further < 800 + RUBBER, "resistance grows and never passes RUBBER");
const under = rubberBand(200, b);
assert(under < 320 && under > 320 - RUBBER, "past the min it stretches the other way");

// sizes
assert(formatSize(0) === "0 B" && formatSize(1023) === "1023 B", "bytes below 1 KB");
assert(formatSize(1536) === "1.5 KB", "one decimal under 10");
assert(formatSize(20480) === "20 KB", "whole numbers from 10");
assert(formatSize(1048064) === "1.0 MB", "rounds up into the next unit, never 1024 KB");
assert(formatSize(null) === "" && formatSize(undefined) === "", "unknown size is blank");

// dates (existing helper, now also used for written and modified dates)
assert(formatAdded("2026-12-04") === "Dec 4, 2026", "dates read as month day, year");
assert(formatAdded(null) === "", "no date is blank");

// sorting
const d = (id, title, added, updated) => ({id, title, added, updated});
const ds = [
  d("b", "beta", "2026-01-02", "2026-03-01"),
  d("a", "Alpha", "2026-01-01", "2026-05-01"),
  d("c", "item 10", "2026-01-03", null),
  d("e", "item 9", "2026-01-03", null),
];
const ids = key => sortDocs(ds, key).map(x => x.id).join("");
assert(ids("created-desc") === "ceba", "newest created, ties by id");
assert(ids("created-asc") === "abce", "oldest created");
assert(ids("modified-desc") === "abce", "newest modified, else created");
assert(ids("modified-asc") === "ceba", "oldest modified");
assert(ids("name-asc") === "abec", "A-Z ignores case, numbers sort naturally");
assert(ids("name-desc") === "ceba", "Z-A");
assert(ids("nonsense") === ids("created-desc"), "unknown sort falls back");
assert(SORT_DEFAULT === "created-desc", "default is newest created");
assert(ds[0].id === "b", "sorting never reorders the input");


// star order
const starred = starredDocs([
  {id: "x", star: 3}, {id: "y", star: null}, {id: "z", star: 1}, {id: "w", star: 2},
]);
assert(starred.map(s => s.id).join() === "z,w,x", "starred in saved order, unstarred left out");
assert(moveId(["a","b","c"], "a", 1).join() === "b,a,c", "move down one");
assert(moveId(["a","b","c"], "c", 1).join() === "a,c,b", "move up one");
assert(moveId(["a","b","c"], "a", -1).join() === "a,b,c", "up from the top stays put");
assert(moveId(["a","b","c"], "c", 9).join() === "a,b,c", "down from the bottom stays put");
assert(moveId(["a","b","c","d"], "d", 0).join() === "d,a,b,c", "dropped before the first");

console.log("ok");
"""


def test_layout_helpers(node, tmp_path, index_html):
    preview = re.search(r"/\* preview:start \*/(.*?)/\* preview:end \*/", index_html, re.DOTALL)
    layout = _LAYOUT_RE.search(index_html)
    assert preview is not None and layout is not None
    result = _node(node, tmp_path, "layout.js", preview.group(1) + layout.group(1) + _LAYOUT_CHECKS)
    assert result.returncode == 0, result.stderr or result.stdout
    assert result.stdout.strip() == "ok"


def test_new_types_have_badge_colours(index_html):
    for kind in ("proposal", "report", "plan", "review"):
        assert f".k-{kind} {{" in index_html, kind
