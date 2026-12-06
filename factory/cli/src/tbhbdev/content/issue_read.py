"""Read and filter live GitHub issues."""

import argparse
import json
import os
import re
import sys
from contextlib import suppress
from typing import TYPE_CHECKING, cast
from uuid import UUID

from tbhbdev.content import issue_snapshot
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


def _fetch_all_for_snapshot(repos: Sequence[str]) -> tuple[list[Json], list[str]]:
    reader = _GitHubReader()
    rows = reader.summaries(repos, None)
    detailed = [reader.details(row, SECTIONS, {"pr": "*"}) for row in rows]
    return detailed, reader.problems


def _project_snapshot_rows(
    rows: list[Json],
    ref: IssueRef | str | None,
    sections: Sequence[str],
    filters: Mapping[str, str],
) -> list[Json]:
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
        repos = (
            [f"{ref.owner}/{ref.repo}".casefold()]
            if isinstance(ref, IssueRef)
            else _repositories(args.repo or [], ref)
        )
        hooks = issue_snapshot.SnapshotHooks(
            fetch_all=_fetch_all_for_snapshot,
            project_rows=_project_snapshot_rows,
            view_result=_view_result,
            print_rows=_print_rows,
        )
        return issue_snapshot.run_snapshot(args, filters, ref, repos, hooks)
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
