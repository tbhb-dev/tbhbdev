"""Execute snapshot-backed issue view and list commands."""

import argparse
import json
import os
import re
import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Literal, NamedTuple, cast

import httpx2

from tbhbdev import runner
from tbhbdev.adr_decision import graph_rulings, lint_rulings, read_rulings
from tbhbdev.adr_decision_trail import index_decisions
from tbhbdev.content.issue.snapshot import IssueSnapshotStore, SnapshotScope
from tbhbdev.content.issue.snapshot_source import fetch_issue, fetch_work_item
from tbhbdev.content.issue_client import GitHubClient, IssueRef
from tbhbdev.content.model import Refused
from tbhbdev.support.git import git

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from tbhbdev.content.issue_client import Client
    from tbhbdev.support.json import Json

BACKLOG_SECONDS = 60
CURRENT_REVISION = "current"
_GITHUB_REMOTE = re.compile(
    r"(?:[a-z][a-z0-9+.-]*://(?:[^/@\s]+@)?(?:ssh\.)?github\.com(?::\d+)?/"
    r"|(?:[^@/:\s]+@)?github\.com:)",
    re.IGNORECASE,
)
_NAME_WITH_OWNER = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9-]*/(?!\.+(?:/|\Z))[A-Za-z0-9_.-]+"
)


def issue_repository(text: str) -> str:
    """Return ``text`` when it names a repository as ``owner/repo``."""
    if not _NAME_WITH_OWNER.fullmatch(text):
        message = "expected owner/repo"
        raise argparse.ArgumentTypeError(message)
    return text


class SnapshotReadOps(NamedTuple):
    """Callbacks shared with live issue reads."""

    validate_repo: Callable[[str], str]
    resolve_reference: Callable[[list[Json], str], list[Json]]
    view_issue: Callable[[list[Json], list[str], IssueRef | str], Json | None]
    matches: Callable[[Json, Mapping[str, str]], bool]
    emit: Callable[
        [argparse.Namespace, Json, list[Json], Sequence[str], list[str]], int
    ]


class Delivery(NamedTuple):
    """One gateway delivery, read as a hint that an object changed."""

    delivery_id: str
    kind: Literal["issue", "work_item"]
    key: str


def refresh_events(
    store: IssueSnapshotStore, api: Client, deliveries: Sequence[Delivery], cursor: int
) -> None:
    """Fetch the current object behind each delivery and commit it with CURSOR.

    A delivery only names an object, so drops, repeats and reordering do not
    change the result. A failed fetch raises before anything is written.
    """
    hinted = {
        d.delivery_id: (d.kind, d.key.casefold() if d.kind == "issue" else d.key)
        for d in deliveries
    }
    upserts: dict[str, dict[str, Json]] = {"issue": {}, "work_item": {}}
    deletes: dict[str, set[str]] = {"issue": set(), "work_item": set()}
    for kind, key in dict.fromkeys(hinted.values()):
        if kind == "issue" and key.rpartition("#")[0] not in store.scope.access_set:
            msg = f"delivery for {key} is outside the snapshot access set"
            raise Refused(msg)
        row = fetch_issue(api, key) if kind == "issue" else fetch_work_item(api, key)
        if row is None:
            deletes[kind].add(key)
        else:
            upserts[kind][key] = row
    store.apply_refresh(upserts, deletes, max(cursor, store.event_cursor()))


def _delivery(event: Json, *, plan_events: bool) -> Delivery | None:
    payload = event.get("payload")
    payload = payload if isinstance(payload, dict) else {}
    item, issue = payload.get("projects_v2_item"), payload.get("issue")
    repo = payload.get("repository")
    delivery_id = str(event.get("delivery_id", event.get("seq")))
    if isinstance(item, dict) and isinstance(item.get("node_id"), str):
        return Delivery(delivery_id, "work_item", item["node_id"])
    if isinstance(issue, dict) and isinstance(repo, dict):
        if (
            not plan_events
            and isinstance(issue_type := issue.get("type"), dict)
            and issue_type.get("name") == "Plan"
        ):
            return None
        return Delivery(delivery_id, "issue", f"{repo['full_name']}#{issue['number']}")
    return None


