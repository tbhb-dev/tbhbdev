"""Issue staging, audit, read, and write commands."""

import argparse
import json
import os
import subprocess  # nosec B404
import sys
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn, cast, override
from uuid import uuid4

from tbhbdev import content_vet, issue_check, issue_ids, issue_import, issue_status
from tbhbdev.content import issue_read, issue_relations
from tbhbdev.content import issues as content
from tbhbdev.content.issue_client import GhClient, IssueRef, SubprocessError
from tbhbdev.content.issues import WorkNote
lazy from tbhbdev.pull_request import close

if TYPE_CHECKING:
    from collections.abc import Iterator

    from tbhbdev.content.issues import Json

EXIT_OK = 0
EXIT_REFUSED = 1
EXIT_UNAVAILABLE = 2
EXIT_USAGE = 64

READ_VERBS = frozenset({"list", "show"})
NEW_VERBS = READ_VERBS | {"update", "comment", "reopen", "view", "move"}

_TRANSFER_ADDRESS = "number repository { nameWithOwner }"
_TRANSFER_ISSUE = f"""query($owner: String!, $name: String!, $number: Int!) {{
  repository(owner: $owner, name: $name) {{
    issue(number: $number) {{
      id {_TRANSFER_ADDRESS} title body state stateReason issueType {{ id name }}
      parent {{ id }} milestone {{ title description dueOn state }}
    }}
  }}
}}"""
_TRANSFER_REPO = """query($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) {
    id nameWithOwner visibility owner { __typename }
  }
}"""
_TRANSFER_AUDIENCE = """query($owner: String!, $name: String!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    page: collaborators(first: 100, after: $cursor) {
      nodes { id }
      totalCount pageInfo { hasNextPage endCursor }
    }
  }
}"""
_TRANSFER = f"""mutation($issue: ID!, $repository: ID!) {{
  transferIssue(input: {{ issueId: $issue, repositoryId: $repository }}) {{
    issue {{ {_TRANSFER_ADDRESS} }}
  }}
}}"""
_TRANSFER_COLLECTIONS = {
    "comments": ("comments", "id body createdAt author { login }", ""),
    "assignees": ("assignees", "login", ""),
    "labels": ("labels", "name color description", ""),
    "children": ("subIssues", "id", ""),
    "blocked_by": ("blockedBy", "id", ""),
    "blocking": ("blocking", "id", ""),
    "work": ("projectItems", "project { id } isArchived", ", includeArchived: true"),
}


class _UsageError(Exception):
    """Invalid command-line usage."""


class _Parser(argparse.ArgumentParser):
    @override
    def error(self, message: str) -> NoReturn:
        raise _UsageError(message)


def _int_at_least(raw: str, minimum: int) -> int:
    value = int(raw)
    if value < minimum:
        msg = f"expected >= {minimum}, got {raw!r}"
        raise argparse.ArgumentTypeError(msg)
    return value


def _positive_int(raw: str) -> int:
    return _int_at_least(raw, 1)


def _non_negative_int(raw: str) -> int:
    return _int_at_least(raw, 0)


def _non_blank(raw: str) -> str:
    if not raw.strip():
        msg = "blank"
        raise argparse.ArgumentTypeError(msg)
    return raw


def _add_read_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true")
    freshness = parser.add_mutually_exclusive_group()
    freshness.add_argument("--offline", action="store_true")
    freshness.add_argument("--snapshot", action="store_true")
    freshness.add_argument("--fresh", action="store_true")
    parser.add_argument("--limit", type=_positive_int, default=None)
    parser.add_argument("--cursor", type=_non_negative_int, default=0)


def _add_write_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--request-id", type=_non_blank, default=None)
    parser.add_argument("--if-version", type=_positive_int, default=None)


