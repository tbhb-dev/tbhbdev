"""SQLite store for complete issue snapshots scoped to a credential and access set."""

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, Literal, NoReturn, cast

from tbhbdev.content.issue_client import SubprocessError
from tbhbdev.content_model import Refused

if TYPE_CHECKING:
    from collections.abc import Callable

    from tbhbdev.content.issue_client import Client
    from tbhbdev.content_model import Json

_FIELD_KEYS = ("text", "number", "date", "selected", "multi")
_FIELD_NAMES = " ".join(
    f"... on IssueField{k} {{ name }}"
    for k in ("Text", "Number", "Date", "SingleSelect", "MultiSelect")
)
_FIELD_VALUES = " ".join(
    f"... on IssueField{k}Value {{ {v} field {{ {_FIELD_NAMES} }} }}"
    for k, v in (
        ("Text", "text: value"),
        ("Number", "number: value"),
        ("Date", "date: value"),
        ("SingleSelect", "selected: name"),
        ("MultiSelect", "multi: value"),
    )
)
_NESTED_SELECTIONS = {
    "issueFieldValues": _FIELD_VALUES,
    "labels": "name",
    "comments": "id body updatedAt",
}
_WORK_FIELDS = (
    "... on ProjectV2ItemFieldSingleSelectValue "
    "{ name field { ... on ProjectV2SingleSelectField { name } } } "
    "... on ProjectV2ItemFieldTextValue "
    "{ text field { ... on ProjectV2Field { name } } } "
    "... on ProjectV2ItemFieldNumberValue "
    "{ number field { ... on ProjectV2Field { name } } } "
    "... on ProjectV2ItemFieldDateValue "
    "{ date field { ... on ProjectV2Field { name } } }"
)
_REPO_ISSUES_QUERY = (
    "query($owner: String!, $name: String!, $cursor: String) {"
    " repository(owner: $owner, name: $name) {"
    " nameWithOwner visibility isArchived defaultBranchRef { name } updatedAt"
    " issues(first: 100, after: $cursor, states: [OPEN, CLOSED]) {"
    " nodes { id number title body state updatedAt"
    f" issueFieldValues(first: 100) {{ nodes {{ {_FIELD_VALUES} }}"
    " pageInfo { hasNextPage endCursor } }"
    " labels(first: 100) { nodes { name } pageInfo { hasNextPage endCursor } }"
    " comments(first: 100) { nodes { id body updatedAt }"
    " pageInfo { hasNextPage endCursor } }"
    " } pageInfo { hasNextPage endCursor } } } }"
)
_WORK_ITEMS_QUERY = (
    "query($project: ID!, $cursor: String) {"
    " node(id: $project) { ... on ProjectV2 { id title"
    " items(first: 100, after: $cursor) { nodes { id updatedAt"
    " content { ... on Issue { number repository { nameWithOwner } } }"
    f" fieldValues(first: 100) {{ nodes {{ {_WORK_FIELDS} }}"
    " pageInfo { hasNextPage endCursor } }"
    " } pageInfo { hasNextPage endCursor } } } } }"
)
_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS snapshot_meta (id INTEGER PRIMARY KEY CHECK (id = 1), "
    "scope_key TEXT NOT NULL, credential TEXT NOT NULL, access_set_json TEXT NOT NULL, "
    "published_at TEXT NOT NULL);"
    "CREATE TABLE IF NOT EXISTS repository_states "
    "(repo TEXT PRIMARY KEY, row_json TEXT NOT NULL);"
    "CREATE TABLE IF NOT EXISTS issues "
    "(address TEXT PRIMARY KEY, repo TEXT NOT NULL, row_json TEXT NOT NULL);"
    "CREATE TABLE IF NOT EXISTS work_items "
    "(item_id TEXT PRIMARY KEY, row_json TEXT NOT NULL);"
)


def _refuse(message: str) -> NoReturn:
    raise Refused(message)


