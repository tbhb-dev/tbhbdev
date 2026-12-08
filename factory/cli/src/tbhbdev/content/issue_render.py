"""Render the pinned issue snapshot as read-only Markdown notes."""

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import cast

from tbhbdev.content.issue_read_snapshot import behind_gateway, snapshot_store
from tbhbdev.content_model import Json, Refused

_KEYS = ("address", "title", "state", "type", "labels", "fields", "graph", "updated_at")


def _note(row: Json) -> str:
    """Return one note: JSON-valued frontmatter, the body, then the comments."""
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


def main(argv: list[str], prog: str) -> int:
    """Render the snapshot into notes, refusing a gap or a backlog."""
    parser = argparse.ArgumentParser(
        prog=f"{prog} render",
        description="Render the issue snapshot as Markdown notes in a new directory.",
        epilog="The snapshot is read from TBHBDEV_ISSUE_SNAPSHOT. With "
        "TBHBDEV_EVENT_GATEWAY set, a retention gap or a backlog over 60 seconds "
        "refuses the render.",
    )
    parser.add_argument("--repo", action="append", metavar="OWNER/REPO", required=True)
    parser.add_argument("--out", type=Path, required=True, help="New or empty folder.")
    args = parser.parse_args(argv)
    try:
        count = render(args.repo, args.out)
    except Refused as exc:
        print(f"{prog} render: {exc}", file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error, ValueError) as exc:
        print(f"{prog} render: {exc}", file=sys.stderr)
        return 2
    print(f"Rendered {count} issue notes.")
    return 0
