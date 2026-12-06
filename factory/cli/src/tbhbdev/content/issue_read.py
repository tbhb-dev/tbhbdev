"""Read and filter live GitHub issues."""

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, cast
from uuid import UUID, uuid4

from tbhbdev.content.issue_client import GhClient, IssueRef, SubprocessError
from tbhbdev.content_model import Refused, split_issue_record
lazy from tbhbdev.pull_request import close

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from tbhbdev.content_model import Json


_REFERENCE = re.compile(r"(?P<owner>[\w.-]+)/(?P<repo>[\w.-]+)#(?P<number>[1-9][0-9]*)")
_FILTERS = ("state", "type", "status", "priority", "label", "run", "pr", "query")
SECTIONS = ("body", "fields", "relations", "notes", "runs")
_REPOSITORY = """query($owner: String!, $name: String!, %s) {
  repository(owner: $owner, name: $name) { %s }
}"""
_ISSUE_FIELDS = "id number title body state issueType { name } updatedAt lastEditedAt"
_CONNECTION = (
    "page: %s(first: 100, after: $cursor%s) {"
    " nodes { %s } totalCount pageInfo { hasNextPage endCursor } }"
)
_REPOSITORY_PAGE = _REPOSITORY % (
    "$cursor: String",
    _CONNECTION % ("issues", ", states: [OPEN, CLOSED]", _ISSUE_FIELDS),
)
_QUALIFIED_ISSUE = _REPOSITORY % (
    "$number: Int!",
    f"issue(number: $number) {{ {_ISSUE_FIELDS} }}",
)
_NODE = "query($id: ID!%s) { node(id: $id) { ... on Issue { %s } } }"
_FIELD_TYPES = {
    "Text": "text: value",
    "Number": "number: value",
    "Date": "date: value",
    "SingleSelect": "selected: name",
    "MultiSelect": "multi: value",
}
_FIELD_NAMES = " ".join(f"... on IssueField{kind} {{ name }}" for kind in _FIELD_TYPES)
_FIELD_VALUES = " ".join(
    f"... on IssueField{kind}Value {{ {value} field {{ {_FIELD_NAMES} }} }}"
    for kind, value in _FIELD_TYPES.items()
)
_FIELD_KEYS = ("text", "number", "date", "selected", "multi")
_ENDPOINT = "number repository { nameWithOwner }"
_RELATIONS = ("subIssues", "blockedBy", "blocking", "relatesTo")
_REPO = r"[a-z0-9-]+/[a-z0-9_.-]+"
_RUN_REF = re.compile(
    rf"(?:https://github\.com/{_REPO}/actions/runs/|\brun +)([0-9]+)\b", re.IGNORECASE
)
_PR_REF = re.compile(
    rf"(?:https://github\.com/({_REPO})/pull/|\bPR +#)([0-9]+)\b", re.IGNORECASE
)


def add_freshness_flags(parser: argparse.ArgumentParser) -> None:
    freshness = parser.add_mutually_exclusive_group()
    freshness.add_argument("--offline", action="store_true")
    freshness.add_argument("--snapshot", action="store_true")
    freshness.add_argument("--fresh", action="store_true")


def _add_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--repo", action="append", metavar="OWNER/REPO")
    parser.add_argument("--include", action="append", choices=SECTIONS)


def add_list_flags(
    parser: argparse.ArgumentParser, non_blank: Callable[[str], str]
) -> None:
    _add_flags(parser)
    for name in _FILTERS:
        parser.add_argument(f"--{name}", type=non_blank)


def add_view_flags(
    parser: argparse.ArgumentParser, non_blank: Callable[[str], str]
) -> None:
    parser.add_argument("ref", type=non_blank)
    parser.add_argument("--json", action="store_true")
    add_freshness_flags(parser)
    _add_flags(parser)


def qualified_ref(source: str) -> IssueRef | None:
    if match := _REFERENCE.fullmatch(source):
        return IssueRef(match["owner"], match["repo"], int(match["number"]))
    return None


def _at(value: object, *path: str) -> object:
    for key in path:
        value = value.get(key) if isinstance(value, dict) else None
    return value


