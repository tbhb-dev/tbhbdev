"""Read and filter live GitHub issues."""

import argparse
import json
import os
import re
import sys
from contextlib import suppress
from typing import TYPE_CHECKING, cast
from uuid import UUID, uuid4

from tbhbdev.content.issue.read_snapshot import (
    SnapshotReadOps,
    issue_repository,
    run_snapshot_read,
)
from tbhbdev.content.issue_client import GitHubClient, IssueRef, SubprocessError
from tbhbdev.content.model import Refused, split_issue_record
from tbhbdev.support import tools

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from tbhbdev.support.json import Json


_REFERENCE = re.compile(r"(?P<owner>[\w.-]+)/(?P<repo>[\w.-]+)#(?P<number>[1-9][0-9]*)")
_FILTERS = ("state", "type", "status", "priority", "label", "run", "pr", "query")
SECTIONS = ("body", "fields", "relations", "notes", "runs")
_BASE_ISSUE_FIELDS = (
    "id number title body state issueType { name } updatedAt lastEditedAt"
)
_CONNECTION = (
    "page: %s(first: 100, after: $cursor%s) {"
    " nodes { %s } totalCount pageInfo { hasNextPage endCursor } }"
)
_REPOSITORY = (
    "query($owner: String!, $name: String!, %s) {"
    " repository(owner: $owner, name: $name) { %s } }"
)
_NODE = "query($id: ID!%s) { node(id: $id) { ... on Issue { %s } } }"
_ORG_ID_FIELDS_QUERY = (
    "query($owner: String!) { organization(login: $owner) "
    "{ issueFields(first: 50) { nodes { ... on IssueFieldText { id name } } } } }"
)
_SET_ORG_FIELD_MUTATION = (
    "mutation($issue: ID!, $fields: [IssueFieldCreateOrUpdateInput!]!) { "
    "setIssueFieldValue(input: {issueId: $issue, issueFields: $fields}) "
    "{ issue { id } } }"
)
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


def inline_connection(
    field: str, shape: str, *, first: int = 50, options: str = ""
) -> str:
    """Return a GraphQL selection for an inline connection on an Issue node."""
    return (
        f"{field}(first: {first}{options}) {{ "
        f"nodes {{ {shape} }} totalCount pageInfo {{ hasNextPage endCursor }} }}"
    )


_ISSUE_FIELDS = " ".join(
    [
        _BASE_ISSUE_FIELDS,
        inline_connection("issueFieldValues", _FIELD_VALUES, first=20),
        inline_connection("labels", "name"),
    ]
)


def inline_fields(
    sections: Sequence[str],
    filters: Mapping[str, str] | None = None,
    *,
    extra: Sequence[str] = (),
) -> str:
    """Build the Issue GraphQL field list for the requested sections and filters."""
    parts = [_ISSUE_FIELDS]
    active_filters = filters or {}
    if ({"notes", "runs"} & set(sections)) or ({"run", "pr"} & set(active_filters)):
        parts.append(inline_connection("comments", "id body updatedAt"))
    if "relations" in sections:
        parts.append(f"parent {{ {_ENDPOINT} }}")
        parts.extend(
            inline_connection(field, _ENDPOINT, first=20) for field in _RELATIONS
        )
    parts.extend(extra)
    return " ".join(parts)


_REPO = r"[a-z0-9-]+/[a-z0-9_.-]+"
_RUN_REF = re.compile(
    rf"(?:https://github\.com/{_REPO}/actions/runs/|\brun +)([0-9]+)\b", re.IGNORECASE
)
_PR_REF = re.compile(
    rf"(?:https://github\.com/({_REPO})/pull/|\bPR +#)([0-9]+)\b", re.IGNORECASE
)


def add_freshness_flags(parser: argparse.ArgumentParser) -> None:
    """Register mutually exclusive freshness flags on an issue read parser."""
    freshness = parser.add_mutually_exclusive_group()
    freshness.add_argument("--offline", action="store_true")
    freshness.add_argument("--snapshot", action="store_true")
    freshness.add_argument("--fresh", action="store_true")


