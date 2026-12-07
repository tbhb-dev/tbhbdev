"""Read event gateway hints and complete pages from GitHub."""

from datetime import UTC, datetime, timedelta
from time import sleep
from typing import TYPE_CHECKING, NoReturn, cast

from tbhbdev.content.issue_client import SubprocessError
from tbhbdev.content_model import Refused
lazy from tbhbdev.gh_app.shim import limits

if TYPE_CHECKING:
    import sqlite3
    from collections.abc import Callable

    from tbhbdev.content.issue_client import Client
    from tbhbdev.content_model import Json

EVENT_SCHEMA = """CREATE TABLE IF NOT EXISTS snapshot_event_position (
id INTEGER PRIMARY KEY CHECK (id = 1), seq INTEGER NOT NULL,
compared_on TEXT NOT NULL, work_project TEXT);
CREATE TABLE IF NOT EXISTS snapshot_deliveries (delivery TEXT PRIMARY KEY);"""
_MAX_BACKLOG = timedelta(seconds=60)
# Leave room for a repository page and its nested connections.
_PAGE_COST_ALLOWANCE = 10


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
    """Keep the configured GitHub reserve available during a refresh."""

    def __init__(self, api: Client) -> None:
        self.api = api
        _, self.floor = limits()
        self.remaining = self._quota()

    def _quota(self) -> int:
        return _remaining(self.api.rest("GET", "/rate_limit"), "resources", "graphql")

    def graphql(self, query: str, variables: Json) -> Json:
        query = query.replace("{", "{ rateLimit { remaining } ", 1)
        retried = False
        while True:
            if self.remaining < self.floor + _PAGE_COST_ALLOWANCE:
                _refuse("GitHub GraphQL reserve reached")
            try:
                answer = self.api.graphql(query, variables)
            except SubprocessError as exc:
                detail = f"{exc} {getattr(exc, 'stderr', '')}".casefold()
                if "429" not in detail and "rate limit" not in detail:
                    raise
                if retried:
                    _refuse("GitHub throttled the refresh after one retry")
                retried = True
                self.remaining = self._quota()
                if self.remaining >= self.floor + _PAGE_COST_ALLOWANCE:
                    sleep(60)
                continue
            self.remaining = _remaining(answer, "data", "rateLimit")
            return answer


def _consume_page(
    conn: sqlite3.Connection, page: Json, cursor: int
) -> tuple[int, bool]:
    match page:
        case {"last_seq": int(after), "events": list(events)} if after >= cursor:
            pass
        case _:
            _refuse("invalid event gateway page")
    gap = bool(page.get("gap"))
    refresh = gap
    backlog_cutoff = datetime.now(UTC) - _MAX_BACKLOG
    previous = cursor
    for event in cast("list[Json]", events):
        if not isinstance(event, dict):
            _refuse("invalid event gateway envelope")
        seq, received = event.get("seq"), event.get("received_at")
        if (
            type(seq) is not int
            or not previous < seq <= after
            or not isinstance(received, str)
        ):
            _refuse("invalid event gateway sequence or timestamp")
        received_at = datetime.fromisoformat(received)
        if received_at.tzinfo is None:
            _refuse("invalid event gateway timestamp")
        refresh |= seq != previous + 1 or received_at < backlog_cutoff
        previous = seq
        kind = event.get("event")
        if (
            event.get("provider") == "github"
            and isinstance(kind, str)
            and (
                kind in {"issues", "sub_issues", "label", "repository"}
                or kind.startswith(("issue_", "projects_v2", "pull_request"))
            )
        ):
            delivery = event.get("delivery")
            if not isinstance(delivery, str) or not delivery:
                _refuse("invalid event gateway delivery ID")
            inserted = conn.execute(
                "INSERT OR IGNORE INTO snapshot_deliveries VALUES (?)", (delivery,)
            )
            refresh |= inserted.rowcount == 1
    if previous != after and (events or not gap):
        _refuse("event gateway cursor does not match its deliveries")
    return after, refresh


def catch_up(
    conn: sqlite3.Connection, page: Callable[[int], Json], cursor: int
) -> tuple[int, bool]:
    """Drain the unfiltered feed and deduplicate in the caller's transaction."""
    refresh = False
    while True:
        after, dirty = _consume_page(conn, page(cursor), cursor)
        refresh |= dirty
        if after == cursor:
            return cursor, refresh
        cursor = after


def graphql(
    read: Callable[[str, Json], Json], query: str, variables: Json, context: str
) -> Json:
    try:
        resp = read(query, variables)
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


def paginate(
    page_fn: Callable[[str | None], object], context: str, initial: object = None
) -> list[Json]:
    nodes, seen, cursor, has_next = cast("list[Json]", []), set[str](), None, True
    if initial is not None:
        nodes, has_next, cursor = page_info(initial, context)
    while has_next:
        if initial is not None or cursor is not None:
            if cursor in seen:
                _refuse(f"{context}: missing or repeated cursor")
            seen.add(cast("str", cursor))
        batch, has_next, cursor = page_info(page_fn(cursor), context)
        nodes.extend(batch)
        initial = True
    return nodes


def link_address(node: object) -> str | None:
    repo = node.get("repository") if isinstance(node, dict) else None
    name = repo.get("nameWithOwner") if isinstance(repo, dict) else None
    number = node.get("number") if isinstance(node, dict) else None
    if isinstance(name, str) and type(number) is int:
        return f"{name.casefold()}#{number}"
    return None