def _uuid(value: object) -> str | None:
    if isinstance(value, str):
        with suppress(ValueError):
            return str(UUID(value.strip()))
    return None


def _endpoint(value: Json) -> str:
    repo = _at(value, "repository", "nameWithOwner")
    number = value.get("number")
    return f"{repo}#{number}" if repo and type(number) is int else "restricted"


class _GitHubReader:
    def __init__(self) -> None:
        self.api = GhClient()
        self.problems: list[str] = []

    def fetch(self, query: str, variables: Json) -> Json:
        try:
            return self.api.graphql(query, variables)
        except OSError, RuntimeError, ValueError, SubprocessError:
            return {}

    def pages(self, query: str, variables: Json, root: str, context: str) -> list[Json]:
        nodes: list[Json] = []
        cursor: str | None = None
        seen = {""}
        while True:
            response = self.fetch(query, variables | {"cursor": cursor})
            page = _at(response, "data", root, "page")
            batch, info = _at(page, "nodes"), _at(page, "pageInfo")
            if not isinstance(batch, list) or not isinstance(info, dict):
                reason = "missing page" if cursor else "restricted or unavailable"
                self.problems.append(f"{context}: {reason}")
                return nodes
            visible = [
                node for node in cast("list[object]", batch) if isinstance(node, dict)
            ]
            nodes.extend(visible)
            if len(batch) != len(visible):
                self.problems.append(f"{context}: restricted endpoint")
            match info:
                case {"hasNextPage": False}:
                    break
                case {"hasNextPage": True, "endCursor": str(end)} if end not in seen:
                    seen.add(end)
                    cursor = end
                case _:
                    self.problems.append(f"{context}: missing page cursor")
                    return nodes
        count = _at(page, "totalCount")
        if not isinstance(count, int) or count != len(nodes):
            self.problems.append(f"{context}: restricted endpoints or missing results")
        return nodes

    def related(
        self, issue: Json, field: str, shape: str, *, options: str = ""
    ) -> list[Json]:
        connection = _CONNECTION % (field, options, shape)
        return self.pages(
            _NODE % (", $cursor: String", connection),
            {"id": issue["node_id"]},
            "node",
            f"{issue['address']} {field}",
        )

    def summary(self, node: Json, repo: str) -> Json:
        address = f"{repo}#{node['number']}"
        body = cast("str", node["body"])
        try:
            body, record = split_issue_record(body)
        except TypeError, ValueError:
            self.problems.append(f"{address}: invalid issue record")
            record = None
        row: Json = {"address": address, "node_id": node["id"]}
        fields = dict(record or {})
        for field in self.related(row, "issueFieldValues", _FIELD_VALUES):
            name = _at(field, "field", "name")
            value = next((field[key] for key in _FIELD_KEYS if key in field), None)
            if isinstance(name, str) and value is not None:
                fields[name] = value
            else:
                self.problems.append(f"{address}: restricted issue field")
        identifier = _uuid(fields.get("ID"))
        if identifier is None:
            self.problems.append(f"{address}: missing or restricted issue UUID")
        return row | {
            "id": identifier,
            "repo": repo,
            "title": node["title"],
            "state": str(node["state"]).lower(),
            "type": _at(node, "issueType", "name"),
            "revisions": {
                "updated_at": node["updatedAt"],
                "body_edited_at": node.get("lastEditedAt"),
            },
            "body": body,
            "fields": fields,
        }

    def details(
        self, row: Json, sections: Sequence[str], filters: Mapping[str, str]
    ) -> Json:
        row["labels"] = [label["name"] for label in self.related(row, "labels", "name")]
        if {"notes", "runs"}.intersection(sections) or {"run", "pr"}.intersection(
            filters
        ):
            row["notes"] = self.related(row, "comments", "id body updatedAt")
        if "relations" in sections:
            row["relations"] = self.relations(row)
        notes = cast("list[Json]", row.get("notes", []))
        text = "\n".join([str(row["body"]), *(str(note["body"]) for note in notes)])
        if "runs" in sections or "run" in filters:
            row["runs"] = sorted(set(_RUN_REF.findall(text)))
        if "pr" in filters:
            linked = self.related(
                row,
                "closedByPullRequestsReferences",
                _ENDPOINT,
                options=", includeClosedPrs: true",
            )
            row["pull_requests"] = [_endpoint(pr) for pr in linked] + [
                f"{repo or row['repo']}#{number}"
                for repo, number in _PR_REF.findall(text)
            ]
        return row

    def relations(self, row: Json) -> Json:
        query = _NODE % ("", f"parent {{ {_ENDPOINT} }}")
        node = _at(self.fetch(query, {"id": row["node_id"]}), "data", "node")
        parent = _at(node, "parent")
        parent_address = _endpoint(parent) if isinstance(parent, dict) else None
        relations = {
            field: [_endpoint(node) for node in self.related(row, field, _ENDPOINT)]
            for field in _RELATIONS
        }
        if (
            not isinstance(node, dict)
            or parent_address == "restricted"
            or any("restricted" in endpoints for endpoints in relations.values())
        ):
            self.problems.append(f"{row['address']}: restricted relation endpoint")
        return {**relations, "parent": parent_address}

    def summaries(
        self, repos: Sequence[str], reference: IssueRef | str | None
    ) -> list[Json]:
        if isinstance(reference, IssueRef):
            owner, name = reference.owner, reference.repo
            variables: Json = {"owner": owner, "name": name, "number": reference.number}
            response = self.fetch(_QUALIFIED_ISSUE, variables)
            node = _at(response, "data", "repository", "issue")
            if isinstance(node, dict):
                return [self.summary(node, f"{owner}/{name}".casefold())]
            self.problems.append(f"{reference.issue_id}: restricted or unavailable")
            return []
        rows = []
        for repo in dict.fromkeys(repo.casefold() for repo in repos):
            owner, name = repo.split("/", 1)
            nodes = self.pages(
                _REPOSITORY_PAGE, {"owner": owner, "name": name}, "repository", repo
            )
            rows.extend(self.summary(node, repo) for node in nodes)
        return rows


