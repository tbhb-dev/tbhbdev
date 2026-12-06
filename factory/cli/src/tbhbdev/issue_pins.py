"""Pinned issue list reads: complete snapshots bound to reader and query."""

import argparse
import hashlib
import hmac
import io
import json
import os
import re
import sqlite3
import time
from contextlib import closing, redirect_stdout
from pathlib import Path
from typing import cast

from tbhbdev.content import issue_read
from tbhbdev.content_model import Refused
lazy from tbhbdev.pull_request import close

PIN_CURSOR = re.compile(r"pin\.([0-9]+)\.([0-9]+)\.([0-9a-f]{24})")
_UNQUERIED = frozenset(
    {"verb", "json", "offline", "snapshot", "fresh", "limit", "cursor", "include"}
)
_KEPT_SNAPSHOTS = 5


def _principal() -> str:
    done = close.gh(["auth", "token"])
    token = done.stdout.strip()
    if done.returncode or not token:
        msg = "no usable GitHub credential; cached snapshots are not readable"
        raise Refused(msg)
    return hashlib.sha256(token.encode()).hexdigest()


def _pin_cursor(principal: str, query: str, snapshot: int, offset: int) -> str:
    bound = "\0".join((principal, query, str(snapshot), str(offset)))
    return f"pin.{snapshot}.{offset}.{hashlib.sha256(bound.encode()).hexdigest()[:24]}"


def _bootstrap(
    db: sqlite3.Connection, args: argparse.Namespace, principal: str, query: str
) -> tuple[int, float, list[dict[str, object]]]:
    """Read every issue with all sections and publish it only when complete."""
    live = argparse.Namespace(**vars(args))
    live.json, live.fresh, live.offline, live.snapshot = True, True, False, False
    live.include, live.cursor, live.limit = list(issue_read.SECTIONS), 0, None
    out = io.StringIO()
    with redirect_stdout(out):
        issue_read.run_if_requested(live)
    result = cast("dict[str, object]", json.loads(out.getvalue()))
    rows = cast("list[dict[str, object]]", result["issues"])
    if not result["complete"]:
        if not rows:
            with db:
                db.execute(
                    "DELETE FROM snapshots WHERE principal = ? AND query = ?",
                    (principal, query),
                )
        problems = cast("list[str]", result["problems"])
        msg = "snapshot not published, read incomplete: " + "; ".join(problems)
        raise RuntimeError(msg)
    created = time.time()
    with db:
        done = db.execute(
            "INSERT INTO snapshots (principal, query, created, rows)"
            " VALUES (?, ?, ?, ?)",
            (principal, query, created, json.dumps(rows)),
        )
        db.execute(
            "DELETE FROM snapshots WHERE principal = ? AND query = ? AND id <= ?",
            (principal, query, (done.lastrowid or 0) - _KEPT_SNAPSHOTS),
        )
    return done.lastrowid or 0, created, rows


def requested(args: argparse.Namespace) -> bool:
    """Whether this list read uses a pinned snapshot."""
    return bool(args.repo) and bool(
        args.offline or args.snapshot or args.fresh or isinstance(args.cursor, str)
    )


def run(args: argparse.Namespace) -> str:
    """Page one complete snapshot bound to the reader, the query, and the cursor."""
    principal = _principal()
    flags = {k: v for k, v in vars(args).items() if k not in _UNQUERIED}
    flags["repo"] = sorted({repo.casefold() for repo in args.repo})
    query = json.dumps(flags, sort_keys=True)
    path = Path(os.environ.get("TBHBDEV_ISSUE_SNAPSHOTS", ".tbhbdev/pins.sqlite"))
    path.parent.mkdir(parents=True, exist_ok=True)
    pinned = isinstance(args.cursor, str)
    snapshot = offset = 0
    if pinned:
        _, raw_snapshot, raw_offset, _ = args.cursor.split(".")
        snapshot, offset = int(raw_snapshot), int(raw_offset)
        expected = _pin_cursor(principal, query, snapshot, offset)
        if not hmac.compare_digest(args.cursor, expected):
            msg = "cursor does not belong to this reader, query, and snapshot"
            raise Refused(msg)
    elif args.cursor:
        msg = "continue a pinned read with the cursor of its previous page"
        raise Refused(msg)
    with closing(sqlite3.connect(path)) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS snapshots (id INTEGER PRIMARY KEY"
            " AUTOINCREMENT, principal TEXT, query TEXT, created REAL, rows TEXT)"
        )
        found = None
        if pinned or not args.fresh:
            found = db.execute(
                "SELECT id, created, rows FROM snapshots WHERE principal = ?"
                " AND query = ? AND (id = ? OR ? = 0) ORDER BY id DESC LIMIT 1",
                (principal, query, snapshot, snapshot),
            ).fetchone()
        if found is None and (pinned or args.offline):
            msg = "no complete snapshot for this query; read it fresh first"
            raise Refused(msg)
        if found is None:
            snapshot, created, rows = _bootstrap(db, args, principal, query)
        else:
            snapshot, created, text = found
            rows = json.loads(text)
    drop = set(issue_read.SECTIONS) - set(args.include or [])
    end = offset + args.limit if args.limit is not None else len(rows)
    page = [{k: v for k, v in row.items() if k not in drop} for row in rows[offset:end]]
    cursor = _pin_cursor(principal, query, snapshot, end) if end < len(rows) else None
    info = {"id": snapshot, "age_seconds": max(0, int(time.time() - created))}
    result = {"schema_version": 1, "complete": True, "snapshot": info}
    return json.dumps(result | {"issues": page, "next_cursor": cursor})
