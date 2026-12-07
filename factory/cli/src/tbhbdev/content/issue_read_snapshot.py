"""Execute snapshot-backed issue view and list commands."""

import argparse
import os
import re
import sqlite3
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple, cast

import httpx2

from tbhbdev.content.issue_client import GitHubClient, IssueRef, SubprocessError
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


def _refresh(store: IssueSnapshotStore, endpoint: str) -> None:
    token = os.environ.get("EVENT_GATEWAY_TOKEN")
    if not token and (token_file := os.environ.get("EVENT_GATEWAY_TOKEN_FILE")):
        token = Path(token_file).read_text(encoding="utf-8").strip()
    if not token:
        msg = "event gateway read token is missing"
        raise Refused(msg)

    with httpx2.Client(
        base_url=endpoint, headers={"Authorization": f"Bearer {token}"}, timeout=10
    ) as gateway:

        def page(after: int) -> Json:
            response = gateway.get("v1/events", params={"after": after})
            return cast("Json", response.raise_for_status().json())

        store.refresh_events(
            GitHubClient(),
            page,
            work_project=os.environ.get("TBHBDEV_SNAPSHOT_WORK_PROJECT"),
        )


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
    db_path = Path(
        os.environ.get("TBHBDEV_ISSUE_SNAPSHOT") or ".tbhbdev/issue-snapshot.sqlite3"
    )
    credential = os.environ.get("TBHBDEV_SNAPSHOT_CREDENTIAL") or "default"
    store = IssueSnapshotStore(db_path, SnapshotScope(credential, tuple(repos)))
    result: Json = {"schema_version": 1, "complete": True, "problems": []}
    endpoint = os.environ.get("EVENT_GATEWAY_URL")
    if endpoint and args.snapshot and not isinstance(getattr(args, "cursor", 0), str):
        try:
            _refresh(store, endpoint)
        except (
            KeyError,
            OSError,
            RuntimeError,
            TypeError,
            ValueError,
            sqlite3.Error,
            SubprocessError,
            httpx2.HTTPError,
        ) as exc:
            problems = [f"snapshot refresh incomplete: {exc}"]
            result.update(complete=False, problems=problems)
            return ops.emit(args, result, [], sections, problems)
    rows = store.run_snapshot(offline=True).rows["issue"]
    repo_set = {repo.casefold() for repo in repos}
    rows = [row for row in rows if str(row.get("repo", "")).casefold() in repo_set]
    if ref is not None:
        matched, issue = _snapshot_view(rows, ref, ops)
        result["issue"] = issue
        return ops.emit(args, result, matched, sections, [])
    page, next_cursor = _snapshot_list(args, store, rows, filters, ops)
    result.update(issues=page, next_cursor=next_cursor)
    return ops.emit(args, result, page, sections, [])