def _matches(row: Json, filters: Mapping[str, str]) -> bool:
    query = f"{row['title']}\n{row['body']}\n{_at(row, 'fields', 'Name') or ''}"
    prs = cast("list[str]", row.get("pull_requests", []))
    values = {
        "state": [row["state"]],
        "type": [row["type"]],
        "status": [_at(row, "fields", "Work status")],
        "priority": [_at(row, "fields", "Priority")],
        "label": cast("list[str]", row["labels"]),
        "run": cast("list[str]", row.get("runs", [])),
        "pr": prs + [pr.rpartition("#")[2] for pr in prs],
    }
    return all(
        value.casefold() in query.casefold()
        if key == "query"
        else any(
            value.casefold() == str(candidate).casefold()
            for candidate in values[key]
            if candidate is not None
        )
        for key, value in filters.items()
    )


def _read_github_issues(
    repos: Sequence[str],
    reference: IssueRef | str | None,
    sections: Sequence[str],
    filters: Mapping[str, str],
) -> tuple[list[Json], list[str]]:
    """Read visible GitHub issues and report any gaps in the result."""
    reader = _GitHubReader()
    rows = reader.summaries(repos, reference)
    if isinstance(reference, str):
        rows = _matching_reference(rows, reference)
        if len(rows) <= 1 and reader.problems:
            return [], reader.problems
    if reference is None or len(rows) == 1:
        detailed = (reader.details(row, sections, filters) for row in rows)
        rows = [row for row in detailed if _matches(row, filters)]
    keep = {"id", "address", "repo", "title", "state", "type", "revisions", "labels"}
    keep.update(sections)
    rows.sort(key=lambda row: (row["id"] is None, str(row["id"]), str(row["address"])))
    return [
        {key: value for key, value in row.items() if key in keep} for row in rows
    ], reader.problems


def _matching_reference(rows: list[Json], reference: str) -> list[Json]:
    if identifier := _uuid(reference):
        return [row for row in rows if row["id"] == identifier]
    matches = []
    for row in rows:
        aliases = cast("list[str]", _at(row, "fields", "aliases") or [])
        if reference in (_at(row, "fields", "Name"), *aliases):
            matches.append(row)
    return matches


