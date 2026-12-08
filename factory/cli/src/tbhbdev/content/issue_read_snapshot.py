"""Execute snapshot-backed issue view and list commands."""

import argparse
import json
import os
import re
import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING, Literal, NamedTuple, cast

import httpx2

from tbhbdev import runner
from tbhbdev.adr_decision import read_rulings
from tbhbdev.content.issue_client import GitHubClient, IssueRef
from tbhbdev.content.issue_snapshot import EventBatch, IssueSnapshotStore, SnapshotScope
from tbhbdev.content.issue_snapshot_source import fetch_issue, fetch_work_item
from tbhbdev.content_model import Refused
from tbhbdev.support.git import git

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from tbhbdev.content.issue_client import Client
    from tbhbdev.content_model import Json

_GITHUB_REMOTE = re.compile(
    r"(?:[a-z][a-z0-9+.-]*://(?:[^/@\s]+@)?(?:ssh\.)?github\.com(?::\d+)?/"
    r"|(?:[^@/:\s]+@)?github\.com:)",
    re.IGNORECASE,
)
_NAME_WITH_OWNER = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9-]*/(?!\.+(?:/|\Z))[A-Za-z0-9_.-]+"
)
_MAX_BACKLOG = 60
_RELATION_EVENTS = {"sub_issues", "issue_dependencies", "issue_relates_to"}
_EDGE_ENDPOINTS = 2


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
    store: IssueSnapshotStore,
    api: Client,
    deliveries: Sequence[Delivery],
    window: tuple[int, int],
    work_project: str | None,
) -> None:
    """Fetch current objects and commit the rows, receipts, and cursor together."""
    pending = store.pending_deliveries({d.delivery_id for d in deliveries})
    hinted = dict.fromkeys(
        (d.kind, d.key.casefold() if d.kind == "issue" else d.key)
        for d in deliveries
        if d.delivery_id in pending
    )
    upserts: dict[str, dict[str, Json]] = {"issue": {}, "work_item": {}}
    deletes: dict[str, set[str]] = {"issue": set(), "work_item": set()}
    for kind, key in hinted:
        if kind == "issue" and key.rpartition("#")[0] not in store.scope.access_set:
            msg = f"delivery for {key} is outside the snapshot access set"
            raise Refused(msg)
        row = (
            fetch_issue(api, key)
            if kind == "issue"
            else fetch_work_item(api, key, work_project)
        )
        if row is None:
            deletes[kind].add(key)
        else:
            upserts[kind][key] = row
    store.apply_refresh(upserts, deletes, EventBatch(*window, pending))


def _issue_address(issue: object, repository: object) -> str | None:
    if not isinstance(issue, dict) or "pull_request" in issue:
        return None
    number = issue.get("number")
    url = issue.get("repository_url")
    repo = url.partition("/repos/")[2] if isinstance(url, str) else repository
    if (
        isinstance(repo, str)
        and _NAME_WITH_OWNER.fullmatch(repo)
        and type(number) is int
    ):
        return f"{repo.casefold()}#{number}"
    return None


def _issue_deliveries(event: Json, repos: tuple[str, ...]) -> list[Delivery] | None:
    kind, repo = str(event["event"]), event.get("repository")
    payload = cast("Json", event["payload"])
    endpoints = {
        address
        for name in (
            "issue",
            "parent_issue",
            "sub_issue",
            "blocked_issue",
            "blocking_issue",
            "related_issue",
        )
        if (address := _issue_address(payload.get(name), repo))
    }
    scoped = [a for a in sorted(endpoints) if a.rpartition("#")[0] in repos]
    missing_endpoint = kind in _RELATION_EVENTS and len(endpoints) < _EDGE_ENDPOINTS
    removed_issue = kind == "issues" and payload.get("action") in {
        "deleted",
        "transferred",
    }
    if (missing_endpoint or removed_issue) and (scoped or repo in repos):
        return None
    # Pickup reads PR prerequisites live using the same client.
    return [Delivery(str(event["delivery"]), "issue", address) for address in scoped]


