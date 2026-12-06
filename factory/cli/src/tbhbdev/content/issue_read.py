"""Read and filter live GitHub issues."""

import argparse
import json
import re
import sys
from contextlib import suppress
from typing import TYPE_CHECKING, cast
from uuid import UUID

from tbhbdev.content.issue_client import GhClient, IssueRef, SubprocessError
from tbhbdev.content_model import split_issue_record
lazy from tbhbdev.pull_request import close

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from tbhbdev.content_model import Json


_REFERENCE = re.compile(r"(?P<owner>[\w.-]+)/(?P<repo>[\w.-]+)#(?P<number>[1-9][0-9]*)")
FILTERS = ("state", "type", "status", "priority", "label", "run", "pr", "query")
SECTIONS = ("body", "fields", "relations", "notes", "runs")
_REPOSITORY = """query($owner: String!, $name: String!, %s) {
  repository(owner: $owner, name: $name) { %s }
}"""
_ISSUE_FIELDS = "id number title body state issueType { name } updatedAt lastEditedAt"
_PAGE_INFO = "totalCount pageInfo { hasNextPage endCursor }"
_REPOSITORY_PAGE = _REPOSITORY % (
    "$cursor: String",
    (
        "page: issues(first: 100, after: $cursor, states: [OPEN, CLOSED]) {"
        f"nodes {{ {_ISSUE_FIELDS} }} {_PAGE_INFO} }}"
    ),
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


class RefusalError(Exception):
    """Operation refused by policy or state."""


class UnavailableError(Exception):
    """Required input or source is unavailable."""


def add_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--repo", action="append", metavar="OWNER/REPO")
    parser.add_argument("--include", action="append", choices=SECTIONS)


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

    def visible(self, batch: list[object], context: str) -> list[Json]:
        nodes = [node for node in batch if isinstance(node, dict)]
        if len(nodes) != len(batch):
            self.problems.append(f"{context}: restricted endpoint")
        return cast("list[Json]", nodes)

    def check_total(self, page: object, found: int, context: str) -> None:
        count = _at(page, "totalCount")
        if not isinstance(count, int) or count != found:
            self.problems.append(f"{context}: restricted endpoints or missing results")

    def pages(self, query: str, variables: Json, root: str, context: str) -> list[Json]:
        nodes: list[Json] = []
        cursor: str | None = None
        seen: set[str] = set()
        while True:
            response = self.fetch(query, variables | {"cursor": cursor})
            page = _at(response, "data", root, "page")
            batch = _at(page, "nodes")
            info = _at(page, "pageInfo")
            if not isinstance(batch, list) or not isinstance(info, dict):
                reason = "missing page" if cursor else "restricted or unavailable"
                self.problems.append(f"{context}: {reason}")
                return nodes
            nodes.extend(self.visible(cast("list[object]", batch), context))
            more = info.get("hasNextPage")
            if more is False:
                self.check_total(page, len(nodes), context)
                return nodes
            end = info.get("endCursor")
            if more is not True or not isinstance(end, str) or not end or end in seen:
                self.problems.append(f"{context}: missing page cursor")
                return nodes
            seen.add(end)
            cursor = end

    def related(
        self, issue: Json, field: str, shape: str, *, options: str = ""
    ) -> list[Json]:
        connection = (
            f"page: {field}(first: 100, after: $cursor{options}) {{"
            f"nodes {{ {shape} }} {_PAGE_INFO} }}"
        )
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

    def relations(self, row: Json) -> Json:
        response = self.fetch(
            _NODE % ("", f"parent {{ {_ENDPOINT} }}"), {"id": row["node_id"]}
        )
        parent = _at(response, "data", "node", "parent")
        parent_address = _endpoint(parent) if isinstance(parent, dict) else None
        relations = {
            field: [_endpoint(node) for node in self.related(row, field, _ENDPOINT)]
            for field in _RELATIONS
        }
        if (
            not isinstance(_at(response, "data", "node"), dict)
            or any("restricted" in endpoints for endpoints in relations.values())
            or parent_address == "restricted"
        ):
            self.problems.append(f"{row['address']}: restricted relation endpoint")
        result: Json = {**relations}
        result["parent"] = parent_address
        return result

    def pull_requests(self, row: Json, text: str) -> list[str]:
        linked = self.related(
            row,
            "closedByPullRequestsReferences",
            _ENDPOINT,
            options=", includeClosedPrs: true",
        )
        return [_endpoint(pr) for pr in linked] + [
            f"{repo or row['repo']}#{number}" for repo, number in _PR_REF.findall(text)
        ]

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
            row["pull_requests"] = self.pull_requests(row, text)
        return row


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


def _read_qualified(reader: _GitHubReader, reference: IssueRef) -> list[Json] | None:
    response = reader.fetch(
        _QUALIFIED_ISSUE,
        {"owner": reference.owner, "name": reference.repo, "number": reference.number},
    )
    if not isinstance(node := _at(response, "data", "repository", "issue"), dict):
        reader.problems.append(f"{reference.issue_id}: restricted or unavailable")
        return None
    repo = f"{reference.owner}/{reference.repo}".casefold()
    return [reader.summary(node, repo)]


def _read_repositories(reader: _GitHubReader, repos: Sequence[str]) -> list[Json]:
    rows: list[Json] = []
    for repo in dict.fromkeys(repo.casefold() for repo in repos):
        owner, name = repo.split("/", 1)
        nodes = reader.pages(
            _REPOSITORY_PAGE, {"owner": owner, "name": name}, "repository", repo
        )
        rows.extend(reader.summary(node, repo) for node in nodes)
    return rows


def _named(rows: list[Json], reference: str) -> list[Json]:
    if identifier := _uuid(reference):
        return [row for row in rows if row["id"] == identifier]
    return [
        row
        for row in rows
        if reference
        in (
            _at(row, "fields", "Name"),
            *cast("list[str]", _at(row, "fields", "aliases") or []),
        )
    ]


def _find(
    reader: _GitHubReader, repos: Sequence[str], reference: IssueRef | str | None
) -> list[Json] | None:
    if isinstance(reference, IssueRef):
        return _read_qualified(reader, reference)
    rows = _read_repositories(reader, repos)
    if reference is None:
        return rows
    rows = _named(rows, reference)
    return None if len(rows) <= 1 and reader.problems else rows


def _present(
    reader: _GitHubReader,
    rows: list[Json],
    reference: IssueRef | str | None,
    sections: Sequence[str],
    filters: Mapping[str, str],
) -> list[Json]:
    if reference is None or len(rows) == 1:
        rows = [
            row
            for row in (reader.details(row, sections, filters) for row in rows)
            if _matches(row, filters)
        ]
    keep = {"id", "address", "repo", "title", "state", "type", "revisions", "labels"}
    keep.update(sections)
    rows.sort(key=lambda row: (row["id"] is None, str(row["id"]), str(row["address"])))
    return [{key: value for key, value in row.items() if key in keep} for row in rows]


def _read_github_issues(
    repos: Sequence[str],
    reference: IssueRef | str | None,
    sections: Sequence[str],
    filters: Mapping[str, str],
) -> tuple[list[Json], list[str]]:
    """Read visible GitHub issues and report any gaps in the result."""
    reader = _GitHubReader()
    rows = _find(reader, repos, reference)
    if rows is None:
        return [], reader.problems
    return _present(reader, rows, reference, sections, filters), reader.problems


def run_if_requested(args: argparse.Namespace) -> int | None:
    if args.verb == "view":
        return _run(args, {})
    if args.verb == "list":
        filters = {
            name: value
            for name in FILTERS
            if (value := getattr(args, name)) is not None
        }
        if args.repo or args.fresh or args.include or filters:
            return _run(args, filters)
    return None


def _reference(args: argparse.Namespace) -> IssueRef | str | None:
    if args.verb != "view":
        return None
    if "#" not in args.ref:
        return cast("str", args.ref)
    if (ref := qualified_ref(args.ref)) is None:
        msg = "expected a qualified address of the form owner/repo#N"
        raise argparse.ArgumentTypeError(msg)
    return ref


def _repositories(args: argparse.Namespace, ref: IssueRef | str | None) -> list[str]:
    repos = args.repo or []
    if not repos and not isinstance(ref, IssueRef):
        done = close.gh(
            ["repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"]
        )
        if done.returncode or not done.stdout.strip():
            msg = "cannot resolve the current GitHub repository; supply --repo"
            raise UnavailableError(msg)
        repos = [done.stdout.strip()]
    return [close.issue_repository(repo) for repo in repos]


def _one(ref: IssueRef | str, rows: list[Json], problems: list[str]) -> Json:
    if len(rows) > 1 or not (rows or problems):
        addresses = ", ".join(str(row["address"]) for row in rows)
        msg = (
            f"ambiguous alias {ref}: {addresses}" if rows else f"issue {ref} not found"
        )
        raise RefusalError(msg)
    return {"issue": next(iter(rows), None)}


def _print(rows: list[Json], include: list[str]) -> None:
    for row in rows:
        print(f"{row['id'] or '-'}\t{row['address']}\t{row['state']}\t{row['title']}")
        for section in include:
            print(f"{section}: {json.dumps(row[section], ensure_ascii=False)}")


def _emit(
    args: argparse.Namespace, result: Json, rows: list[Json], problems: list[str]
) -> None:
    if args.json:
        print(json.dumps(result))
        return
    _print(rows, args.include or [])
    if not rows and not problems:
        print("(no issues)")
    sys.stderr.writelines(f"{problem}\n" for problem in problems)


def _run(args: argparse.Namespace, filters: dict[str, str]) -> int:
    if args.verb == "list" and (args.offline or args.snapshot):
        msg = "GitHub list options require a live read"
        raise argparse.ArgumentTypeError(msg)
    ref = _reference(args)
    rows, problems = _read_github_issues(
        _repositories(args, ref), ref, args.include or [], filters
    )
    result: Json = {"schema_version": 1, "complete": not problems, "problems": problems}
    if ref is not None:
        result.update(_one(ref, rows, problems))
    else:
        end = args.cursor + args.limit if args.limit is not None else len(rows)
        cursor = end if end < len(rows) else None
        rows = rows[args.cursor : end]
        result.update(issues=rows, next_cursor=cursor)
    _emit(args, result, rows, problems)
    return 2 if problems else 0