def _build_new_parser(prog: str) -> _Parser:
    parser = _Parser(prog=prog, description="Read and update issues.")
    sub = parser.add_subparsers(dest="verb", required=True)

    listing = sub.add_parser("list", help="List issues.")
    show = sub.add_parser("show", help="Show one issue.")
    show.add_argument("id", type=_non_blank)
    for reader in (listing, show):
        _add_read_flags(reader)
    issue_read.add_list_flags(listing, _non_blank)

    view = sub.add_parser("view", help="View a GitHub issue.")
    issue_read.add_view_flags(view, _non_blank)

    move = sub.add_parser("move", help="Change an issue's repository or Work status.")
    move.add_argument("id", type=_non_blank, metavar="OWNER/REPO#N")
    destination = move.add_mutually_exclusive_group(required=True)
    destination.add_argument("--repo", type=_non_blank, metavar="OWNER/REPO")
    destination.add_argument("--status", type=_non_blank)
    move.add_argument("--dry-run", action="store_true")

    update = sub.add_parser("update", help="Update an existing issue.")
    update.add_argument("--title", type=_non_blank, default=None)
    update.add_argument("--state", choices=("open", "closed"), default=None)
    comment = sub.add_parser("comment", help="Append a note to owner/repo#N.")
    comment.add_argument("--body", required=True, type=_non_blank)
    comment.add_argument("--kind", choices=content.WORK_NOTE_KINDS)
    comment.add_argument("--corrects", type=_positive_int, metavar="COMMENT_ID")
    comment.add_argument("--original-author", type=_non_blank)
    comment.add_argument("--original-time", type=_non_blank)
    reopen = sub.add_parser("reopen", help="Reopen a closed issue.")
    for writer in (update, comment, reopen):
        writer.add_argument("id", type=_non_blank)
        _add_write_flags(writer)

    return parser


def _load_store(path: Path) -> dict[str, object]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        msg = f"cannot read issue store: {exc}"
        raise RuntimeError(msg) from exc
    if not isinstance(data, dict) or not isinstance(data.get("issues"), list):
        msg = "invalid issue store format"
        raise TypeError(msg)
    return cast("dict[str, object]", data)


def _find_issue(
    issues: list[dict[str, object]], issue_id: str
) -> tuple[int, dict[str, object]]:
    for index, item in enumerate(issues):
        if item.get("id") == issue_id:
            return index, item
    msg = f"issue {issue_id} not found"
    raise content.Refused(msg)


def _run_read(args: argparse.Namespace, store_path: Path) -> str:
    if args.fresh:
        msg = "live issue source is unavailable"
        raise RuntimeError(msg)
    store = _load_store(store_path)
    if args.offline and store.get("allow_offline") is False:
        msg = "offline reads are disabled for this store"
        raise content.Refused(msg)
    issues = cast("list[dict[str, object]]", store["issues"])
    if args.verb == "list":
        end = args.cursor + args.limit if args.limit is not None else None
        page = issues[args.cursor : end]
        if args.json:
            return json.dumps({"issues": page})
        rows = (
            f"{row.get('id')}\t{row.get('state')}\t{row.get('title')}" for row in page
        )
        return "\n".join(rows) or "(no issues)"
    _, item = _find_issue(issues, args.id)
    if args.json:
        return json.dumps(item)
    return (
        f"{item.get('id')}: {item.get('title')}"
        f" [{item.get('state')}] (v{item.get('version')})"
    )


def _run_comment(args: argparse.Namespace, store_path: Path) -> str:
    original = (args.original_author, args.original_time)
    if (ref := issue_read.qualified_ref(args.id)) is not None:
        args.request_id = args.request_id or uuid4().hex
        request = (args.request_id, args.if_version)
        note = WorkNote(args.body, args.kind, args.corrects, original, request)
        return json.dumps(content.add_comment(ref, note, dry_run=args.dry_run))
    if args.kind or args.corrects or any(original):
        msg = "work notes require a live issue reference (owner/repo#N)"
        raise _UsageError(msg)
    return _run_write(args, store_path)