_SCHEMA = """
CREATE TABLE IF NOT EXISTS credentials (
    principal TEXT PRIMARY KEY,
    access_set TEXT NOT NULL,
    revoked INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS snapshots (
    snapshot_id TEXT PRIMARY KEY,
    principal TEXT NOT NULL,
    access_set TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at REAL NOT NULL,
    published_at REAL
);
CREATE TABLE IF NOT EXISTS snapshot_issues (
    snapshot_id TEXT NOT NULL,
    sort_key TEXT NOT NULL,
    address TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, address)
);
CREATE TABLE IF NOT EXISTS buffered_changes (
    change_id INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_id TEXT NOT NULL,
    address TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cursors (
    token TEXT PRIMARY KEY,
    snapshot_id TEXT NOT NULL,
    principal TEXT NOT NULL,
    query_hash TEXT NOT NULL,
    offset INTEGER NOT NULL,
    created_at REAL NOT NULL
);
"""


def _snapshot_db_path() -> Path:
    return Path(
        os.environ.get(
            "TBHBDEV_ISSUE_SNAPSHOT_DB",
            str(Path.home() / ".local/state/tbhb/issue-snapshots.db"),
        )
    )


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.executescript(_SCHEMA)
    return conn


def _current_principal() -> str:
    if explicit := os.environ.get("TBHBDEV_ISSUE_PRINCIPAL"):
        return explicit
    if token := (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")):
        return f"token:{hashlib.sha256(token.encode('utf-8')).hexdigest()[:16]}"
    return "default"


def _invalidate_principal(conn: sqlite3.Connection, principal: str) -> None:
    conn.execute(
        "DELETE FROM snapshot_issues WHERE snapshot_id IN "
        "(SELECT snapshot_id FROM snapshots WHERE principal = ?)",
        (principal,),
    )
    conn.execute(
        "DELETE FROM buffered_changes WHERE snapshot_id IN "
        "(SELECT snapshot_id FROM snapshots WHERE principal = ?)",
        (principal,),
    )
    conn.execute("DELETE FROM cursors WHERE principal = ?", (principal,))
    conn.execute("DELETE FROM snapshots WHERE principal = ?", (principal,))


def revoke_credential(db_path: Path, principal: str) -> None:
    """Revoke a principal's credential and invalidate its cached snapshot data."""
    with _connect(db_path) as conn:
        _invalidate_principal(conn, principal)
        conn.execute(
            "INSERT INTO credentials(principal, access_set, revoked, updated_at) "
            "VALUES(?, '[]', 1, ?) ON CONFLICT(principal) DO UPDATE SET "
            "revoked = 1, updated_at = excluded.updated_at",
            (principal, time.time()),
        )


def record_buffered_change(
    db_path: Path, address: str, event_type: str, payload: Mapping[str, object]
) -> None:
    """Record a delivery change for any active staging snapshot."""
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT snapshot_id FROM snapshots WHERE status = 'staging'"
        ).fetchall()
        encoded = json.dumps(dict(payload))
        for (snapshot_id,) in rows:
            conn.execute(
                "INSERT INTO buffered_changes("
                "snapshot_id, address, event_type, payload) VALUES(?, ?, ?, ?)",
                (snapshot_id, address, event_type, encoded),
            )


def _is_revoked(conn: sqlite3.Connection, principal: str) -> bool:
    if os.environ.get("TBHBDEV_ISSUE_CREDENTIAL_REVOKED") == "1":
        return True
    row = conn.execute(
        "SELECT revoked FROM credentials WHERE principal = ?", (principal,)
    ).fetchone()
    return bool(row and row[0])


def _require_active_credential(conn: sqlite3.Connection, principal: str) -> None:
    if _is_revoked(conn, principal):
        _invalidate_principal(conn, principal)
        conn.commit()
        msg = f"credential for {principal} is revoked"
        raise Refused(msg)


