"""Read and filter live GitHub issues."""

import argparse
import json
import os
import re
import sys
from contextlib import suppress
from typing import TYPE_CHECKING, cast
from uuid import UUID

from tbhbdev.content.issue import read_filters
from tbhbdev.content.issue import read_queries as queries
from tbhbdev.content.issue.read_snapshot import (
    CURRENT_REVISION,
    SnapshotReadOps,
    issue_repository,
    run_snapshot_read,
)
from tbhbdev.content.issue_client import GitHubClient, IssueRef, SubprocessError
from tbhbdev.content.model import Refused, split_issue_record
from tbhbdev.support import tools

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping, Sequence

    from tbhbdev.support.json import Json


_REFERENCE = re.compile(r"(?P<owner>[\w.-]+)/(?P<repo>[\w.-]+)#(?P<number>[1-9][0-9]*)")
_LOCAL_REFERENCE = re.compile(r"#?(?P<number>[1-9][0-9]*)")
_UNFETCHED = object()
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
        parser.add_argument("--include", action="append", choices=read_filters.SECTIONS)
    for name in read_filters.FILTERS:
        help_text = "Match an issue name or alias exactly." if name == "alias" else None
        listing.add_argument(f"--{name}", type=non_blank, help=help_text)
    listing.add_argument(
        "--revision",
        nargs="?",
        const=CURRENT_REVISION,
        type=non_blank,
        metavar="REVISION",
        help="Pin the current stored snapshot or list an earlier pinned revision.",
    )


def qualified_ref(source: str) -> IssueRef | None:
    if match := _REFERENCE.fullmatch(source):
        return IssueRef(match["owner"], match["repo"], int(match["number"]))
    return None


def resolve_ref(source: str, repo: str | None) -> IssueRef | None:
    """Read an owner/repo#N reference, or #N and N against the repository REPO."""
    if repo and (match := _LOCAL_REFERENCE.fullmatch(source)):
        owner, name = repo.split("/", 1)
        return IssueRef(owner, name, int(match["number"]))
    return qualified_ref(source)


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
        self.incomplete_page = False
        self.issue_nodes: dict[object, Json] = {}

    def fetch(self, query: str, variables: Json) -> Json:
        try:
            return self.api.graphql(query, variables)
        except OSError, RuntimeError, ValueError, SubprocessError:
            return {}

    def _page_problem(self, context: str, reason: str) -> None:
        self.problems.append(f"{context}: {reason}")
        self.incomplete_page = True

    def visible_nodes(self, batch: list[object], context: str) -> list[Json]:
        visible = [node for node in batch if isinstance(node, dict)]
        if len(visible) != len(batch):
            self._page_problem(context, "restricted endpoint")
        return visible

    def pages(
        self,
        query: str,
        variables: Json,
        root: str,
        context: str,
        *,
        initial: object = _UNFETCHED,
    ) -> list[Json]:
        nodes: list[Json] = []
        cursor: str | None = None
        seen = {""}
        page = initial
        while True:
            if page is _UNFETCHED:
                response = self.fetch(query, variables | {"cursor": cursor})
                page = _at(response, "data", root, "page")
            batch, info = _at(page, "nodes"), _at(page, "pageInfo")
            if not isinstance(batch, list) or not isinstance(info, dict):
                reason = "missing page" if cursor else "restricted or unavailable"
                self._page_problem(context, reason)
                return nodes
            nodes.extend(self.visible_nodes(cast("list[object]", batch), context))
            match info:
                case {"hasNextPage": False}:
                    break
                case {"hasNextPage": True, "endCursor": str(end)} if end not in seen:
                    seen.add(end)
                    cursor = end
                    page = _UNFETCHED
                case _:
                    self._page_problem(context, "missing page cursor")
                    return nodes
        count = _at(page, "totalCount")
        if type(count) is not int or count != len(nodes):
            self._page_problem(context, "restricted endpoints or missing results")
        return nodes

    def related(
        self, issue: Json, field: str, shape: str, *, options: str = ""
    ) -> list[Json]:
        connection = queries.CONNECTION % (field, options, shape)
        return self.pages(
            queries.NODE % (", $cursor: String", connection),
            {"id": issue["node_id"]},
            "node",
            f"{issue['address']} {field}",
            initial=self.issue_nodes.get(issue["address"], {}).get(field, _UNFETCHED),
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
        for field in self.related(row, "issueFieldValues", queries.FIELD_VALUES):
            name = _at(field, "field", "name")
            value = next(
                (field[key] for key in queries.FIELD_KEYS if key in field), None
            )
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
        if ({"notes", "runs"} & set(sections)) or ({"run", "pr"} & set(filters)):
            row["notes"] = self.related(row, "comments", queries.COMMENT_FIELDS)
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
                queries.ENDPOINT,
                options=queries.CLOSED_PRS,
            )
            row["pull_requests"] = [_endpoint(pr) for pr in linked] + [
                f"{repo or row['repo']}#{number}"
                for repo, number in _PR_REF.findall(text)
            ]
        return row

    def relations(self, row: Json) -> Json:
        cached = self.issue_nodes.get(row["address"], {})
        node: object = cached
        if "parent" not in cached:
            query = queries.NODE % ("", f"parent {{ {queries.ENDPOINT} }}")
            node = _at(self.fetch(query, {"id": row["node_id"]}), "data", "node")
        parent = _at(node, "parent")
        parent_address = _endpoint(parent) if isinstance(parent, dict) else None
        relations = {
            field: [
                _endpoint(node) for node in self.related(row, field, queries.ENDPOINT)
            ]
            for field in queries.RELATIONS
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
        sections: Sequence[str] = (),
        filters: Collection[str] = (),
    ) -> list[Json]:
        if isinstance(reference, IssueRef):
            owner, name = reference.owner, reference.repo
            variables: Json = {"owner": owner, "name": name, "number": reference.number}
            response = self.fetch(queries.QUALIFIED_ISSUE, variables)
            node = _at(response, "data", "repository", "issue")
            if isinstance(node, dict):
                return [self.summary(node, f"{owner}/{name}".casefold())]
            self.problems.append(f"{reference.issue_id}: restricted or unavailable")
            return []
        rows = []
        query = queries.inventory_query(sections, filters)
        for repo in dict.fromkeys(repo.casefold() for repo in repos):
            owner, name = repo.split("/", 1)
            nodes = self.pages(
                query, {"owner": owner, "name": name}, "repository", repo
            )
            self.issue_nodes.update(
                (f"{repo}#{node['number']}", node) for node in nodes
            )
            rows.extend(self.summary(node, repo) for node in nodes)
        return rows


