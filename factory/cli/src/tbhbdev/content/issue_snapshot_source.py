"""Read GitHub pages and reconcile event hints for issue snapshots."""

from datetime import UTC, datetime, timedelta
from subprocess import SubprocessError  # nosec B404
from time import sleep
from typing import TYPE_CHECKING, NoReturn, cast

from tbhbdev.content_model import Refused

if TYPE_CHECKING:
    from collections.abc import Callable
    from sqlite3 import Connection

    from tbhbdev.content.issue_client import Client
    from tbhbdev.content_model import Json

EVENT_SCHEMA = """CREATE TABLE IF NOT EXISTS snapshot_event_position (
id INTEGER PRIMARY KEY CHECK (id = 1), seq INTEGER NOT NULL,
compared_on TEXT NOT NULL, work_project TEXT);
CREATE TABLE IF NOT EXISTS snapshot_deliveries (delivery TEXT PRIMARY KEY);"""
_MAX_BACKLOG = timedelta(seconds=60)
# Keep 1,000 points in reserve and allow 10 points for the next page.
_MIN_GRAPHQL_REMAINING = 1010


def _refuse(message: str) -> NoReturn:
    raise Refused(message)


def _remaining(answer: Json, root: str, key: str) -> int:
    data = answer.get(root)
    limit = data.get(key) if isinstance(data, dict) else None
    remaining = limit.get("remaining") if isinstance(limit, dict) else None
    if type(remaining) is not int:
        _refuse("GitHub GraphQL quota unavailable")
    return remaining


class RefreshClient:
    """Keep a GitHub GraphQL reserve available during a refresh."""

    def __init__(self, api: Client) -> None:
        self._graphql = api.graphql
        self.rest = api.rest
        self.remaining = self._quota()

    def _quota(self) -> int:
        return _remaining(self.rest("GET", "/rate_limit"), "resources", "graphql")

    def graphql(self, query: str, variables: Json) -> Json:
        query = query.replace("{", "{ rateLimit { remaining } ", 1)
        retried = False
        while True:
            if self.remaining < _MIN_GRAPHQL_REMAINING:
                _refuse("GitHub GraphQL reserve reached")
            try:
                answer = self._graphql(query, variables)
            except SubprocessError as exc:
                detail = f"{exc} {getattr(exc, 'stderr', '')}".casefold()
                if "429" not in detail and "rate limit" not in detail:
                    raise
                if retried:
                    _refuse("GitHub throttled the refresh after one retry")
                retried = True
                self.remaining = self._quota()
                if self.remaining >= _MIN_GRAPHQL_REMAINING:
                    sleep(60)
                continue
            self.remaining = _remaining(answer, "data", "rateLimit")
            return answer


def _consume_page(conn: Connection, page: Json, cursor: int) -> tuple[int, bool]:
    match page:
        case {"last_seq": int(after), "events": list(events)} if after >= cursor:
            pass
        case _:
            _refuse("invalid event gateway page")
    gap = refresh = bool(page.get("gap"))
    backlog_cutoff = datetime.now(UTC) - _MAX_BACKLOG
    for event in cast("list[Json]", events):
        seq = cast("int", event["seq"])
        if not cursor < seq <= after:
            _refuse("invalid event gateway sequence")
        received_at = datetime.fromisoformat(cast("str", event["received_at"]))
        refresh |= seq != cursor + 1 or received_at < backlog_cutoff
        cursor = seq
        kind = cast("str", event["event"])
        if event["provider"] == "github" and (
            kind in {"issues", "sub_issues", "label", "repository"}
            or kind.startswith(("issue_", "projects_v2", "pull_request"))
        ):
            inserted = conn.execute(
                "INSERT OR IGNORE INTO snapshot_deliveries VALUES (?)",
                (event["delivery"],),
            )
            refresh |= inserted.rowcount == 1
    if cursor != after and (events or not gap):
        _refuse("event gateway cursor does not match its deliveries")
    return after, refresh


def graphql(api: Client, query: str, variables: Json, context: str) -> Json:
    try:
        resp = api.graphql(query, variables)
    except (OSError, RuntimeError, ValueError, SubprocessError) as exc:
        _refuse(f"{context}: {exc}")
    if not isinstance(resp, dict) or resp.get("errors"):
        _refuse(f"{context}: GraphQL error")
    data = resp.get("data")
    if not isinstance(data, dict):
        _refuse(f"{context}: missing data")
    return data


def page_info(conn: object, context: str) -> tuple[list[Json], bool, str | None]:
    if not isinstance(conn, dict):
        _refuse(f"{context}: missing connection")
    nodes, info = conn.get("nodes"), conn.get("pageInfo")
    if not isinstance(nodes, list) or not isinstance(info, dict):
        _refuse(f"{context}: invalid page")
    has_next, cursor = info.get("hasNextPage"), info.get("endCursor")
    if not isinstance(has_next, bool) or (has_next and not isinstance(cursor, str)):
        _refuse(f"{context}: invalid pageInfo")
    if not all(isinstance(n, dict) for n in cast("list[object]", nodes)):
        _refuse(f"{context}: restricted node in page")
    return cast("list[Json]", nodes), has_next, cast("str | None", cursor)


def link_address(node: object) -> str | None:
    repo = node.get("repository") if isinstance(node, dict) else None
    name = repo.get("nameWithOwner") if isinstance(repo, dict) else None
    number = node.get("number") if isinstance(node, dict) else None
    if isinstance(name, str) and type(number) is int:
        return f"{name.casefold()}#{number}"
    return None


def refresh_due(
    conn: Connection, page: Callable[[int], Json], work_project: str | None
) -> bool:
    """Record the gateway position in the caller's transaction and report stale data."""
    prior = conn.execute(
        "SELECT seq, compared_on, work_project FROM snapshot_event_position"
    ).fetchone()
    cursor, compared_on, project = prior or (0, "", None)
    today = datetime.now(UTC).date().isoformat()
    refresh = compared_on != today or project != work_project
    while True:
        after, dirty = _consume_page(conn, page(cursor), cursor)
        refresh |= dirty
        if after == cursor:
            break
        cursor = after
    conn.execute(
        "INSERT OR REPLACE INTO snapshot_event_position VALUES (1, ?, ?, ?)",
        (cursor, today, work_project),
    )
    return refresh