@dataclass(frozen=True)
class SnapshotScope:
    """Credential and normalized repository access set for a snapshot store."""

    credential: str
    access_set: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.credential.strip():
            _refuse("snapshot credential must not be blank")
        normalized = tuple(
            sorted({r.strip().casefold() for r in self.access_set if r.strip()})
        )
        for repo in normalized:
            if "/" not in repo:
                _refuse(f"invalid repository in access set: {repo!r}")
        object.__setattr__(self, "access_set", normalized)

    @property
    def key(self) -> str:
        raw = json.dumps(
            [self.credential, list(self.access_set)], separators=(",", ":")
        )
        return sha256(raw.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class DeliveryEvent:
    """Buffered change delivery captured during snapshot bootstrap."""

    kind: Literal["issue", "work_item", "repository"]
    action: Literal["upsert", "delete"] = "upsert"
    key: str = ""
    payload: Json = field(default_factory=dict)


def _graphql(api: Client, query: str, variables: Json, context: str) -> Json:
    try:
        response = api.graphql(query, variables)
    except (OSError, RuntimeError, ValueError, SubprocessError) as exc:
        _refuse(f"{context}: {exc}")
    if not isinstance(response, dict) or response.get("errors"):
        _refuse(f"{context}: GraphQL error")
    return response


def _page_info(connection: object, context: str) -> tuple[list[Json], bool, str | None]:
    if not isinstance(connection, dict):
        _refuse(f"{context}: missing connection")
    nodes, info = connection.get("nodes"), connection.get("pageInfo")
    if not isinstance(nodes, list) or not isinstance(info, dict):
        _refuse(f"{context}: invalid page")
    has_next, cursor = info.get("hasNextPage"), info.get("endCursor")
    if not isinstance(has_next, bool) or (has_next and not isinstance(cursor, str)):
        _refuse(f"{context}: invalid pageInfo")
    typed: list[Json] = [
        cast("Json", n) for n in cast("list[object]", nodes) if isinstance(n, dict)
    ]
    if len(typed) != len(nodes):
        _refuse(f"{context}: restricted node in page")
    return typed, has_next, cast("str | None", cursor)


def _paginate(
    api: Client,
    query: str,
    base_vars: Json,
    extract: Callable[[Json], object],
    context: str,
) -> list[Json]:
    nodes: list[Json] = []
    cursor: str | None = None
    seen: set[str] = set()
    while True:
        resp = _graphql(api, query, base_vars | {"cursor": cursor}, context)
        batch, has_next, next_cursor = _page_info(extract(resp), context)
        nodes.extend(batch)
        if not has_next:
            return nodes
        if next_cursor is None or next_cursor in seen:
            _refuse(f"{context}: missing or repeated cursor")
        seen.add(next_cursor)
        cursor = next_cursor


def _page_nested(
    api: Client, node_id: str, field_name: str, initial: object, context: str
) -> list[Json]:
    nodes, has_next, cursor = _page_info(initial, f"{context} {field_name}")
    seen: set[str] = set()
    query = (
        f"query($id: ID!, $cursor: String) {{ node(id: $id) {{ ... on Issue {{ "
        f"{field_name}(first: 100, after: $cursor) {{"
        f" nodes {{ {_NESTED_SELECTIONS[field_name]} }}"
        f" pageInfo {{ hasNextPage endCursor }} }} }} }} }}"
    )
    while has_next:
        if cursor is None or cursor in seen:
            _refuse(f"{context} nested page {field_name}: missing or repeated cursor")
        seen.add(cursor)
        ctx = f"{context} nested page {field_name}"
        resp = _graphql(api, query, {"id": node_id, "cursor": cursor}, ctx)
        data = resp.get("data")
        node = data.get("node") if isinstance(data, dict) else None
        conn = node.get(field_name) if isinstance(node, dict) else None
        batch, has_next, cursor = _page_info(conn, ctx)
        nodes.extend(batch)
    return nodes


def _extract_fields(nodes: list[Json], keys: tuple[str, ...]) -> Json:
    fields: Json = {}
    for entry in nodes:
        meta = entry.get("field")
        name = meta.get("name") if isinstance(meta, dict) else None
        value = next((entry[k] for k in keys if k in entry), None)
        if isinstance(name, str) and value is not None:
            fields[name] = value
    return fields


def _issue_row(api: Client, repo: str, node: Json) -> Json:
    number, node_id = node.get("number"), node.get("id")
    if type(number) is not int or not isinstance(node_id, str):
        _refuse(f"repository {repo}: invalid issue node")
    addr = f"{repo}#{number}"
    raw_fields = _page_nested(
        api, node_id, "issueFieldValues", node.get("issueFieldValues"), addr
    )
    raw_labels = _page_nested(api, node_id, "labels", node.get("labels"), addr)
    comments = _page_nested(api, node_id, "comments", node.get("comments"), addr)
    labels = [lbl for r in raw_labels if isinstance(lbl := r.get("name"), str)]
    return {
        "address": addr,
        "repo": repo,
        "number": number,
        "node_id": node_id,
        "title": str(node.get("title", "")),
        "state": str(node.get("state", "")).lower(),
        "body": str(node.get("body", "")),
        "fields": _extract_fields(raw_fields, _FIELD_KEYS),
        "labels": labels,
        "comments": comments,
        "updated_at": node.get("updatedAt"),
    }


def _work_item_row(node: Json, project: str) -> Json:
    item_id = node.get("id")
    if not isinstance(item_id, str):
        _refuse(f"Work project {project}: invalid item node")
    field_nodes, has_next, _ = _page_info(
        node.get("fieldValues"), f"Work item {item_id} fieldValues"
    )
    if has_next:
        _refuse(f"Work item {item_id}: nested fieldValues unsupported")
    content = node.get("content")
    issue_addr: str | None = None
    if isinstance(content, dict):
        repo_meta = content.get("repository")
        repo_name = (
            repo_meta.get("nameWithOwner") if isinstance(repo_meta, dict) else None
        )
        number = content.get("number")
        if isinstance(repo_name, str) and type(number) is int:
            issue_addr = f"{repo_name.casefold()}#{number}"
    fields = _extract_fields(field_nodes, ("name", "text", "number", "date"))
    status = fields.get("Status")
    return {
        "item_id": item_id,
        "issue_address": issue_addr,
        "status": status if isinstance(status, str) else None,
        "fields": fields,
        "updated_at": node.get("updatedAt"),
    }


class IssueSnapshotStore:
    """Credential- and access-set-scoped SQLite store for issue snapshots."""

    def __init__(self, db_path: Path | str, scope: SnapshotScope) -> None:
        self.db_path = Path(db_path)
        self.scope = scope
        self._capture_buffer: list[DeliveryEvent] | None = None
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)
            row = conn.execute(
                "SELECT scope_key FROM snapshot_meta WHERE id = 1"
            ).fetchone()
            if row is not None and row[0] != self.scope.key:
                _refuse("snapshot store scope mismatch")

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path)

    def deliver(self, event: DeliveryEvent) -> None:
        """Buffer a delivery event while bootstrap capture is active."""
        if self._capture_buffer is None:
            _refuse("cannot buffer delivery outside bootstrap capture")
        self._capture_buffer.append(event)

    def _page_repo(self, api: Client, repo: str) -> tuple[Json, dict[str, Json]]:
        owner, name = repo.split("/", 1)
        repo_state: Json | None = None

        def extract(resp: Json) -> object:
            nonlocal repo_state
            data = resp.get("data")
            repository = data.get("repository") if isinstance(data, dict) else None
            if not isinstance(repository, dict):
                _refuse(f"repository {repo}: restricted or unavailable")
            if repo_state is None:
                branch = repository.get("defaultBranchRef")
                bname = branch.get("name") if isinstance(branch, dict) else None
                repo_state = {
                    "repo": repo,
                    "visibility": repository.get("visibility"),
                    "is_archived": repository.get("isArchived") is True,
                    "default_branch": bname,
                    "updated_at": repository.get("updatedAt"),
                }
            return repository.get("issues")

        nodes = _paginate(
            api, _REPO_ISSUES_QUERY, {"owner": owner, "name": name}, extract, repo
        )
        issues = {
            row["address"]: row for n in nodes if (row := _issue_row(api, repo, n))
        }
        return cast("Json", repo_state), cast("dict[str, Json]", issues)

    def _page_work_items(self, api: Client, work_project: str) -> dict[str, Json]:
        def extract(resp: Json) -> object:
            data = resp.get("data")
            project = data.get("node") if isinstance(data, dict) else None
            if not isinstance(project, dict):
                _refuse(f"Work project {work_project}: restricted or unavailable")
            return project.get("items")

        nodes = _paginate(
            api, _WORK_ITEMS_QUERY, {"project": work_project}, extract, work_project
        )
        return {
            cast("str", row["item_id"]): row
            for n in nodes
            if (row := _work_item_row(n, work_project))
        }

    def _publish(
        self,
        repo_states: dict[str, Json],
        issues: dict[str, Json],
        work_items: dict[str, Json],
    ) -> None:
        published_at = datetime.now(UTC).isoformat()
        conn = self._connect()
        try:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                existing = conn.execute(
                    "SELECT scope_key FROM snapshot_meta WHERE id = 1"
                ).fetchone()
                if existing is not None and existing[0] != self.scope.key:
                    _refuse("snapshot store scope mismatch")
                conn.execute(
                    "INSERT OR REPLACE INTO snapshot_meta VALUES (1, ?, ?, ?, ?)",
                    (
                        self.scope.key,
                        self.scope.credential,
                        json.dumps(list(self.scope.access_set)),
                        published_at,
                    ),
                )
                conn.execute("DELETE FROM repository_states")
                conn.execute("DELETE FROM issues")
                conn.execute("DELETE FROM work_items")
                conn.executemany(
                    "INSERT INTO repository_states VALUES (?, ?)",
                    [(k, json.dumps(v)) for k, v in sorted(repo_states.items())],
                )
                conn.executemany(
                    "INSERT INTO issues VALUES (?, ?, ?)",
                    [(k, v["repo"], json.dumps(v)) for k, v in sorted(issues.items())],
                )
                conn.executemany(
                    "INSERT INTO work_items VALUES (?, ?)",
                    [(k, json.dumps(v)) for k, v in sorted(work_items.items())],
                )
        finally:
            conn.close()

    def bootstrap(self, api: Client, *, work_project: str | None = None) -> None:
        """Page repository states and Work items under capture, replay, and publish."""
        self._capture_buffer = []
        try:
            repo_states: dict[str, Json] = {}
            issues: dict[str, Json] = {}
            for repo in self.scope.access_set:
                state, repo_issues = self._page_repo(api, repo)
                repo_states[repo] = state
                issues.update(repo_issues)
            work_items = (
                self._page_work_items(api, work_project) if work_project else {}
            )
            buffered = list(self._capture_buffer)
        finally:
            self._capture_buffer = None

        targets = {"repository": repo_states, "issue": issues, "work_item": work_items}
        for event in buffered:
            target = targets[event.kind]
            if event.action == "delete":
                target.pop(event.key, None)
            else:
                target[event.key] = target.get(event.key, {}) | event.payload

        self._publish(repo_states, issues, work_items)

    def metadata(self) -> Json | None:
        """Return published snapshot scope metadata, or None if unpublished."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT scope_key, credential, access_set_json, published_at "
                "FROM snapshot_meta WHERE id = 1"
            ).fetchone()
            if row is None:
                return None
            return {
                "scope_key": row[0],
                "credential": row[1],
                "access_set": json.loads(row[2]),
                "published_at": row[3],
            }

    def _list_rows(self, table: str) -> list[Json]:
        queries = {
            "repository_states": "SELECT row_json FROM repository_states ORDER BY repo",
            "issues": "SELECT row_json FROM issues ORDER BY address",
            "work_items": "SELECT row_json FROM work_items ORDER BY item_id",
        }
        with self._connect() as conn:
            rows = conn.execute(queries[table]).fetchall()
            return [cast("Json", json.loads(row[0])) for row in rows]

    def list_repository_states(self) -> list[Json]:
        """Return published repository state rows."""
        return self._list_rows("repository_states")

    def list_issues(self) -> list[Json]:
        """Return published issue rows."""
        return self._list_rows("issues")

    def get_issue(self, address: str) -> Json | None:
        """Return a single published issue row by address, or None."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT row_json FROM issues WHERE address = ?", (address.casefold(),)
            ).fetchone()
            return cast("Json", json.loads(row[0])) if row else None

    def list_work_items(self) -> list[Json]:
        """Return published Work project item rows."""
        return self._list_rows("work_items")
