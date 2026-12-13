"""Render the issue snapshot as read-only Markdown notes."""

import json
import os
from pathlib import Path
from typing import TYPE_CHECKING, cast
lazy import argparse
lazy from collections.abc import Callable

from tbhbdev.content.issue.read_snapshot import behind_gateway, snapshot_store
from tbhbdev.content.model import Refused

if TYPE_CHECKING:
    from tbhbdev.support.json import Json

_KEYS = ("address", "title", "state", "type", "labels", "fields", "graph", "updated_at")


def _note(row: Json) -> str:
    """Return one note: JSON-valued frontmatter, the body, then the comments."""
    # A legacy stored row may lack "type"; render it as unknown, not a crash.
    row = {"type": None, **row}
    lines = [f"{key}: {json.dumps(row[key], sort_keys=True)}" for key in _KEYS]
    text = "---\n" + "\n".join(lines) + f"\n---\n\n{row['body']}\n"
    for comment in cast("list[Json]", row["comments"]):
        text += f"\n## Comment\n\n{comment['body']}\n"
    return text


def render(repos: list[str], out: Path) -> int:
    """Write one note per issue under OUT/<owner>/<repo>/<number>.md; return the count.

    Everything is rendered before anything is written, and OUT must be a new or
    empty directory, so a refusal or a rerun never touches an existing note.
    """
    db = Path(os.getenv("TBHBDEV_ISSUE_SNAPSHOT") or ".tbhbdev/issue-snapshot.sqlite3")
    if not db.is_file():
        msg = f"no issue snapshot at {db}"
        raise Refused(msg)
    store = snapshot_store(repos)
    if (gateway := os.environ.get("TBHBDEV_EVENT_GATEWAY")) and (
        behind := behind_gateway(store, gateway)
    ):
        raise Refused(behind)
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        msg = f"{out} must be a new or empty directory"
        raise Refused(msg)
    rows = store.run_snapshot(offline=True).rows["issue"]
    notes = {
        out / f"{row['repo']}/{row['number']}.md": _note(row)
        for row in sorted(rows, key=lambda row: str(row["address"]))
    }
    for path, text in notes.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return len(notes)


def add_render(add_parser: Callable[..., argparse.ArgumentParser]) -> None:
    """Register the render command."""
    parser = add_parser(
        "render",
        help="Render the issue snapshot as read-only Markdown notes.",
        epilog="The snapshot is read from TBHBDEV_ISSUE_SNAPSHOT. With "
        "TBHBDEV_EVENT_GATEWAY set, a retention gap or a backlog over 60 seconds "
        "refuses the render.",
    )
    parser.add_argument("--repo", action="append", metavar="OWNER/REPO", required=True)
    parser.add_argument("--out", type=Path, required=True, help="New or empty folder.")
    parser.set_defaults(handler=_run_render)


def _run_render(args: argparse.Namespace) -> str:
    return f"Rendered {render(args.repo, args.out)} issue notes."