def read_gateway_page(url: str, after: int) -> tuple[Json, list[Json], int]:
    """Read one unfiltered gateway page after AFTER: the page, its events, last_seq."""
    headers = {
        "Authorization": f"Bearer {os.environ.get('TBHBDEV_EVENT_GATEWAY_TOKEN')}"
    }
    try:
        reply = httpx2.get(
            f"{url.rstrip('/')}/v1/events",
            params={"after": after},
            headers=headers,
            timeout=10.0,
        )
        page = reply.raise_for_status().json()
        return page, cast("list[Json]", page["events"]), int(page["last_seq"])
    except (httpx2.HTTPError, ValueError, KeyError, TypeError) as exc:
        msg = f"event gateway read failed: {exc}"
        raise Refused(msg) from exc


def _refresh_from_gateway(store: IssueSnapshotStore, url: str) -> None:
    """Apply gateway events after the stored cursor, one page at a time."""
    api, after = GitHubClient(), store.event_cursor()
    plan_events = os.environ.get("TBHBDEV_PLAN_SNAPSHOT_EVENTS") == "1"
    while True:
        page, events, last = read_gateway_page(url, after)
        if gap := cast("Json | None", page.get("gap")):
            msg = (
                f"event gateway retention gap: sequences {gap.get('from')} through "
                f"{gap.get('to')} are no longer retained; full snapshot "
                "resynchronization is required"
            )
            raise Refused(msg)
        if last <= after:
            return
        access = store.scope.access_set
        found = [
            d
            for event in events
            if (d := _delivery(event, plan_events=plan_events))
            and (d.kind != "issue" or d.key.casefold().rpartition("#")[0] in access)
        ]
        refresh_events(store, api, found, last)
        after = last


def behind_gateway(store: IssueSnapshotStore, url: str) -> str | None:
    """Say why the snapshot may not be trusted, or None when it keeps up."""
    page, events, _ = read_gateway_page(url, store.event_cursor())
    if page.get("gap"):
        return (
            "event gateway retention gap; "
            "rebuild with tbhbdev issue pickup without --snapshot"
        )
    stamps = [
        datetime.fromisoformat(stamp)
        for e in events
        if isinstance(stamp := e.get("received_at"), str)
    ]
    if stamps and (datetime.now(UTC) - min(stamps)).total_seconds() > BACKLOG_SECONDS:
        return "gateway backlog older than 60 seconds; run tbhbdev issue refresh"
    return None


def refresh_main(argv: list[str], prog: str) -> int:
    """Apply gateway events to the snapshot; GitHub is only read."""
    parser = argparse.ArgumentParser(prog=f"{prog} refresh")
    parser.add_argument("--repo", action="append", required=True, metavar="OWNER/REPO")
    parser.set_defaults(run=_refresh)
    return runner.main(parser, argv, Refused)


def _refresh(args: argparse.Namespace) -> int:
    if not (gateway := os.environ.get("TBHBDEV_EVENT_GATEWAY")):
        msg = "TBHBDEV_EVENT_GATEWAY must name the event gateway"
        raise Refused(msg)
    store = snapshot_store(args.repo)
    _refresh_from_gateway(store, gateway)
    print(json.dumps({"cursor": store.event_cursor()}))
    return 0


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
    first_page = args.limit is not None and not filters and cursor_val == 0
    use_pin = isinstance(cursor_val, str) or first_page
    if use_pin and getattr(args, "revision", None) is None:
        reader = os.environ.get("TBHBDEV_SNAPSHOT_READER") or "default"
        limit = args.limit or max(len(rows), 1)
        cursor_arg = cursor_val if isinstance(cursor_val, str) else None
        return store.page("issue", reader, limit=limit, cursor=cursor_arg)
    return _filter_page(rows, filters, ops, cast("int", cursor_val), args.limit)