def _replay_buffered_changes(conn: sqlite3.Connection, snapshot_id: str) -> None:
    changes = conn.execute(
        "SELECT address, event_type, payload FROM buffered_changes "
        "WHERE snapshot_id = ? ORDER BY change_id ASC",
        (snapshot_id,),
    ).fetchall()
    for address, event_type, raw_payload in changes:
        patch = cast("Json", json.loads(raw_payload))
        existing = conn.execute(
            "SELECT payload FROM snapshot_issues WHERE snapshot_id = ? AND address = ?",
            (snapshot_id, address),
        ).fetchone()
        if existing is None:
            continue
        row = cast("Json", json.loads(existing[0]))
        if event_type == "delete":
            conn.execute(
                "DELETE FROM snapshot_issues WHERE snapshot_id = ? AND address = ?",
                (snapshot_id, address),
            )
            continue
        if event_type == "fields" and isinstance(patch, dict):
            fields = cast("Json", row.get("fields", {}))
            fields.update(patch)
            row["fields"] = fields
        else:
            row.update(patch)
        conn.execute(
            "UPDATE snapshot_issues SET payload = ? "
            "WHERE snapshot_id = ? AND address = ?",
            (json.dumps(row), snapshot_id, address),
        )


def _bootstrap_snapshot(
    conn: sqlite3.Connection, principal: str, repos: Sequence[str]
) -> tuple[str | None, list[str]]:
    snapshot_id = uuid4().hex
    now = time.time()
    access_set = json.dumps(sorted({r.casefold() for r in repos}))
    conn.execute(
        "INSERT INTO snapshots(snapshot_id, principal, access_set, status, created_at) "
        "VALUES(?, ?, ?, 'staging', ?)",
        (snapshot_id, principal, access_set, now),
    )
    conn.commit()
    reader = _GitHubReader()
    rows = reader.summaries(repos, None)
    detailed = [reader.details(row, SECTIONS, {"pr": "*"}) for row in rows]
    if reader.problems:
        conn.execute(
            "DELETE FROM buffered_changes WHERE snapshot_id = ?", (snapshot_id,)
        )
        conn.execute("DELETE FROM snapshots WHERE snapshot_id = ?", (snapshot_id,))
        conn.commit()
        return None, reader.problems
    detailed.sort(
        key=lambda row: (row["id"] is None, str(row["id"]), str(row["address"]))
    )
    for idx, row in enumerate(detailed):
        conn.execute(
            "INSERT INTO snapshot_issues(snapshot_id, sort_key, address, payload) "
            "VALUES(?, ?, ?, ?)",
            (
                snapshot_id,
                f"{idx:08d}:{row['address']}",
                row["address"],
                json.dumps(row),
            ),
        )
    _replay_buffered_changes(conn, snapshot_id)
    published_at = time.time()
    conn.execute(
        "UPDATE snapshots SET status = 'published', published_at = ? "
        "WHERE snapshot_id = ?",
        (published_at, snapshot_id),
    )
    conn.execute(
        "INSERT INTO credentials(principal, access_set, revoked, updated_at) "
        "VALUES(?, ?, 0, ?) ON CONFLICT(principal) DO UPDATE SET "
        "access_set = excluded.access_set, revoked = 0, "
        "updated_at = excluded.updated_at",
        (principal, access_set, published_at),
    )
    conn.commit()
    return snapshot_id, []


def _query_hash(
    verb: str,
    repos: Sequence[str],
    ref: IssueRef | str | None,
    sections: Sequence[str],
    filters: Mapping[str, str],
) -> str:
    canonical = {
        "verb": verb,
        "repos": sorted(r.casefold() for r in repos),
        "ref": ref.issue_id if isinstance(ref, IssueRef) else ref,
        "sections": list(sections),
        "filters": sorted(filters.items()),
    }
    return hashlib.sha256(json.dumps(canonical, sort_keys=True).encode()).hexdigest()


def _project_snapshot_rows(
    conn: sqlite3.Connection,
    snapshot_id: str,
    ref: IssueRef | str | None,
    sections: Sequence[str],
    filters: Mapping[str, str],
) -> list[Json]:
    stored = conn.execute(
        "SELECT payload FROM snapshot_issues "
        "WHERE snapshot_id = ? ORDER BY sort_key ASC",
        (snapshot_id,),
    ).fetchall()
    rows = [cast("Json", json.loads(raw)) for (raw,) in stored]
    if isinstance(ref, IssueRef):
        rows = [row for row in rows if row.get("address") == ref.issue_id]
    elif isinstance(ref, str):
        rows = _matching_reference(rows, ref)
    if ref is None or len(rows) == 1:
        rows = [row for row in rows if _matches(row, filters)]
    keep = {"id", "address", "repo", "title", "state", "type", "revisions", "labels"}
    keep.update(sections)
    return [{k: v for k, v in row.items() if k in keep} for row in rows]