def _run_write(args: argparse.Namespace, store_path: Path) -> str:
    store = _load_store(store_path)
    issues = cast("list[dict[str, object]]", store["issues"])
    index, item = _find_issue(issues, args.id)
    if args.if_version is not None and item.get("version") != args.if_version:
        msg = f"version mismatch: expected {args.if_version}, got {item.get('version')}"
        raise content.Refused(msg)
    updated = dict(item)
    if args.verb == "update":
        if args.title is not None:
            updated["title"] = args.title
        if args.state is not None:
            updated["state"] = args.state
    elif args.verb == "comment":
        comments = list(cast("list[object]", updated.get("comments", [])))
        comments.append({"body": args.body, "request_id": args.request_id})
        updated["comments"] = comments
    else:
        if updated.get("state") == "open":
            msg = f"issue {args.id} is already open"
            raise content.Refused(msg)
        updated["state"] = "open"
    updated["version"] = cast("int", updated.get("version", 0)) + 1
    if args.request_id is not None:
        updated["last_request_id"] = args.request_id
    if not args.dry_run:
        issues[index] = updated
        store_path.write_text(json.dumps(store, indent=2) + "\n", encoding="utf-8")
    return json.dumps({"dry_run": args.dry_run, "issue": updated})


def _transfer_address(node: object) -> IssueRef | None:
    repo = issue_read._at(node, "repository", "nameWithOwner")  # noqa: SLF001
    number = issue_read._at(node, "number")  # noqa: SLF001
    if isinstance(repo, str) and isinstance(number, int):
        return issue_read.qualified_ref(f"{repo.casefold()}#{number}")
    return None


def _transfer_node(reader: issue_read._GitHubReader, ref: IssueRef) -> Json:
    reply = reader.fetch(
        _TRANSFER_ISSUE, {"owner": ref.owner, "name": ref.repo, "number": ref.number}
    )
    node = issue_read._at(reply, "data", "repository", "issue")  # noqa: SLF001
    if isinstance(node, dict) and _transfer_address(node) == ref:
        return cast("Json", node)
    msg = f"cannot read issue at {ref.issue_id}"
    raise RuntimeError(msg)


def _transfer_destination(
    reader: issue_read._GitHubReader, source: str, destination: str
) -> tuple[str, str]:
    repos = (source, destination)
    metadata: list[tuple[str, str]] = []
    for repo in repos:
        owner, name = repo.split("/")
        data = reader.fetch(_TRANSFER_REPO, {"owner": owner, "name": name})
        answer = issue_read._at(data, "data", "repository")  # noqa: SLF001
        if not isinstance(answer, dict) or (
            str(answer.get("nameWithOwner")).casefold() != repo
            or answer.get("owner") != {"__typename": "Organization"}
            or not isinstance(node_id := answer.get("id"), str)
            or not isinstance(visibility := answer.get("visibility"), str)
        ):
            msg = f"cannot confirm repository audience for {repo}"
            raise content.Refused(msg)
        metadata.append((node_id, visibility))
    (_, source_visibility), (node_id, visibility) = metadata
    if source_visibility != visibility or visibility not in {
        "PUBLIC",
        "PRIVATE",
        "INTERNAL",
    }:
        msg = "issue transfer requires compatible repository audiences"
        raise content.Refused(msg)
    if visibility != "PUBLIC":
        members = []
        for repo in repos:
            owner, name = repo.split("/")
            nodes = reader.pages(
                _TRANSFER_AUDIENCE, {"owner": owner, "name": name}, "repository", repo
            )
            members.append({str(node["id"]) for node in nodes})
        if reader.problems or members[0] != members[1]:
            msg = "cannot confirm matching repository audiences"
            raise content.Refused(msg)
    return node_id, visibility


def _transfer_values(reader: issue_read._GitHubReader, node: Json) -> Json:
    row = {"node_id": node["id"], "address": _transfer_address(node)}
    fields = reader.related(row, "issueFieldValues", issue_read._FIELD_VALUES)  # noqa: SLF001
    _, record = issue_read.split_issue_record(cast("str", node["body"]))
    identifiers = [
        field.get("text") for field in fields if field.get("field") == {"name": "ID"}
    ]
    if record and "ID" in record:
        identifiers.append(record["ID"])
    ids = {issue_read._uuid(value) for value in identifiers}  # noqa: SLF001
    if any(not field.get("field") for field in fields):
        reader.problems.append("restricted issue field")
    groups = {
        key: sorted(reader.related(row, field, shape, options=options), key=str)
        for key, (field, shape, options) in _TRANSFER_COLLECTIONS.items()
    }
    return {
        **{
            key: node[key]
            for key in ("title", "body", "state", "stateReason", "parent")
        },
        "id": next(iter(ids)) if len(ids) == 1 else None,
        "type": node["issueType"],
        "milestone": node["milestone"],
        "fields": sorted(fields, key=str),
        **groups,
    }


