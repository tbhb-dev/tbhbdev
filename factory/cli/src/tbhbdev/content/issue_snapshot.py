"""SQLite store for complete issue snapshots scoped to a credential and access set."""

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from subprocess import SubprocessError  # nosec B404
from time import sleep
from typing import TYPE_CHECKING, Literal, NoReturn, cast

from tbhbdev.content_model import Refused

if TYPE_CHECKING:
    from collections.abc import Callable

    from tbhbdev.content.issue_client import Client
    from tbhbdev.content_model import Json

    type ReadGraphQL = Callable[[str, Json], Json]

_F_VALS = """... on IssueFieldTextValue { text: value field {
... on IssueFieldText { name } } } ... on IssueFieldNumberValue { number: value
field { ... on IssueFieldNumber { name } } } ... on IssueFieldDateValue {
date: value field { ... on IssueFieldDate { name } } }
... on IssueFieldSingleSelectValue { selected: name field {
... on IssueFieldSingleSelect { name } } } ... on IssueFieldMultiSelectValue {
multi: value field { ... on IssueFieldMultiSelect { name } } }"""
_LINK = "number repository { nameWithOwner }"
_NESTED = {
    "issueFieldValues": _F_VALS,
    "labels": "name",
    "comments": "id body updatedAt",
    "subIssues": _LINK,
    "blockedBy": _LINK,
    "blocking": _LINK,
    "relatesTo": _LINK,
    "closedByPullRequestsReferences": _LINK,
}
_PR_OPTIONS = ", includeClosedPrs: true"
_W_FIELDS = """... on ProjectV2ItemFieldSingleSelectValue { name field {
... on ProjectV2SingleSelectField { name } } }
... on ProjectV2ItemFieldTextValue { text field { ... on ProjectV2Field { name } } }
... on ProjectV2ItemFieldNumberValue { number field { ... on ProjectV2Field { name } } }
... on ProjectV2ItemFieldDateValue { date field { ... on ProjectV2Field { name } } }"""
_REPO_QUERY = f"""query($owner: String!, $name: String!, $cursor: String) {{
repository(owner: $owner, name: $name) {{
nameWithOwner visibility isArchived defaultBranchRef {{ name }} updatedAt
issues(first: 100, after: $cursor, states: [OPEN, CLOSED]) {{
nodes {{ id number title body state issueType {{ name }} updatedAt
parent {{ {_LINK} }}
issueFieldValues(first: 100) {{ nodes {{ {_F_VALS} }} pageInfo {{
hasNextPage endCursor }} }} labels(first: 100) {{ nodes {{ name }} pageInfo {{
hasNextPage endCursor }} }} comments(first: 100) {{ nodes {{ id body updatedAt }}
pageInfo {{ hasNextPage endCursor }} }}
subIssues(first: 100) {{ nodes {{ {_LINK} }} pageInfo {{ hasNextPage endCursor }} }}
blockedBy(first: 100) {{ nodes {{ {_LINK} }} pageInfo {{ hasNextPage endCursor }} }}
blocking(first: 100) {{ nodes {{ {_LINK} }} pageInfo {{ hasNextPage endCursor }} }}
relatesTo(first: 100) {{ nodes {{ {_LINK} }} pageInfo {{ hasNextPage endCursor }} }}
closedByPullRequestsReferences(first: 100{_PR_OPTIONS}) {{ nodes {{ {_LINK} }}
pageInfo {{ hasNextPage endCursor }} }} }}
pageInfo {{ hasNextPage endCursor }} }} }} }}"""
_WORK_QUERY = f"""query($project: ID!, $cursor: String) {{ node(id: $project) {{
... on ProjectV2 {{ id title items(first: 100, after: $cursor) {{ nodes {{ id updatedAt
content {{ ... on Issue {{ number repository {{ nameWithOwner }} }} }}
fieldValues(first: 100) {{ nodes {{ {_W_FIELDS} }} pageInfo {{
hasNextPage endCursor }} }} }} pageInfo {{ hasNextPage endCursor }} }} }} }} }}"""
_SCHEMA = """CREATE TABLE IF NOT EXISTS snapshot_meta (
id INTEGER PRIMARY KEY CHECK (id = 1), scope_key TEXT NOT NULL,
credential TEXT NOT NULL, access_set_json TEXT NOT NULL, published_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS snapshot_rows (kind TEXT NOT NULL, row_key TEXT NOT NULL,
row_json TEXT NOT NULL, PRIMARY KEY (kind, row_key));
CREATE TABLE IF NOT EXISTS snapshot_revoked (credential TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS snapshot_pins (snapshot_id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS snapshot_pin_rows (snapshot_id TEXT NOT NULL,
kind TEXT NOT NULL, row_key TEXT NOT NULL, row_json TEXT NOT NULL,
PRIMARY KEY (snapshot_id, kind, row_key));
CREATE TABLE IF NOT EXISTS snapshot_event_position (
id INTEGER PRIMARY KEY CHECK (id = 1), seq INTEGER NOT NULL,
compared_on TEXT NOT NULL, work_project TEXT);
CREATE TABLE IF NOT EXISTS snapshot_deliveries (delivery TEXT PRIMARY KEY);"""
_PREFIX = "snap"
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