def _resolve_reference(rows: list[Json], reference: str) -> list[Json]:
    if identifier := _uuid(reference):
        return [
            row
            for row in rows
            if (row.get("id") or _uuid(_at(row, "fields", "ID"))) == identifier
        ]
    return [row for row in rows if read_filters.matches_alias(row, reference)]


def _read_github_issues(
    repos: Sequence[str],
    reference: IssueRef | str | None,
    sections: Sequence[str],
    filters: Mapping[str, str],
) -> tuple[list[Json], list[str]]:
    """Read visible GitHub issues and report any gaps in the result."""
    reader = _GitHubReader()
    rows = reader.summaries(repos, reference, sections, filters)
    if isinstance(reference, str):
        rows = _resolve_reference(rows, reference)
        if len(rows) <= 1 and reader.problems:
            return [], reader.problems
    if reference is None or len(rows) == 1:
        detailed = (reader.details(row, sections, filters) for row in rows)
        rows = [row for row in detailed if read_filters.matches(row, filters)]
    if reference is None and reader.incomplete_page:
        return [], reader.problems
    return read_filters.project_sections(rows, sections), reader.problems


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
        if args.layers:
            msg = "--layers requires the local JSON issue store"
            raise argparse.ArgumentTypeError(msg)
        flags = vars(args)
        return _run(
            args, {n: flags[n] for n in read_filters.FILTERS if flags[n] is not None}
        )
    return None


def _selects_backend(args: argparse.Namespace) -> bool:
    flags = vars(args)
    local_options = args.plan is not None or args.layers
    snapshot_flag = (args.offline or args.snapshot) and bool(
        os.environ.get("TBHBDEV_ISSUE_SNAPSHOT")
    )
    return bool(
        args.repo
        or args.fresh
        or args.include
        or any(
            flags[name] is not None for name in read_filters.FILTERS if name != "alias"
        )
        or (args.alias is not None and not local_options)
        or isinstance(args.cursor, str)
        or snapshot_flag
        or args.revision is not None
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
        if "revision" in result:
            print(f"Revision {result['revision']}")
        _print_rows(rows, sections, problems)
    return 2 if problems else 0


def _run(
    args: argparse.Namespace, filters: dict[str, str], ref: IssueRef | str | None = None
) -> int:
    cursor = getattr(args, "cursor", 0)
    revision = getattr(args, "revision", None)
    if revision is not None and (args.fresh or isinstance(cursor, str)):
        msg = "--revision cannot be used with --fresh or a snapshot cursor"
        raise argparse.ArgumentTypeError(msg)
    if args.fresh and isinstance(cursor, str):
        msg = "snapshot cursor cannot be used with --fresh"
        raise argparse.ArgumentTypeError(msg)
    if args.offline or args.snapshot or isinstance(cursor, str) or revision is not None:
        ops = SnapshotReadOps(
            validate_repo=issue_repository,
            resolve_reference=_resolve_reference,
            view_issue=_view_issue,
            matches=read_filters.matches,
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