def _transfer_text(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in cast("Json", value).values():
            yield from _transfer_text(item)
    elif isinstance(value, list):
        for item in cast("list[object]", value):
            yield from _transfer_text(item)


def _prepare_transfer(
    reader: issue_read._GitHubReader, node: Json, repo: str, visibility: str
) -> dict[str, str]:
    values = _transfer_values(reader, node)
    comments = cast("list[Json]", values["comments"])
    row = {"node_id": node["id"], "address": _transfer_address(node)}
    titles = reader.related(
        row,
        "timelineItems",
        "... on RenamedTitleEvent { previousTitle currentTitle }",
        options=", itemTypes: [RENAMED_TITLE_EVENT]",
    )
    edits = [
        edit
        for node_id in [node["id"], *(comment["id"] for comment in comments)]
        for edit in reader.pages(
            "query($id: ID!, $cursor: String) { node(id: $id) { ... on Comment { "
            "page: userContentEdits(first: 100, after: $cursor) { nodes { diff } "
            "totalCount pageInfo { hasNextPage endCursor } } } } }",
            {"id": node_id},
            "node",
            "issue edit history",
        )
    ]
    if (
        reader.problems
        or not values["id"]
        or any(edit.get("diff") is None for edit in edits)
    ):
        msg = "cannot verify issue identity or read its complete history"
        raise content.Refused(msg)
    text = "\n".join(_transfer_text([values, titles, edits]))
    content.check_text(
        reader.api, text, "issue transfer history", visibility, repo=repo
    )
    digest = content.issue_journal.request_digest
    return {key: digest(key, {"value": value}) for key, value in values.items()}


def _send_transfer(node_id: str, destination_id: str) -> IssueRef | None:
    fields = {"query": _TRANSFER, "issue": node_id, "repository": destination_id}
    done = close.gh(
        ["api", "graphql", *(f"--raw-field={k}={v}" for k, v in fields.items())]
    )
    done.check_returncode()
    result: object = json.loads(done.stdout)
    return _transfer_address(issue_read._at(result, "data", "transferIssue", "issue"))  # noqa: SLF001


def _observe_transfer(
    reader: issue_read._GitHubReader, old: IssueRef, node_id: str
) -> IssueRef:
    result = reader.fetch(
        issue_read._NODE % ("", _TRANSFER_ADDRESS),  # noqa: SLF001
        {"id": node_id},
    )
    found = _transfer_address(issue_read._at(result, "data", "node"))  # noqa: SLF001
    if found is not None and found != old:
        return found
    with suppress(OSError, SubprocessError, ValueError):
        issue = reader.api.rest("GET", old.path)
        url = str(issue.get("repository_url", ""))
        repo = url.removeprefix("https://api.github.com/repos/").casefold()
        if ref := issue_read.qualified_ref(f"{repo}#{issue.get('number')}"):
            return ref
    return found or old


def _verify_transfer(
    reader: issue_read._GitHubReader,
    observed: IssueRef,
    repo: str,
    expected: dict[str, str | int],
) -> list[str]:
    if f"{observed.owner}/{observed.repo}" != repo:
        return ["address"]
    try:
        values = _transfer_values(reader, _transfer_node(reader, observed))
    except KeyError, RuntimeError, TypeError, ValueError:
        return ["readback unavailable"]
    if reader.problems:
        return ["readback incomplete"]
    digest = content.issue_journal.request_digest
    return [
        key
        for key, value in values.items()
        if expected[key] != digest(key, {"value": value})
    ]


def _run_transfer(ref: IssueRef, repo: str, *, dry_run: bool) -> int:
    source = f"{ref.owner}/{ref.repo}"
    if repo == source or not repo.startswith(f"{ref.owner}/"):
        msg = "choose a different repository in the same organization"
        raise content.Refused(msg)
    reader = issue_read._GitHubReader()  # noqa: SLF001
    receipt_data: Json = {"old_address": ref.issue_id, "destination": repo}
    if dry_run:
        node = _transfer_node(reader, ref)
        _, visibility = _transfer_destination(reader, source, repo)
        _prepare_transfer(reader, node, repo, visibility)
        capability = "supported" if node["state"] == "OPEN" else "unverified"
        print(
            json.dumps(receipt_data | {"status": "planned", "capability": capability})
        )
        return EXIT_OK

    journal = content.issue_journal.IssueJournal()
    request_id = f"transfer:{ref.issue_id}"
    receipt_data["request_id"] = request_id
    digest = content.issue_journal.request_digest("transfer", receipt_data)
    observed = None
    differences: list[str] = []
    prepared: tuple[dict[str, str], str, str] | None = None
    with journal.request(request_id), journal.lock_ids([ref.issue_id]):
        with journal.reservation(
            digest, ("prepare", "transfer", "verify"), ref.issue_id
        ) as receipt:
            if "prepare" in receipt.pending_steps:
                node = _transfer_node(reader, ref)
                if node["state"] != "OPEN":
                    msg = "closed issue transfer capability is unverified"
                    raise content.Refused(msg)
                destination_id, visibility = _transfer_destination(reader, source, repo)
                baseline = _prepare_transfer(reader, node, repo, visibility)
                prepared = baseline, str(node["id"]), destination_id
        if prepared is not None:
            baseline, node_id, destination_id = prepared
            receipt = journal.advance(
                receipt, "prepare", ref.issue_id, data=baseline | {"node_id": node_id}
            )
            with suppress(OSError, SubprocessError, ValueError):
                observed = _send_transfer(node_id, destination_id)
        if known := receipt.data.get("observed_address"):
            observed = issue_read.qualified_ref(str(known))
        if receipt.status == "pending":
            observed = observed or _observe_transfer(
                reader, ref, str(receipt.data["node_id"])
            )
            if observed != ref and "transfer" in receipt.pending_steps:
                receipt = journal.advance(
                    receipt,
                    "transfer",
                    ref.issue_id,
                    data={"observed_address": observed.issue_id},
                )
            differences = _verify_transfer(reader, observed, repo, receipt.data)
            if not differences:
                receipt = journal.advance(receipt, "verify", ref.issue_id)
    receipt_data.update(
        status=receipt.status,
        observed_address=(observed or ref).issue_id,
        differences=differences,
    )
    print(json.dumps(receipt_data))
    return EXIT_OK if receipt.status == "completed" else EXIT_UNAVAILABLE


def _run_move(args: argparse.Namespace) -> int:
    ref = issue_read.qualified_ref(args.id.casefold())
    if ref is None:
        msg = "expected a qualified address of the form owner/repo#N"
        raise _UsageError(msg)
    if args.repo is not None:
        return _run_transfer(
            ref, close.issue_repository(args.repo).casefold(), dry_run=args.dry_run
        )
    fields = issue_check.org_fields
    api = GhClient()
    api.configure(f"{ref.owner}/{ref.repo}", projects=True)
    if args.dry_run:
        result = fields.preview_org_fields(
            ref, {"Work status": args.status}, client=api
        )
    else:
        fields.set_work_field(ref, "Work status", args.status, fields, client=api)
        result = {"address": ref.issue_id, "status": args.status}
    print(json.dumps(result))
    return EXIT_OK


def _view_transfer(args: argparse.Namespace) -> int | None:
    ref = issue_read.qualified_ref(args.ref.casefold())
    if ref is None:
        return None
    root = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    root = Path(os.environ.get("TBHBDEV_ISSUE_JOURNAL") or root / "tbhb/issue-journal")
    if not root.is_dir():
        return None
    journal = content.issue_journal.IssueJournal(root=root)
    seen: set[str] = set()
    expected_id = None
    problems: list[str] = []
    while ref.issue_id not in seen:
        receipt = journal.receipt(f"transfer:{ref.issue_id}")
        if receipt is None:
            break
        observed = receipt.data.get("observed_address", ref.issue_id)
        if receipt.status != "completed":
            problems.append(f"transfer {receipt.request_id} pending at {observed}")
            break
        next_ref = issue_read.qualified_ref(str(observed))
        if next_ref is None:
            msg = f"invalid transfer receipt for {ref.issue_id}"
            raise ValueError(msg)
        seen.add(ref.issue_id)
        ref = next_ref
        expected_id = expected_id or receipt.data["id"]
    if not seen and not problems:
        return None
    rows: list[Json] = []
    sections = args.include or []
    if not problems:
        rows, problems = issue_read._read_github_issues([], ref, sections, {})  # noqa: SLF001
        if (
            rows
            and content.issue_journal.request_digest("id", {"value": rows[0]["id"]})
            != expected_id
        ):
            rows = []
            problems.append(f"transferred issue identity differs at {ref.issue_id}")
    if args.json:
        result = {"schema_version": 1, "complete": not problems, "problems": problems}
        print(json.dumps(result | {"issue": next(iter(rows), None)}))
    else:
        issue_read._print_rows(rows, sections, problems)  # noqa: SLF001
    return EXIT_UNAVAILABLE if problems else EXIT_OK


def _run_new(argv: list[str], prog: str) -> int:
    args = argparse.Namespace()
    try:
        parser = _build_new_parser(prog)
        args = parser.parse_args(argv)
        if args.verb == "update" and args.title is None and args.state is None:
            parser.error("update needs --title or --state")
        if args.verb == "move":
            return _run_move(args)
        if args.verb == "view" and (status := _view_transfer(args)) is not None:
            return status
        if (status := issue_read.run_if_requested(args)) is not None:
            return status
        store_path = Path(os.environ.get("TBHBDEV_ISSUE_STORE", ".tbhbdev/issues.json"))
        write = _run_comment if args.verb == "comment" else _run_write
        run = _run_read if args.verb in READ_VERBS else write
        output = run(args, store_path)
    except (_UsageError, argparse.ArgumentTypeError, content.Refused) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return EXIT_REFUSED if isinstance(exc, content.Refused) else EXIT_USAGE
    except (
        KeyError,
        OSError,
        RuntimeError,
        TypeError,
        ValueError,
        SubprocessError,
    ) as exc:
        request = getattr(args, "request_id", None)
        suffix = f" (request ID {request})" if request else ""
        print(f"{prog}: {exc}{suffix}", file=sys.stderr)
        return EXIT_UNAVAILABLE
    print(output)
    return EXIT_OK


def _run_staged(argv: list[str], prog: str) -> int:
    parser = argparse.ArgumentParser(
        prog=prog, description="Work with issue drafts, issues, and IDs."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    lint = commands.add_parser("lint", help="Lint a draft or an issue.")
    lint.add_argument(
        "source", help="A draft file, - for standard input, or owner/repo#N."
    )
    lint.add_argument("--type", choices=sorted(content_vet.WORK_VARIANTS))
    lint.add_argument("--schemas", type=Path, default=content_vet.SCHEMAS)
    check = commands.add_parser("check", help="Check a live GitHub issue.")
    check.add_argument("source", help="owner/repo#N.")
    check.add_argument("--json", action="store_true")
    check.add_argument("--set-readiness", action="store_true")
    check.add_argument("--schemas", type=Path, default=content_vet.SCHEMAS)
    stage = commands.add_parser("import", help="Check staged issue blocks.")
    stage.add_argument("file", type=Path)
    stage.add_argument("--check", action="store_true", required=True)
    ids = commands.add_parser("ids", help="Audit the shared ID namespace.")
    ids_subcommands = ids.add_subparsers(required=True)
    audit = ids_subcommands.add_parser(
        "check",
        help="Report IDs and resolve aliases without writing anything.",
        description="Audit a JSON inventory of all issues, decisions, and memories.",
    )
    audit.add_argument(
        "file",
        type=Path,
        help="Inventory with entries (name, id, aliases) and an optional id_map.",
    )
    relations = commands.add_parser(
        "relations-audit", help="Audit issue relations on a snapshot."
    )
    relations.add_argument("file", type=Path)
    args = parser.parse_args(argv)
    if args.command == "relations-audit":
        return issue_relations.audit(args.file, prog)
    if args.command == "lint":
        return _lint(args, prog)
    if args.command == "check":
        return issue_check.run(
            args.source,
            json_output=args.json,
            schemas=args.schemas,
            set_readiness=args.set_readiness,
        )
    if args.command == "ids":
        try:
            inventory = issue_ids.object_(
                json.loads(args.file.read_text(encoding="utf-8")), "inventory"
            )
            entries = issue_ids.array(inventory.get("entries"), "entries")
            return issue_ids.check_ids(
                [issue_ids.object_(entry, "entry") for entry in entries],
                issue_ids.object_(inventory.get("id_map", {}), "id_map"),
            )
        except (OSError, TypeError, ValueError) as exc:
            print(f"{prog}: cannot read ID inventory: {exc}", file=sys.stderr)
            return 2
    return _run_import(args.file, prog)


def _run_import(file: Path, prog: str) -> int:
    try:
        blocks, findings = issue_import.read(file.read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as exc:
        print(f"{prog}: cannot read issue blocks: {exc}", file=sys.stderr)
        return 2
    findings.extend(issue_import.check(blocks))
    notes = [b.legacy for b in blocks.values() if b.legacy]
    report: dict[str, object] = {}
    if notes and not findings:
        try:
            report = issue_status.report(len(blocks), notes)
        except issue_status.UnmappedStatusError as exc:
            findings.append(issue_import.Finding(exc.note_id, str(exc)))
    for finding in findings:
        print(f"Refused {finding}", file=sys.stderr)
    for block in blocks.values():
        if issue_import.title_warning(block):
            print(f"Warning {block.id}: title shape", file=sys.stderr)
    if findings:
        return 1
    if report:
        print(json.dumps(report, indent=2))
    else:
        print(f"Checked {len(blocks)} issue blocks.")
    return 0


def _read(source: str) -> tuple[str, str | None]:
    """Return the text to lint and the type the source names, if any."""
    if source == "-":
        return sys.stdin.read(), None
    if (ref := issue_read.qualified_ref(source)) is None:
        return Path(source).read_text(encoding="utf-8"), None
    issue = GhClient().rest("GET", ref.path)
    text = f"# {issue['title']}\n\n{issue.get('body') or ''}"
    return text, issue_check.issue_type_name(issue)


def _lint(args: argparse.Namespace, prog: str) -> int:
    try:
        text, named = _read(args.source)
    except (OSError, UnicodeError, subprocess.CalledProcessError, ValueError) as exc:
        print(f"{prog}: cannot read the issue text: {exc}", file=sys.stderr)
        return 2
    kind = (args.type or named or "").casefold()
    if kind not in content_vet.WORK_VARIANTS:
        print(f"{prog}: give --type for this source", file=sys.stderr)
        return 2
    schemas: Path = args.schemas
    result = issue_check.lint_draft(text, kind, schemas)
    pinned = schemas == content_vet.SCHEMAS
    version = f"version {content_vet.SCHEMA_VERSION}" if pinned else schemas
    print(f"schema: {version}")
    for severity, findings in (
        ("error", result.refusals),
        ("warning", result.warnings),
    ):
        for finding in findings:
            section = content_vet.section(finding)
            print(f"{severity} {finding.code} [{section}] {finding.message}")
    print(f"{len(result.refusals)} errors, {len(result.warnings)} warnings.")
    return 1 if result.refusals else 0


def main(argv: list[str], prog: str) -> int:
    """Dispatch issue commands to their implementations."""
    verb = argv[:1]
    if verb in (["import"], ["ids"], ["lint"], ["check"], ["relations-audit"]):
        return _run_staged(argv, prog)
    if verb and verb[0] in NEW_VERBS:
        return _run_new(argv, prog)
    return close.main(["issue", *argv], prog=prog)
