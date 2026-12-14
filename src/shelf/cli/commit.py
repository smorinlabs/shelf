"""Shared CLI options and helpers for optional Git commits."""

from pathlib import Path

import click

from shelf.core import git as git_core


def commit_options(fn):
    """Add the shared commit controls to a Click command."""
    fn = click.option("--commit/--no-commit", "commit", default=False)(fn)
    fn = click.option("--commit-message", "commit_message", default=None)(fn)
    return fn


def require_git_if_commit(root: Path, commit: bool) -> None:
    """Fail before mutation when a requested commit has no Git repository."""
    if not commit:
        return
    if not git_core.is_git_repo(root):
        raise click.ClickException("not a git repository; initialize one with 'shelf init --git'")
    if git_core.merge_in_progress(root):
        raise click.ClickException(
            "a merge is in progress in the library's repository; finish or abort it, "
            "then re-run with --commit"
        )


def library_paths(*extra: object) -> list[str]:
    """Paths a catalog-writing command touches: the catalog, the index, plus *extra*."""
    return ["catalog.json", "index.html", "search.json", *map(str, extra)]


def auto_message(*parts: object) -> str:
    """Build the conventional automatic Shelf commit message."""
    return "shelf: " + " ".join(map(str, parts))
