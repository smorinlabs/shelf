"""index.html generation and fingerprinting (PRD §13)."""

import hashlib
import json
import posixpath
import re
from importlib.metadata import version
from importlib.resources import files

_FINGERPRINT_RE = re.compile(
    r"shelf:fingerprint catalog=sha256:([0-9a-f]{64}) "
    r"template=sha256:([0-9a-f]{64}) version=\S+"
)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def template_text() -> str:
    return files("shelf.templates").joinpath("index.html.tmpl").read_text(encoding="utf-8")


def parse_fingerprint(html: str) -> tuple[str, str] | None:
    match = _FINGERPRINT_RE.search(html)
    return (match.group(1), match.group(2)) if match else None


SEARCH_FILENAME = "search.json"


def render_search(texts: dict[str, str]) -> str:
    """search.json: full text per document, kept out of index.html so the page stays small.
    The viewer fetches it on first search when served; from file:// it searches metadata only."""
    return json.dumps({"docs": texts}, ensure_ascii=False)


def render_index(
    catalog_text: str,
    snippets: dict[str, str] | None = None,
    *,
    root: str = "",
    source: str = "",
    stats: dict[str, dict] | None = None,
) -> str:
    """`root` is the published base URL and `source` the GitHub blob base (P21); both stay
    empty for the library's own index. `stats` maps a file path to its size and modified date.

    `imported_from` is the local path a document was added from. It comes only from the
    catalog text, and a published site's catalog has it stripped (publish.site_catalog)."""
    raw = json.loads(catalog_text)
    page_docs = []
    for doc in raw.get("documents", []):
        repo = doc.get("repo")
        if repo is not None:
            anchor = {
                "type": "repo",
                "group": repo["name"],
                "subject": repo.get("subject") or "",
            }
        else:
            anchor = {
                "type": "topic",
                "group": doc.get("category", ""),
                "subject": "",
            }

        formats = []
        for variant in doc.get("files", []):
            fmt = variant["format"]
            stat = (stats or {}).get(variant["path"], {})
            formats.append(
                {
                    "f": fmt,
                    "primary": fmt == doc.get("primary"),
                    "text": fmt in {"md", "html"},
                    "path": variant["path"],
                    "size": stat.get("size"),
                    "modified": stat.get("modified"),
                }
            )
        paths = [v["path"] for v in doc.get("files", []) if v["format"] == doc.get("primary")]
        paths = paths or [v["path"] for v in doc.get("files", [])]
        # "updated" is the primary file's last-modified date; the catalog only records `added`.
        updated = (stats or {}).get(paths[0], {}).get("modified") if paths else None

        page_docs.append(
            {
                "id": doc["id"],
                "title": doc["title"],
                "description": doc["description"],
                "kind": doc["kind"],
                "anchor": anchor,
                "tags": list(doc.get("tags", [])),
                "formats": formats,
                "primary": doc.get("primary"),
                "added": doc.get("added"),
                "snippet": (snippets or {}).get(doc["id"], ""),
                "updated": updated,
                "doc_date": doc.get("doc_date"),
                "publish": doc.get("publish") is True,
                "archived": doc.get("archived") is True,
                "star": doc.get("star"),
                "imported_from": doc.get("source"),
                "folder": posixpath.dirname(paths[0]) if paths else None,
            }
        )

    page_data = {
        "root": root,
        "source": source,
        # Filled in only by the local server's response (server/serve.py), never on disk.
        # Empty means saving is unavailable: a file:// page, a published site, an old server.
        "token": "",
        "docs": page_docs,
        "topics": list(raw.get("topics", [])),
        "kinds": list(raw.get("kinds", [])),
    }
    data = json.dumps(page_data, ensure_ascii=False)
    data = (
        data.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )

    tmpl = template_text()
    fingerprint = (
        f"shelf:fingerprint catalog=sha256:{_sha256(catalog_text)} "
        f"template=sha256:{_sha256(tmpl)} version={version('shelf')}"
    )
    rendered = tmpl.replace("__SHELF_FINGERPRINT__", fingerprint)
    rendered = rendered.replace("$fingerprint", fingerprint)
    rendered = rendered.replace("__SHELF_DOC_COUNT__", str(len(page_docs)))
    rendered = rendered.replace("$doc_count", str(len(page_docs)))
    return rendered.replace("__SHELF_DATA__", data)