def add_live_read_flags(
    listing: argparse.ArgumentParser,
    view: argparse.ArgumentParser,
    non_blank: Callable[[str], str],
) -> None:
    view.add_argument("ref", type=non_blank)
    view.add_argument("--json", action="store_true")
    add_freshness_flags(view)
    for parser in (listing, view):
        parser.add_argument("--repo", action="append", metavar="OWNER/REPO")
        parser.add_argument("--include", action="append", choices=SECTIONS)
    for name in _FILTERS:
        listing.add_argument(f"--{name}", type=non_blank)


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
        self.api = GitHubClient()
        self.problems: list[str] = []
        self._inline: dict[str, Json] = {}
        self._org_id_fields: dict[str, str | None] = {}

    def fetch(self, query: str, variables: Json) -> Json:
        try:
            return self.api.graphql(query, variables)
        except OSError, RuntimeError, ValueError, SubprocessError:
            return {}

    def visible_nodes(self, batch: list[object], context: str) -> list[Json]:
        visible = [node for node in batch if isinstance(node, dict)]
        if len(batch) != len(visible):
            self.problems.append(f"{context}: restricted endpoint")
        return visible

    def pages(
        self,
        query: str,
        variables: Json,
        root: str,
        context: str,
        *,
        initial: object = None,
    ) -> list[Json]:
        nodes: list[Json] = []
        cursor: str | None = None
        seen = {""}
        page: object = initial
        while True:
            if page is None:
                response = self.fetch(query, variables | {"cursor": cursor})
                page = _at(response, "data", root, "page")
            batch, info = _at(page, "nodes"), _at(page, "pageInfo")
            if not isinstance(batch, list) or not isinstance(info, dict):
                reason = "missing page" if cursor else "restricted or unavailable"
                self.problems.append(f"{context}: {reason}")
                return nodes
            nodes.extend(self.visible_nodes(cast("list[object]", batch), context))
            match info:
                case {"hasNextPage": False}:
                    break
                case {"hasNextPage": True, "endCursor": str(end)} if end not in seen:
                    seen.add(end)
                    cursor = end
                    page = None
                case _:
                    self.problems.append(f"{context}: missing page cursor")
                    return nodes
        count = _at(page, "totalCount")
        if not isinstance(count, int) or count != len(nodes):
            self.problems.append(f"{context}: restricted endpoints or missing results")
        return nodes

    def related(
        self,
        issue: Json,
        field: str,
        shape: str,
        *,
        options: str = "",
        initial: object = None,
    ) -> list[Json]:
        connection = _CONNECTION % (field, options, shape)
        return self.pages(
            _NODE % (", $cursor: String", connection),
            {"id": issue["node_id"]},
            "node",
            f"{issue['address']} {field}",
            initial=initial,
        )

    def connection(
        self, issue: Json, field: str, shape: str, *, options: str = ""
    ) -> list[Json]:
        node = self._inline.get(str(issue["node_id"]))
        if isinstance(node, dict) and field in node:
            initial = node[field]
            if not isinstance(initial, dict):
                self.problems.append(
                    f"{issue['address']} {field}: restricted or unavailable"
                )
                return []
            return self.related(issue, field, shape, options=options, initial=initial)
        return self.related(issue, field, shape, options=options)

    def _org_id_field(self, owner: str) -> str | None:
        if owner not in self._org_id_fields:
            response = self.fetch(_ORG_ID_FIELDS_QUERY, {"owner": owner})
            nodes = _at(response, "data", "organization", "issueFields", "nodes")
            field_id = None
            if isinstance(nodes, list):
                for node in cast("list[object]", nodes):
                    if (
                        isinstance(node, dict)
                        and node.get("name") == "ID"
                        and isinstance(node.get("id"), str)
                    ):
                        field_id = node["id"]
                        break
            self._org_id_fields[owner] = field_id
        return self._org_id_fields[owner]

    def _assign_org_id(self, row: Json, repo: str) -> str | None:
        field_id = self._org_id_field(repo.split("/", 1)[0])
        if field_id is None:
            return None
        identifier = str(uuid4())
        configure = getattr(self.api, "configure", None)
        if callable(configure):
            configure(repo, projects=True)
        try:
            self.api.graphql(
                _SET_ORG_FIELD_MUTATION,
                {
                    "issue": row["node_id"],
                    "fields": [{"fieldId": field_id, "textValue": identifier}],
                },
            )
        except OSError, RuntimeError, ValueError, SubprocessError, Refused:
            return None
        return identifier

    def summary(self, node: Json, repo: str) -> Json:
        address = f"{repo}#{node['number']}"
        self._inline[str(node["id"])] = node
        body = cast("str", node["body"])
        try:
            body, record = split_issue_record(body)
        except TypeError, ValueError:
            self.problems.append(f"{address}: invalid issue record")
            record = None
        row: Json = {"address": address, "node_id": node["id"]}
        fields = dict(record or {})
        before = len(self.problems)
        for field in self.connection(row, "issueFieldValues", _FIELD_VALUES):
            name = _at(field, "field", "name")
            value = next((field[key] for key in _FIELD_KEYS if key in field), None)
            if isinstance(name, str) and value is not None:
                fields[name] = value
            else:
                self.problems.append(f"{address}: restricted issue field")
        identifier = _uuid(fields.get("ID"))
        if identifier is None and len(self.problems) == before and "ID" not in fields:
            identifier = self._assign_org_id(row, repo)
            if identifier is not None:
                fields["ID"] = identifier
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
        row["labels"] = [
            label["name"] for label in self.connection(row, "labels", "name")
        ]
        if ({"notes", "runs"} & set(sections)) or ({"run", "pr"} & set(filters)):
            row["notes"] = self.connection(row, "comments", "id body updatedAt")
        if "relations" in sections:
            row["relations"] = self.relations(row)
        notes = cast("list[Json]", row.get("notes", []))
        text = "\n".join([str(row["body"]), *(str(note["body"]) for note in notes)])
        if "runs" in sections or "run" in filters:
            row["runs"] = sorted(set(_RUN_REF.findall(text)))
        if "pr" in filters:
            opts = ", includeClosedPrs: true"
            linked = self.related(
                row, "closedByPullRequestsReferences", _ENDPOINT, options=opts
            )
            row["pull_requests"] = [_endpoint(pr) for pr in linked] + [
                f"{repo or row['repo']}#{number}"
                for repo, number in _PR_REF.findall(text)
            ]
        return row

    def relations(self, row: Json) -> Json:
        inline = self._inline.get(str(row["node_id"]))
        if isinstance(inline, dict) and "parent" in inline:
            node: object = inline
        else:
            query = _NODE % ("", f"parent {{ {_ENDPOINT} }}")
            node = _at(self.fetch(query, {"id": row["node_id"]}), "data", "node")
        parent = _at(node, "parent")
        parent_address = _endpoint(parent) if isinstance(parent, dict) else None
        relations = {
            field: [_endpoint(edge) for edge in self.connection(row, field, _ENDPOINT)]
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
        self,
        repos: Sequence[str],
        reference: IssueRef | str | None,
        *,
        fields: str = _ISSUE_FIELDS,
    ) -> list[Json]:
        if isinstance(reference, IssueRef):
            owner, name = reference.owner, reference.repo
            variables: Json = {"owner": owner, "name": name, "number": reference.number}
            query = _REPOSITORY % (
                "$number: Int!",
                f"issue(number: $number) {{ {fields} }}",
            )
            response = self.fetch(query, variables)
            node = _at(response, "data", "repository", "issue")
            if isinstance(node, dict):
                return [self.summary(node, f"{owner}/{name}".casefold())]
            self.problems.append(f"{reference.issue_id}: restricted or unavailable")
            return []
        page_query = _REPOSITORY % (
            "$cursor: String",
            _CONNECTION % ("issues", ", states: [OPEN, CLOSED]", fields),
        )
        rows = []
        for repo in dict.fromkeys(repo.casefold() for repo in repos):
            owner, name = repo.split("/", 1)
            nodes = self.pages(
                page_query, {"owner": owner, "name": name}, "repository", repo
            )
            rows.extend(self.summary(node, repo) for node in nodes)
        return rows