def _filter_page(
    rows: list[Json],
    filters: Mapping[str, str],
    ops: SnapshotReadOps,
    offset: int,
    limit: int | None,
) -> tuple[list[Json], int | None]:
    if "type" in filters and any("type" not in row for row in rows):
        msg = "snapshot rows are missing issue type; refresh the snapshot"
        raise Refused(msg)
    filtered = [row for row in rows if ops.matches(row, filters)] if filters else rows
    end = offset + limit if limit is not None else len(filtered)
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
    result: Json = {"schema_version": 1, "complete": True, "problems": []}
    if (revision := getattr(args, "revision", None)) is not None:
        reader = os.environ.get("TBHBDEV_SNAPSHOT_READER") or "default"
        rows, result["revision"] = store.issue_revision(
            reader, revision if revision != CURRENT_REVISION else ""
        )
    else:
        gateway = os.environ.get("TBHBDEV_EVENT_GATEWAY")
        if ref is None and gateway and not getattr(args, "offline", False):
            _refresh_from_gateway(store, gateway)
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


def snapshot_store(repos: Sequence[str]) -> IssueSnapshotStore:
    """Open the configured snapshot for the requested repository access set."""
    db_path = Path(
        os.environ.get("TBHBDEV_ISSUE_SNAPSHOT") or ".tbhbdev/issue-snapshot.sqlite3"
    )
    credential = os.environ.get("TBHBDEV_SNAPSHOT_CREDENTIAL") or "default"
    return IssueSnapshotStore(db_path, SnapshotScope(credential, tuple(repos)))


_INSPECT = {"graph": graph_rulings, "lint": lint_rulings}


def _index(rows: list[Json], args: argparse.Namespace) -> int:
    """Regenerate the index file, or with --check only report that it drifted."""
    text, digests = index_decisions(rows)
    drift = not args.file.exists() or args.file.read_text(encoding="utf-8") != text
    if drift and not args.check:
        args.file.write_text(text, encoding="utf-8")
    print(
        json.dumps(
            {"drift": drift, "written": drift and not args.check} | {"months": digests}
        )
    )
    return 1 if drift and args.check else 0


def _read_decisions(args: argparse.Namespace) -> int:
    try:
        store = snapshot_store(args.repo)
        snapshot = store.run_snapshot(offline=True)
        rows = [
            row
            for row in snapshot.rows["issue"]
            if row.get("repo") in store.scope.access_set
        ]
        if args.decision_verb == "index":
            return _index(rows, args)
        if args.decision_verb in _INSPECT:
            report = _INSPECT[args.decision_verb](rows, args)
            print(json.dumps(report, indent=None if args.json else 2))
            found = cast("list[Json]", report.get("findings", []))
            return int(any(f["severity"] == "error" for f in found))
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


def _depth(raw: str) -> int:
    if not raw.isdecimal():
        msg = f"expected a whole number of links, got {raw!r}"
        raise argparse.ArgumentTypeError(msg)
    return int(raw)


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
    for verb in (
        "show",
        "view",
        "search",
        "list",
        "precedent",
        "graph",
        "lint",
        "index",
    ):
        read = decisions.add_parser(verb, parents=[common])
        if verb == "index":
            read.add_argument("--file", type=Path, required=True)
            read.add_argument("--check", action="store_true")
        if verb not in {"list", "lint", "index"}:
            read.add_argument("term")
        if verb == "graph":
            read.add_argument("--depth", type=_depth, default=1)
        if verb == "precedent":
            read.add_argument("--scope", action="append", default=[])
    parser.set_defaults(run=_read_decisions)
    return runner.main(parser, argv, Refused)