def run_if_requested(args: argparse.Namespace) -> int | None:
    if args.verb == "view":
        ref = qualified_ref(args.ref) if "#" in args.ref else args.ref
        if ref is None:
            msg = "expected a qualified address of the form owner/repo#N"
            raise argparse.ArgumentTypeError(msg)
        return _run(args, {}, ref)
    if args.verb == "list":
        flags = vars(args)
        filters = {name: flags[name] for name in _FILTERS if flags[name] is not None}
        cursor = str(getattr(args, "cursor", "0"))
        if (
            args.repo
            or args.fresh
            or args.include
            or filters
            or cursor.startswith("snap:")
        ):
            return _run(args, filters)
    return None


def _repositories(repos: list[str], ref: IssueRef | str | None) -> list[str]:
    if not repos and not isinstance(ref, IssueRef):
        done = close.gh(
            ["repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"]
        )
        if done.returncode or not done.stdout.strip():
            msg = "cannot resolve the current GitHub repository; supply --repo"
            raise RuntimeError(msg)
        repos = [done.stdout.strip()]
    return [close.issue_repository(repo) for repo in repos]


def _view_result(
    rows: list[Json], ref: IssueRef | str, problems: list[str]
) -> Json | None:
    if len(rows) == 1 or (not rows and problems):
        return next(iter(rows), None)
    addresses = ", ".join(str(row["address"]) for row in rows)
    msg = f"ambiguous alias {ref}: {addresses}" if rows else f"issue {ref} not found"
    raise Refused(msg)


def _print_rows(rows: list[Json], sections: Sequence[str], problems: list[str]) -> None:
    for row in rows:
        print(f"{row['id'] or '-'}\t{row['address']}\t{row['state']}\t{row['title']}")
        for section in sections:
            print(f"{section}: {json.dumps(row[section], ensure_ascii=False)}")
    if not rows and not problems:
        print("(no issues)")
    sys.stderr.writelines(f"{problem}\n" for problem in problems)


def _latest_snapshot(
    conn: sqlite3.Connection, principal: str, repos: Sequence[str]
) -> tuple[str, float] | None:
    access_set = json.dumps(sorted({r.casefold() for r in repos}))
    row = conn.execute(
        "SELECT snapshot_id, published_at FROM snapshots "
        "WHERE principal = ? AND status = 'published' AND access_set = ? "
        "ORDER BY published_at DESC LIMIT 1",
        (principal, access_set),
    ).fetchone()
    if row is not None:
        return str(row[0]), float(row[1])
    target = {r.casefold() for r in repos}
    candidates = conn.execute(
        "SELECT snapshot_id, access_set, published_at FROM snapshots "
        "WHERE principal = ? AND status = 'published' ORDER BY published_at DESC",
        (principal,),
    ).fetchall()
    for snap_id, raw_set, pub_at in candidates:
        if target.issubset(set(json.loads(raw_set))):
            return str(snap_id), float(pub_at)
    return None


def _resolve_cursor(
    conn: sqlite3.Connection, token: str, principal: str, qhash: str
) -> tuple[str, int, float]:
    c_row = conn.execute(
        "SELECT c.snapshot_id, c.principal, c.query_hash, "
        "c.offset, s.status, s.published_at "
        "FROM cursors c JOIN snapshots s ON c.snapshot_id = s.snapshot_id "
        "WHERE c.token = ?",
        (token,),
    ).fetchone()
    if c_row is None or c_row[4] != "published":
        msg = "snapshot cursor is invalid or invalidated"
        raise Refused(msg)
    if c_row[1] != principal:
        msg = "cursor belongs to another principal"
        raise Refused(msg)
    if c_row[2] != qhash:
        msg = "cursor does not match query"
        raise Refused(msg)
    return str(c_row[0]), int(c_row[3]), float(c_row[5])