def _matches(row: Json, filters: Mapping[str, str]) -> bool:
    query = f"{row['title']}\n{row['body']}\n{_at(row, 'fields', 'Name') or ''}"
    prs = cast("list[str]", row.get("pull_requests", []))
    values = {
        "state": [row["state"]],
        "type": [row.get("type")],
        "status": [_at(row, "fields", "Work status")],
        "priority": [_at(row, "fields", "Priority")],
        "label": cast("list[str]", row.get("labels", [])),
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


def _resolve_reference(rows: list[Json], reference: str) -> list[Json]:
    if identifier := _uuid(reference):
        return [
            row
            for row in rows
            if (row.get("id") or _uuid(_at(row, "fields", "ID"))) == identifier
        ]
    return [
        row
        for row in rows
        if reference == _at(row, "fields", "Name")
        or reference in cast("list[str]", _at(row, "fields", "aliases") or [])
    ]


def _read_github_issues(
    repos: Sequence[str],
    reference: IssueRef | str | None,
    sections: Sequence[str],
    filters: Mapping[str, str],
) -> tuple[list[Json], list[str]]:
    """Read visible GitHub issues and report any gaps in the result."""
    reader = _GitHubReader()
    rows = reader.summaries(repos, reference, fields=inline_fields(sections, filters))
    if isinstance(reference, str):
        rows = _resolve_reference(rows, reference)
        if len(rows) <= 1 and reader.problems:
            return [], reader.problems
    if reference is None or len(rows) == 1:
        detailed = (reader.details(row, sections, filters) for row in rows)
        rows = [row for row in detailed if _matches(row, filters)]
    keep = {"id", "address", "repo", "title", "state", "type", "revisions", "labels"}
    keep.update(sections)
    rows.sort(key=lambda row: (row["id"] is None, str(row["id"]), str(row["address"])))
    rows = [{key: value for key, value in row.items() if key in keep} for row in rows]
    return rows, reader.problems


def run_if_requested(args: argparse.Namespace) -> int | None:
    if args.verb == "view":
        ref = qualified_ref(args.ref) if "#" in args.ref else args.ref
        if ref is None:
            msg = "expected a qualified address of the form owner/repo#N"
            raise argparse.ArgumentTypeError(msg)
        return _run(args, {}, ref)
    if args.verb == "list" and _selects_backend(args):
        if getattr(args, "plan", None) is not None:
            msg = "--plan requires the local JSON issue store"
            raise argparse.ArgumentTypeError(msg)
        flags = vars(args)
        return _run(args, {n: flags[n] for n in _FILTERS if flags[n] is not None})
    return None


def _selects_backend(args: argparse.Namespace) -> bool:
    flags = vars(args)
    snapshot_flag = (args.offline or args.snapshot) and bool(
        os.environ.get("TBHBDEV_ISSUE_SNAPSHOT")
    )
    return bool(
        args.repo
        or args.fresh
        or args.include
        or any(flags[name] is not None for name in _FILTERS)
        or isinstance(args.cursor, str)
        or snapshot_flag
    )


def _repositories(repos: Sequence[str], ref: IssueRef | str | None) -> list[str]:
    if not repos and not isinstance(ref, IssueRef):
        done = tools.gh(
            ["repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"]
        )
        if done.returncode or not done.stdout.strip():
            msg = "cannot resolve the current GitHub repository; supply --repo"
            raise RuntimeError(msg)
        repos = [done.stdout.strip()]
    return [issue_repository(repo) for repo in repos]


def _view_issue(
    rows: list[Json], problems: list[str], ref: IssueRef | str
) -> Json | None:
    if len(rows) == 1 or (not rows and problems):
        return next(iter(rows), None)
    addrs = ", ".join(str(row["address"]) for row in rows)
    raise Refused(
        f"ambiguous alias {ref}: {addrs}" if rows else f"issue {ref} not found"
    )


def _print_rows(rows: list[Json], sections: Sequence[str], problems: list[str]) -> None:
    for row in rows:
        identifier = row.get("id") or _uuid(_at(row, "fields", "ID")) or "-"
        head = f"{identifier}\t{row['address']}\t{row['state']}"
        print(f"{head}\t{row['title']}")
        for section in sections:
            value = (
                row.get("comments", [])
                if section == "notes" and section not in row
                else row.get(section)
            )
            print(f"{section}: {json.dumps(value, ensure_ascii=False)}")
    if not rows and not problems:
        print("(no issues)")
    sys.stderr.writelines(f"{problem}\n" for problem in problems)


def _emit_result(
    args: argparse.Namespace,
    result: Json,
    rows: list[Json],
    sections: Sequence[str],
    problems: list[str],
) -> int:
    if args.json:
        print(json.dumps(result))
    else:
        _print_rows(rows, sections, problems)
    return 2 if problems else 0


def _run(
    args: argparse.Namespace, filters: dict[str, str], ref: IssueRef | str | None = None
) -> int:
    cursor = getattr(args, "cursor", 0)
    if args.fresh and isinstance(cursor, str):
        msg = "snapshot cursor cannot be used with --fresh"
        raise argparse.ArgumentTypeError(msg)
    if args.offline or args.snapshot or isinstance(cursor, str):
        ops = SnapshotReadOps(
            validate_repo=issue_repository,
            resolve_reference=_resolve_reference,
            view_issue=_view_issue,
            matches=_matches,
            emit=_emit_result,
        )
        return run_snapshot_read(args, filters, ref, ops)
    sections = args.include or []
    repos = _repositories(args.repo or [], ref)
    rows, problems = _read_github_issues(repos, ref, sections, filters)
    result: Json = {"schema_version": 1, "complete": not problems, "problems": problems}
    if ref is not None:
        result["issue"] = _view_issue(rows, problems, ref)
    else:
        offset = cast("int", args.cursor)
        end = offset + args.limit if args.limit is not None else len(rows)
        rows, cursor = rows[offset:end], end if end < len(rows) else None
        result.update(issues=rows, next_cursor=cursor)
    return _emit_result(args, result, rows, sections, problems)
