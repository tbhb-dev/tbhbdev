"""Execute snapshot-backed issue view and list commands."""

import argparse
import json
import os
import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple, cast

from tbhbdev import runner
from tbhbdev.adr_decision import read_rulings
from tbhbdev.content.issue_client import IssueRef
from tbhbdev.content.issue_snapshot import IssueSnapshotStore, SnapshotScope
from tbhbdev.content_model import Refused

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from tbhbdev.content_model import Json


class SnapshotReadOps(NamedTuple):
    """Callbacks shared with live issue reads."""

    resolve_repos: Callable[[Sequence[str], IssueRef | str | None], list[str]]
    validate_repo: Callable[[str], str]
    resolve_reference: Callable[[list[Json], str], list[Json]]
    view_issue: Callable[[list[Json], list[str], IssueRef | str], Json | None]
    matches: Callable[[Json, Mapping[str, str]], bool]
    emit: Callable[
        [argparse.Namespace, Json, list[Json], Sequence[str], list[str]], int
    ]


def _snapshot_repos(
    args: argparse.Namespace,
    ref: IssueRef | str | None,
    ops: SnapshotReadOps,
) -> list[str]:
    if isinstance(ref, IssueRef) and not args.repo:
        return [ops.validate_repo(f"{ref.owner}/{ref.repo}")]
    return ops.resolve_repos(args.repo or [], ref)


def _snapshot_view(
    rows: list[Json], ref: IssueRef | str, ops: SnapshotReadOps
) -> tuple[list[Json], Json | None]:
    matched = (
        [
            row
            for row in rows
            if str(row.get("address", "")).casefold() == ref.issue_id.casefold()
        ]
        if isinstance(ref, IssueRef)
        else ops.resolve_reference(rows, ref)
    )
    return matched, ops.view_issue(matched, [], ref)


def _snapshot_list(
    args: argparse.Namespace,
    store: IssueSnapshotStore,
    rows: list[Json],
    filters: Mapping[str, str],
    ops: SnapshotReadOps,
) -> tuple[list[Json], int | str | None]:
    cursor_val = getattr(args, "cursor", 0)
    if isinstance(cursor_val, str) or (
        args.limit is not None and not filters and cursor_val == 0
    ):
        reader = os.environ.get("TBHBDEV_SNAPSHOT_READER") or "default"
        limit = args.limit or max(len(rows), 1)
        cursor_arg = cursor_val if isinstance(cursor_val, str) else None
        return store.page("issue", reader, limit=limit, cursor=cursor_arg)
    filtered = [row for row in rows if ops.matches(row, filters)] if filters else rows
    offset = cast("int", cursor_val)
    end = offset + args.limit if args.limit is not None else len(filtered)
    return filtered[offset:end], end if end < len(filtered) else None


def run_snapshot_read(
    args: argparse.Namespace,
    filters: Mapping[str, str],
    ref: IssueRef | str | None,
    ops: SnapshotReadOps,
) -> int:
    """Serve issue view or list from the local snapshot store."""
    sections = args.include or []
    repos = _snapshot_repos(args, ref, ops)
    store = snapshot_store(repos)
    rows = store.run_snapshot(offline=True).rows["issue"]
    repo_set = {repo.casefold() for repo in repos}
    rows = [row for row in rows if str(row.get("repo", "")).casefold() in repo_set]
    result: Json = {"schema_version": 1, "complete": True, "problems": []}
    if ref is not None:
        matched, issue = _snapshot_view(rows, ref, ops)
        result["issue"] = issue
        return ops.emit(args, result, matched, sections, [])
    page, next_cursor = _snapshot_list(args, store, rows, filters, ops)
    result.update(issues=page, next_cursor=next_cursor)
    return ops.emit(args, result, page, sections, [])


def snapshot_store(repos: Sequence[str]) -> IssueSnapshotStore:
    """Open the configured snapshot for the requested repository access set."""
    db_path = Path(
        os.environ.get("TBHBDEV_ISSUE_SNAPSHOT") or ".tbhbdev/issue-snapshot.sqlite3"
    )
    credential = os.environ.get("TBHBDEV_SNAPSHOT_CREDENTIAL") or "default"
    return IssueSnapshotStore(db_path, SnapshotScope(credential, tuple(repos)))


def _read_decisions(args: argparse.Namespace) -> int:
    try:
        store = snapshot_store(args.repo)
        snapshot = store.run_snapshot(offline=True)
        rows = [
            row
            for row in snapshot.rows["issue"]
            if row.get("repo") in store.scope.access_set
        ]
        decisions = read_rulings(rows, args)
    except (OSError, sqlite3.Error) as exc:
        raise Refused(str(exc)) from exc
    if not (args.json or decisions):
        print("No matching decisions.")
        return 0
    result = {
        "decisions": decisions,
        "result": "matches" if decisions else "no matches",
        "index_age_seconds": snapshot.age_seconds,
    }
    print(json.dumps(result, indent=None if args.json else 2))
    return 0


def main(argv: list[str], prog: str) -> int:
    """Read Decision records from the authorized issue snapshot."""
    parser = argparse.ArgumentParser(prog=f"{prog} decision")
    decisions = parser.add_subparsers(dest="decision_verb", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--repo", action="append", required=True, metavar="OWNER/REPO")
    common.add_argument(
        "--at", type=date.fromisoformat, default=datetime.now(UTC).date()
    )
    common.add_argument(
        "--history", action="store_true", help="Include issue comments."
    )
    common.add_argument("--json", action="store_true")
    for verb in ("show", "view", "search", "list", "precedent"):
        read = decisions.add_parser(verb, parents=[common])
        if verb != "list":
            read.add_argument("term")
        if verb == "precedent":
            read.add_argument("--scope", action="append", default=[])
    parser.set_defaults(run=_read_decisions)
    return runner.main(parser, argv, Refused)
