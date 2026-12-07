"""Execute snapshot-backed issue view and list commands."""

import argparse
import json
import os
import re
import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple, cast

from tbhbdev import runner
from tbhbdev.adr_decision import read_rulings
from tbhbdev.content.issue_client import IssueRef
from tbhbdev.content.issue_snapshot import IssueSnapshotStore, SnapshotScope
from tbhbdev.content_model import Refused
from tbhbdev.support.git import git

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from tbhbdev.content_model import Json

_GITHUB_REMOTE = re.compile(
    r"(?:[a-z][a-z0-9+.-]*://(?:[^/@\s]+@)?(?:ssh\.)?github\.com(?::\d+)?/"
    r"|(?:[^@/:\s]+@)?github\.com:)",
    re.IGNORECASE,
)
_NAME_WITH_OWNER = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9-]*/(?!\.+(?:/|\Z))[A-Za-z0-9_.-]+"
)


class SnapshotReadOps(NamedTuple):
    """Callbacks shared with live issue reads."""

    validate_repo: Callable[[str], str]
    resolve_reference: Callable[[list[Json], str], list[Json]]
    view_issue: Callable[[list[Json], list[str], IssueRef | str], Json | None]
    matches: Callable[[Json, Mapping[str, str]], bool]
    emit: Callable[
        [argparse.Namespace, Json, list[Json], Sequence[str], list[str]], int
    ]


def _parse_github_repo(url: str) -> str | None:
    cleaned = url.strip()
    if (prefix := _GITHUB_REMOTE.match(cleaned)) and _NAME_WITH_OWNER.fullmatch(
        repo := cleaned[prefix.end() :].removesuffix("/").removesuffix(".git")
    ):
        return repo
    return None


def _origin_repo() -> str:
    for args in (
        ("remote", "get-url", "origin"),
        ("remote", "get-url", "--push", "origin"),
    ):
        code, url = git(*args)
        if code == 0 and (repo := _parse_github_repo(url)):
            return repo
    msg = "cannot resolve the current GitHub repository; supply --repo"
    raise RuntimeError(msg)


def _snapshot_repos(
    args: argparse.Namespace,
    ref: IssueRef | str | None,
    ops: SnapshotReadOps,
) -> list[str]:
    if args.repo:
        return [ops.validate_repo(repo) for repo in args.repo]
    if isinstance(ref, IssueRef):
        return [ops.validate_repo(f"{ref.owner}/{ref.repo}")]
    return [ops.validate_repo(_origin_repo())]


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
    if "type" in filters and any("type" not in row for row in rows):
        msg = "snapshot rows are missing issue type; refresh the snapshot"
        raise Refused(msg)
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
    if ref is None and filters and isinstance(getattr(args, "cursor", 0), str):
        msg = "snapshot cursor cannot be used with list filters"
        raise argparse.ArgumentTypeError(msg)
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