class _RefreshClient:
    """Keep a GitHub GraphQL reserve available during a refresh."""

    def __init__(self, api: Client) -> None:
        self.api = api
        self.remaining = self._quota()

    def _quota(self) -> int:
        return _remaining(self.api.rest("GET", "/rate_limit"), "resources", "graphql")

    def graphql(self, query: str, variables: Json) -> Json:
        query = query.replace("{", "{ rateLimit { remaining } ", 1)
        retried = False
        while True:
            if self.remaining < _MIN_GRAPHQL_REMAINING:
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
                if self.remaining >= _MIN_GRAPHQL_REMAINING:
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
        seq = cast("int", event["seq"])
        if not previous < seq <= after:
            _refuse("invalid event gateway sequence")
        received_at = datetime.fromisoformat(cast("str", event["received_at"]))
        refresh |= seq != previous + 1 or received_at < backlog_cutoff
        previous = seq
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
    if previous != after and (events or not gap):
        _refuse("event gateway cursor does not match its deliveries")
    return after, refresh


def _catch_up(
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


def _digest(*parts: object) -> str:
    return sha256(json.dumps(parts).encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class SnapshotScope:
    """Credential and normalized repository access set for a snapshot store."""

    credential: str
    access_set: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.credential.strip():
            _refuse("snapshot credential must not be blank")
        norm = tuple(
            sorted({r.strip().casefold() for r in self.access_set if r.strip()})
        )
        if any("/" not in r for r in norm):
            _refuse("invalid repository in access set")
        object.__setattr__(self, "access_set", norm)

    @property
    def key(self) -> str:
        b = json.dumps([self.credential, list(self.access_set)]).encode("utf-8")
        return sha256(b).hexdigest()


@dataclass(frozen=True)
class SnapshotResult:
    """Published rows by kind and the seconds since they were published."""

    rows: dict[str, list[Json]]
    age_seconds: float


@dataclass(frozen=True)
class DeliveryEvent:
    """Buffered change delivery captured during snapshot bootstrap."""

    kind: Literal["repository", "issue", "work_item"]
    action: Literal["upsert", "delete"] = "upsert"
    key: str = ""
    payload: Json = field(default_factory=dict)


def _graphql(read: ReadGraphQL, query: str, variables: Json, context: str) -> Json:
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


def _page_info(conn: object, context: str) -> tuple[list[Json], bool, str | None]:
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


def _paginate(
    page_fn: Callable[[str | None], object], context: str, initial: object = None
) -> list[Json]:
    nodes, seen, cursor, has_next = cast("list[Json]", []), set[str](), None, True
    if initial is not None:
        nodes, has_next, cursor = _page_info(initial, context)
    while has_next:
        if initial is not None or cursor is not None:
            if cursor in seen:
                _refuse(f"{context}: missing or repeated cursor")
            seen.add(cast("str", cursor))
        batch, has_next, cursor = _page_info(page_fn(cursor), context)
        nodes.extend(batch)
        initial = True
    return nodes


def _extract_fields(nodes: list[Json]) -> Json:
    out: Json = {}
    keys = ("text", "number", "date", "selected", "multi", "name")
    for entry in nodes:
        meta = entry.get("field")
        name = meta.get("name") if isinstance(meta, dict) else None
        val = next((entry[k] for k in keys if k in entry), None)
        if isinstance(name, str) and val is not None:
            out[name] = val
    return out


def _link_address(node: object) -> str | None:
    repo = node.get("repository") if isinstance(node, dict) else None
    name = repo.get("nameWithOwner") if isinstance(repo, dict) else None
    number = node.get("number") if isinstance(node, dict) else None
    if isinstance(name, str) and type(number) is int:
        return f"{name.casefold()}#{number}"
    return None


def _addresses(nodes: list[Json]) -> list[str]:
    return sorted(a for n in nodes if (a := _link_address(n)))


def _graph(node: Json, nested: dict[str, list[Json]]) -> Json:
    return {
        "parent": _link_address(node.get("parent")),
        "sub_issues": _addresses(nested["subIssues"]),
        "blocked_by": _addresses(nested["blockedBy"]),
        "blocking": _addresses(nested["blocking"]),
        "relates_to": _addresses(nested["relatesTo"]),
    }


def _issue_row(read: ReadGraphQL, repo: str, node: Json) -> Json:
    number, node_id = node.get("number"), node.get("id")
    if type(number) is not int or not isinstance(node_id, str):
        _refuse(f"repository {repo}: invalid issue node")
    addr = f"{repo}#{number}"
    nested: dict[str, list[Json]] = {}
    for fname, sel in _NESTED.items():
        ctx = f"{addr} nested page {fname}"
        options = _PR_OPTIONS if fname == "closedByPullRequestsReferences" else ""
        q = (
            f"query($id: ID!, $cursor: String) {{ node(id: $id) {{ ... on Issue {{ "
            f"{fname}(first: 100, after: $cursor{options}) {{ nodes {{ {sel} }} "
            "pageInfo { hasNextPage endCursor } } } } }"
        )

        def _fetch(
            c: str | None, q: str = q, fn: str = fname, ctx: str = ctx
        ) -> object:
            it = _graphql(read, q, {"id": node_id, "cursor": c}, ctx).get("node")
            return it.get(fn) if isinstance(it, dict) else None

        nested[fname] = _paginate(_fetch, ctx, initial=node.get(fname))
    lbls = nested["labels"]
    issue_type = node.get("issueType")
    type_name = issue_type.get("name") if isinstance(issue_type, dict) else None
    return {
        "address": addr,
        "repo": repo,
        "number": number,
        "node_id": node_id,
        "title": str(node.get("title", "")),
        "state": str(node.get("state", "")).lower(),
        "type": type_name if isinstance(type_name, str) else None,
        "body": str(node.get("body", "")),
        "fields": _extract_fields(nested["issueFieldValues"]),
        "labels": [r["name"] for r in lbls if isinstance(r.get("name"), str)],
        "comments": nested["comments"],
        "graph": _graph(node, nested),
        "pull_requests": _addresses(nested["closedByPullRequestsReferences"]),
        "updated_at": node.get("updatedAt"),
    }


def _work_item_row(node: Json, project: str) -> Json:
    item_id = node.get("id")
    if not isinstance(item_id, str):
        _refuse(f"Work project {project}: invalid item node")
    fnodes, has_next, _ = _page_info(node.get("fieldValues"), f"Work item {item_id}")
    if has_next:
        _refuse(f"Work item {item_id}: nested fieldValues unsupported")
    fields = _extract_fields(fnodes)
    status = fields.get("Status")
    return {
        "item_id": item_id,
        "issue_address": _link_address(node.get("content")),
        "status": status if isinstance(status, str) else None,
        "fields": fields,
        "updated_at": node.get("updatedAt"),
    }


class IssueSnapshotStore:
    """Credential- and access-set-scoped SQLite store for issue snapshots."""

    def __init__(self, db_path: Path | str, scope: SnapshotScope) -> None:
        self.db_path, self.scope = Path(db_path), scope
        self._capture_buffer: list[DeliveryEvent] | None = None
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.executescript(_SCHEMA)
            row = conn.execute(
                "SELECT scope_key FROM snapshot_meta WHERE id = 1"
            ).fetchone()
            if row is not None and row[0] != self.scope.key:
                _refuse("snapshot store scope mismatch")

    def _refuse_if_revoked(self) -> None:
        with closing(sqlite3.connect(self.db_path)) as conn:
            hit = conn.execute(
                "SELECT 1 FROM snapshot_revoked WHERE credential = ?",
                (self.scope.credential,),
            ).fetchone()
        if hit is not None:
            _refuse("credential revoked")

    def revoke_credential(self) -> None:
        """Drop this credential's cached data so later reads are refused."""
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT OR IGNORE INTO snapshot_revoked VALUES (?)",
                (self.scope.credential,),
            )
            conn.execute("DELETE FROM snapshot_meta")
            conn.execute("DELETE FROM snapshot_rows")
            conn.execute("DELETE FROM snapshot_pins")
            conn.execute("DELETE FROM snapshot_pin_rows")
            conn.execute("DELETE FROM snapshot_event_position")
            conn.execute("DELETE FROM snapshot_deliveries")

    def deliver(self, event: DeliveryEvent) -> None:
        """Buffer a delivery event while bootstrap capture is active."""
        if self._capture_buffer is None:
            _refuse("cannot buffer delivery outside bootstrap capture")
        self._capture_buffer.append(event)

    def _page_repo(self, read: ReadGraphQL, repo: str) -> tuple[Json, dict[str, Json]]:
        owner, name = repo.split("/", 1)
        repo_state: Json | None = None

        def page_fn(cursor: str | None) -> object:
            nonlocal repo_state
            v: Json = {"owner": owner, "name": name, "cursor": cursor}
            r = _graphql(read, _REPO_QUERY, v, repo).get("repository")
            if not isinstance(r, dict):
                _refuse(f"repository {repo}: restricted or unavailable")
            if repo_state is None:
                br = r.get("defaultBranchRef")
                repo_state = {
                    "repo": repo,
                    "visibility": r.get("visibility"),
                    "is_archived": r.get("isArchived") is True,
                    "default_branch": br.get("name") if isinstance(br, dict) else None,
                    "updated_at": r.get("updatedAt"),
                }
            return r.get("issues")

        rows = [_issue_row(read, repo, n) for n in _paginate(page_fn, repo)]
        return cast("Json", repo_state), {cast("str", r["address"]): r for r in rows}

    def _page_work_items(self, read: ReadGraphQL, work_project: str) -> dict[str, Json]:
        def page_fn(cursor: str | None) -> object:
            v: Json = {"project": work_project, "cursor": cursor}
            p = _graphql(read, _WORK_QUERY, v, work_project).get("node")
            if not isinstance(p, dict):
                _refuse(f"Work project {work_project}: restricted or unavailable")
            return p.get("items")

        rows = [
            _work_item_row(n, work_project) for n in _paginate(page_fn, work_project)
        ]
        return {cast("str", r["item_id"]): r for r in rows}

    def _read_rows(
        self, read: ReadGraphQL, work_project: str | None
    ) -> dict[str, dict[str, Json]]:
        repositories: dict[str, Json] = {}
        issues: dict[str, Json] = {}
        for repo in self.scope.access_set:
            repositories[repo], repo_issues = self._page_repo(read, repo)
            issues.update(repo_issues)
        work = self._page_work_items(read, work_project) if work_project else {}
        return {"repository": repositories, "issue": issues, "work_item": work}

    def _publish(
        self, conn: sqlite3.Connection, targets: dict[str, dict[str, Json]]
    ) -> None:
        s, now = self.scope, datetime.now(UTC).isoformat()
        meta = (s.key, s.credential, json.dumps(list(s.access_set)), now)
        rows = [
            (k, key, json.dumps(r, sort_keys=True))
            for k, rs in sorted(targets.items())
            for key, r in sorted(rs.items())
        ]
        conn.execute(
            "INSERT OR REPLACE INTO snapshot_meta VALUES (1, ?, ?, ?, ?)", meta
        )
        current = conn.execute("SELECT * FROM snapshot_rows ORDER BY kind, row_key")
        if rows != current.fetchall():
            conn.execute("DELETE FROM snapshot_rows")
            conn.executemany("INSERT INTO snapshot_rows VALUES (?, ?, ?)", rows)

    def bootstrap(self, api: Client, *, work_project: str | None = None) -> None:
        """Page repository states and Work items under capture, replay, and publish."""
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            self._refuse_if_revoked()
            self._capture_buffer = []
            try:
                rows = self._read_rows(api.graphql, work_project)
                for ev in self._capture_buffer:
                    bucket = rows[ev.kind]
                    if ev.action == "delete":
                        bucket.pop(ev.key, None)
                    else:
                        bucket[ev.key] = bucket.get(ev.key, {}) | ev.payload
            finally:
                self._capture_buffer = None
            conn.execute("UPDATE snapshot_event_position SET compared_on = ''")
            self._publish(conn, rows)

    def refresh_events(
        self,
        api: Client,
        page: Callable[[int], Json],
        *,
        work_project: str | None = None,
    ) -> None:
        """Reconcile gateway hints before allowing pickup from the snapshot."""
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            self._refuse_if_revoked()
            prior = conn.execute(
                "SELECT seq, compared_on, work_project FROM snapshot_event_position"
            ).fetchone()
            cursor, compared_on, project = prior or (0, "", None)
            today = datetime.now(UTC).date().isoformat()
            cursor, dirty = _catch_up(conn, page, cursor)
            if dirty or compared_on != today or project != work_project:
                rows = self._read_rows(_RefreshClient(api).graphql, work_project)
                self._publish(conn, rows)
            conn.execute(
                "INSERT OR REPLACE INTO snapshot_event_position VALUES (1, ?, ?, ?)",
                (cursor, today, work_project),
            )

    def list_rows(
        self, kind: Literal["repository", "issue", "work_item"]
    ) -> list[Json]:
        """Return published rows for the given snapshot kind."""
        self._refuse_if_revoked()
        with closing(sqlite3.connect(self.db_path)) as conn:
            rows = conn.execute(
                "SELECT row_json FROM snapshot_rows WHERE kind = ? ORDER BY row_key",
                (kind,),
            ).fetchall()
            return [cast("Json", json.loads(r[0])) for r in rows]

    def _pin(self, conn: sqlite3.Connection) -> str:
        meta = conn.execute("SELECT published_at FROM snapshot_meta").fetchone()
        if meta is None:
            _refuse("no snapshot published")
        sid = _digest(meta[0])
        conn.execute("INSERT OR IGNORE INTO snapshot_pins VALUES (?)", (sid,))
        conn.execute(
            "INSERT OR IGNORE INTO snapshot_pin_rows SELECT ?, kind, row_key, row_json "
            "FROM snapshot_rows",
            (sid,),
        )
        return sid

    def page(
        self,
        kind: Literal["repository", "issue", "work_item"],
        reader: str,
        *,
        limit: int,
        cursor: str | None = None,
    ) -> tuple[list[Json], str | None]:
        """Return one page of rows pinned to a snapshot and the next cursor.

        A cursor is a ``snap:`` token binding the snapshot, query, and reader.
        """
        self._refuse_if_revoked()
        if limit < 1:
            _refuse("page limit must be positive")
        who, query = _digest(reader), _digest(kind, limit)
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if cursor is None:
                sid, offset = self._pin(conn), 0
            else:
                tag, sid, c_query, c_who, c_offset = (cursor.split(":") + [""] * 5)[:5]
                if tag != _PREFIX or not c_offset.isdigit():
                    _refuse("invalid snapshot cursor")
                if c_who != who:
                    _refuse("snapshot cursor belongs to another reader")
                if c_query != query:
                    _refuse("snapshot cursor belongs to another query")
                offset = int(c_offset)
                known = conn.execute(
                    "SELECT 1 FROM snapshot_pins WHERE snapshot_id = ?", (sid,)
                ).fetchone()
                if known is None:
                    _refuse("unknown snapshot")
            rows = conn.execute(
                "SELECT row_json FROM snapshot_pin_rows WHERE snapshot_id = ? "
                "AND kind = ? ORDER BY row_key LIMIT ? OFFSET ?",
                (sid, kind, limit + 1, offset),
            ).fetchall()
        more = len(rows) > limit
        nxt = f"{_PREFIX}:{sid}:{query}:{who}:{offset + limit}" if more else None
        return [cast("Json", json.loads(r[0])) for r in rows[:limit]], nxt

    def run_snapshot(
        self,
        api: Client | None = None,
        *,
        offline: bool = False,
        work_project: str | None = None,
    ) -> SnapshotResult:
        """Return published rows and their age, refreshing first unless offline.

        Offline serves the last complete snapshot; fresh needs an authorized client.
        """
        if not offline:
            if api is None:
                _refuse("fresh snapshot requires an authorized client")
            self.bootstrap(api, work_project=work_project)
        self._refuse_if_revoked()
        with closing(sqlite3.connect(self.db_path)) as conn:
            meta = conn.execute("SELECT published_at FROM snapshot_meta").fetchone()
        if meta is None:
            _refuse("no snapshot published")
        age = (datetime.now(UTC) - datetime.fromisoformat(meta[0])).total_seconds()
        kinds = ("repository", "issue", "work_item")
        return SnapshotResult({k: self.list_rows(k) for k in kinds}, age)