def _deliveries(
    event: Json, repos: tuple[str, ...], project: str | None
) -> list[Delivery] | None:
    if event.get("provider") != "github":
        return []
    kind = str(event["event"])
    if not project or kind not in {"projects_v2", "projects_v2_item"}:
        return _issue_deliveries(event, repos)
    payload = cast("Json", event["payload"])
    changed = payload.get(kind)
    record = changed if isinstance(changed, dict) else {}
    project_key = "node_id" if kind == "projects_v2" else "project_node_id"
    if record.get(project_key, project) != project:
        return []
    item_id = record.get("node_id")
    if (
        kind == "projects_v2_item"
        and payload.get("action") != "deleted"
        and isinstance(item_id, str)
    ):
        return [Delivery(str(event["delivery"]), "work_item", item_id)]
    return None


class _GatewayPage(NamedTuple):
    events: list[Json]
    cursor: int
    needs_full_read: bool

    @classmethod
    def read(
        cls, url: str, token: str, after: int, *, rebuild_on_gap: bool
    ) -> _GatewayPage:
        try:
            response = httpx2.get(
                f"{url.rstrip('/')}/v1/events",
                params={"after": after},
                headers={"Authorization": f"Bearer {token}"},
                timeout=10.0,
            )
            page = response.raise_for_status().json()
            events, last = cast("list[Json]", page["events"]), int(page["last_seq"])
            gap = cast("Json | None", page.get("gap"))
            if gap and not rebuild_on_gap:
                msg = (
                    f"event gateway retention gap: sequences {gap.get('from')} through "
                    f"{gap.get('to')} are no longer retained; full snapshot "
                    "resynchronization is required"
                )
                raise Refused(msg)
            sequences = {event["seq"] for event in events}
            gapped = (
                bool(gap)
                or last != after + len(events)
                or sequences != set(range(after + 1, after + 1 + len(events)))
            )
            now = datetime.now(UTC)
            late = any(
                (
                    now - datetime.fromisoformat(str(event["received_at"]))
                ).total_seconds()
                > _MAX_BACKLOG
                for event in events
            )
        except (
            httpx2.HTTPError,
            ValueError,
            LookupError,
            TypeError,
            AttributeError,
        ) as exc:
            msg = f"event gateway read failed: {exc}"
            raise Refused(msg) from exc
        if last < after:
            msg = "event gateway cursor moved backward"
            raise Refused(msg)
        return cls(events, last, gapped or late)

    @property
    def delivery_ids(self) -> set[str]:
        return {
            str(event["delivery"])
            for event in self.events
            if event.get("provider") == "github"
        }

    def hints(
        self, repos: tuple[str, ...], project: str | None
    ) -> list[Delivery] | None:
        hints: list[Delivery] = []
        for event in self.events:
            found = _deliveries(event, repos, project)
            if found is None:
                return None
            hints.extend(found)
        return hints


def refresh_from_gateway(
    store: IssueSnapshotStore, api: Client, url: str, *, rebuild_on_gap: bool
) -> None:
    """Bring the snapshot up to date before a loop can use it."""
    token = os.environ.get("TBHBDEV_EVENT_GATEWAY_TOKEN")
    if not token:
        msg = "event gateway read requires a token"
        raise Refused(msg)
    after, compared, saved_project = store.event_state()
    project = os.environ.get("TBHBDEV_WORK_PROJECT") or saved_project
    repair = (
        compared is None
        or datetime.now(UTC) - compared >= timedelta(days=1)
        or project != saved_project
    )
    start, deadline = after, monotonic() + _MAX_BACKLOG
    covered: set[str] = set()
    while monotonic() < deadline:
        page = _GatewayPage.read(url, token, after, rebuild_on_gap=rebuild_on_gap)
        hints = page.hints(store.scope.access_set, project)
        repair |= page.needs_full_read or hints is None
        if not repair and after == page.cursor:
            return
        if not repair:
            refresh_events(store, api, hints or [], (after, page.cursor), project)
            start = page.cursor
        elif after == page.cursor:
            store.bootstrap(
                api, work_project=project, events=EventBatch(start, after, covered)
            )
            covered.clear()
            repair, start = False, after
        else:
            covered.update(store.pending_deliveries(page.delivery_ids))
        after = page.cursor
    msg = "incomplete snapshot: event gateway backlog did not clear in 60 seconds"
    raise Refused(msg)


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
    gateway = os.environ.get("TBHBDEV_EVENT_GATEWAY")
    if ref is None and gateway and not getattr(args, "offline", False):
        refresh_from_gateway(store, GitHubClient(), gateway, rebuild_on_gap=False)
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