def _acquire_snapshot(
    conn: sqlite3.Connection,
    args: argparse.Namespace,
    principal: str,
    repos: Sequence[str],
    qhash: str,
) -> tuple[str | None, int, float | None, list[str]]:
    raw_cursor = str(getattr(args, "cursor", "0"))
    if raw_cursor.startswith("snap:"):
        snapshot_id, offset, published_at = _resolve_cursor(
            conn, raw_cursor, principal, qhash
        )
        return snapshot_id, offset, published_at, []
    offset = int(raw_cursor) if raw_cursor.isdigit() else 0
    if args.fresh:
        try:
            snapshot_id, problems = _bootstrap_snapshot(conn, principal, repos)
        except Refused:
            _invalidate_principal(conn, principal)
            conn.commit()
            raise
        return snapshot_id, offset, (time.time() if snapshot_id else None), problems
    found = _latest_snapshot(conn, principal, repos)
    if found is not None:
        return found[0], offset, found[1], []
    if args.offline:
        msg = "no complete offline snapshot available"
        raise RuntimeError(msg)
    snapshot_id, problems = _bootstrap_snapshot(conn, principal, repos)
    return snapshot_id, offset, (time.time() if snapshot_id else None), problems


def _run_snapshot(
    args: argparse.Namespace,
    filters: dict[str, str],
    ref: IssueRef | str | None,
) -> int:
    sections = args.include or []
    repos = (
        [f"{ref.owner}/{ref.repo}".casefold()]
        if isinstance(ref, IssueRef)
        else _repositories(args.repo or [], ref)
    )
    principal = _current_principal()
    qhash = _query_hash(args.verb, repos, ref, sections, filters)
    with _connect(_snapshot_db_path()) as conn:
        _require_active_credential(conn, principal)
        snapshot_id, offset, published_at, problems = _acquire_snapshot(
            conn, args, principal, repos, qhash
        )
        rows = (
            _project_snapshot_rows(conn, snapshot_id, ref, sections, filters)
            if snapshot_id is not None
            else []
        )
        age = max(0.0, time.time() - published_at) if published_at is not None else None
        result: Json = {
            "schema_version": 1,
            "complete": not problems,
            "problems": problems,
            "snapshot_id": snapshot_id,
            "age_seconds": age,
        }
        if ref is not None:
            result["issue"] = _view_result(rows, ref, problems)
        else:
            limit = getattr(args, "limit", None)
            end = offset + limit if limit is not None else len(rows)
            page = rows[offset:end]
            next_cursor: str | None = None
            if snapshot_id is not None and end < len(rows):
                next_cursor = f"snap:{uuid4().hex}"
                conn.execute(
                    "INSERT INTO cursors("
                    "token, snapshot_id, principal, query_hash, offset, created_at"
                    ") VALUES(?, ?, ?, ?, ?, ?)",
                    (next_cursor, snapshot_id, principal, qhash, end, time.time()),
                )
                conn.commit()
            rows = page
            result.update(issues=rows, next_cursor=next_cursor)
    if args.json:
        print(json.dumps(result))
    else:
        _print_rows(rows, sections, problems)
    return 2 if problems else 0


def _run(
    args: argparse.Namespace, filters: dict[str, str], ref: IssueRef | str | None = None
) -> int:
    cursor = str(getattr(args, "cursor", "0"))
    use_snapshot = (
        args.offline
        or args.snapshot
        or cursor.startswith("snap:")
        or (args.fresh and "TBHBDEV_ISSUE_SNAPSHOT_DB" in os.environ)
    )
    if use_snapshot:
        return _run_snapshot(args, filters, ref)
    sections = args.include or []
    rows, problems = _read_github_issues(
        _repositories(args.repo or [], ref), ref, sections, filters
    )
    result: Json = {"schema_version": 1, "complete": not problems, "problems": problems}
    if ref is not None:
        result["issue"] = _view_result(rows, ref, problems)
    else:
        offset = int(cursor)
        end = offset + args.limit if args.limit is not None else len(rows)
        rows, cursor_pos = rows[offset:end], end if end < len(rows) else None
        result.update(issues=rows, next_cursor=cursor_pos)
    if args.json:
        print(json.dumps(result))
    else:
        _print_rows(rows, sections, problems)
    return 2 if problems else 0
