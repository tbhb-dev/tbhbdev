"""Create and verify typed GitHub issues from the CLI."""

import argparse
import json
import os
import re
import subprocess  # nosec B404
import sys
from contextlib import nullcontext
from typing import TYPE_CHECKING, Literal, cast
from uuid import UUID, uuid7

from tbhbdev import issue_check
from tbhbdev.content import issues as content
from tbhbdev.content import org_fields, task_parent
from tbhbdev.content.issue import native_status
from tbhbdev.content.issue_client import GitHubClient, IssueRef, visibility
from tbhbdev.content.issues import (
    _REQUESTS_APP_TYPES,
    _outgoing_body,
    issue_create,
    issue_journal,
)
from tbhbdev.pull_request import close, relationship
from tbhbdev.support.gh_command import GHCommandError
lazy from tbhbdev.support.json import Json

if TYPE_CHECKING:
    from collections.abc import Mapping

_PUBLIC_REPO = "tbhb-dev/tbhbdev"
_SEPARATE_TYPES = _REQUESTS_APP_TYPES | {"Incident", "Problem"}
_BACKLOG_READINESS = ("Draft", "Needs info", "Parked")
_BACKLOG = "Backlog"
_STARTED = ("Todo", "In progress", "In review")
_RECOVERY_MARKER = re.compile(r"<!-- tbhbdev-issue:[0-9a-f]{32} -->")
_WORK_QUERY = (
    "query($owner: String!) { organization(login: $owner) { projectsV2(first: 20, "
    'query: "Work") { nodes { id title fields(first: 50) { nodes { ... on '
    "ProjectV2SingleSelectField { id name options { id name } } } } } } } }"
)
_WORK_ITEMS_QUERY = (
    "query($issue: ID!) { node(id: $issue) { ... on Issue { projectItems(first: 20) "
    "{ nodes { project { id } } } } } }"
)


def _verify_created_issue(current: Json, payload: Json, marker: str) -> None:
    labels = current.get("labels")
    names = (
        [
            label.get("name") if isinstance(label, dict) else None
            for label in cast("list[object]", labels)
        ]
        if isinstance(labels, list)
        else None
    )
    body = current.get("body")
    markdown, _, footer = (
        body.rpartition("\n\n") if isinstance(body, str) else ("", "", "")
    )
    checks = {
        "title": current.get("title") == payload["title"],
        "type": issue_check.issue_type_name(current) == payload["type"],
        "labels": names is not None
        and all(isinstance(name, str) for name in names)
        and set(names) == set(cast("list[str]", payload["labels"])),
        "UUID": isinstance(body, str) and marker in body.splitlines(),
        "body": body == payload["body"]
        or (
            markdown == payload["body"]
            and _RECOVERY_MARKER.fullmatch(footer) is not None
        ),
    }
    if mismatch := ", ".join(field for field, matches in checks.items() if not matches):
        msg = f"GitHub issue verification failed for {mismatch}"
        raise content.Refused(msg)


def _work_target(
    api: GitHubClient, repo: str, status: str
) -> tuple[str, dict[str, Json]]:
    """Find the Work project and its matching Status option."""
    owner = repo.partition("/")[0]
    data = cast("Json", api.graphql(_WORK_QUERY, {"owner": owner})["data"])
    found = cast("Json", cast("Json", data["organization"])["projectsV2"])
    project = next(
        (n for n in cast("list[Json]", found["nodes"]) if n["title"] == "Work"), None
    )
    if project is None:
        msg = f"{owner} has no Work project"
        raise content.Refused(msg)
    for field in cast("list[Json]", cast("Json", project["fields"])["nodes"]):
        if field.get("name") == "Status":
            for option in cast("list[Json]", field.get("options") or []):
                if option["name"] == status:
                    value: Json = {"singleSelectOptionId": option["id"]}
                    return cast("str", project["id"]), {cast("str", field["id"]): value}
    msg = f"the Work project has no Status option {status}"
    raise content.Refused(msg)


def _verify_fields(
    api: GitHubClient,
    ref: IssueRef,
    expected: dict[str, str],
    work: tuple[str, object],
) -> None:
    stored = org_fields.read_org_fields(ref, client=api)
    project, issue = work
    response = api.graphql(_WORK_ITEMS_QUERY, {"issue": issue})
    node = cast("Json", cast("Json", response["data"])["node"])
    items = cast("list[Json]", cast("Json", node["projectItems"])["nodes"])
    # The status is not compared: the operator may have advanced it since the write.
    if not any(cast("Json", item["project"])["id"] == project for item in items):
        msg = "GitHub issue read-back failed for Work project item"
        raise content.Refused(msg)
    if mismatch := ", ".join(
        key
        for key, value in expected.items()
        if stored.get(key) != org_fields.OrgFieldValue(value)
    ):
        msg = f"GitHub issue read-back failed for {mismatch}"
        raise content.Refused(msg)


def _finish(receipt: Json | None, step: str) -> None:
    if receipt is not None:
        cast("list[str]", receipt["pending_steps"]).remove(step)
        cast("list[str]", receipt["completed_steps"]).append(step)


def _org_values(
    args: argparse.Namespace, request_id: str
) -> tuple[dict[str, str], str]:
    status = args.status or _BACKLOG
    work_status = _BACKLOG if status in _BACKLOG_READINESS else status
    # A started Work status is a Ready row; GitHub refuses it with other Readiness.
    readiness = status if status in _BACKLOG_READINESS else "Draft"
    values = {
        "Readiness": "Ready" if status in _STARTED else readiness,
        "Priority": "Low",
        **dict(args.field),
        "ID": request_id,
    }
    return values, work_status


def _payload(args: argparse.Namespace, marker: str | None) -> Json:
    body = args.body_file.read_text(encoding="utf-8", newline="")
    close.validate_issue(args, body)
    body = _outgoing_body(body)
    if marker is not None:
        body = f"{body}\n\n{marker}"
    return {
        "title": args.title,
        "body": body,
        "type": args.type,
        "labels": args.label,
    }


def _link_created_issue(
    refs: tuple[IssueRef, IssueRef],
    kind: Literal["parent", "blocker"],
    context: tuple[GitHubClient, str, issue_journal.IssueJournal | None],
    receipt: Json | None,
    *,
    legacy_candidate: bool = True,
) -> None:
    api, caller, journal = context
    request_id = receipt["request_id"] if receipt is not None else None
    link = content.link_sub_issue if kind == "parent" else content.link_dependency
    key = f"{request_id}:{kind}:{refs[1].issue_id}"
    legacy = f"{request_id}:{kind}"
    # Earlier CLIs kept one link of each kind (the last --blocked-by value) and
    # journaled it under the bare key. Resume that receipt for that link instead
    # of stranding its steps.
    if legacy_candidate and journal is not None and journal.receipt(legacy) is not None:
        key = legacy
    with journal.request(key) if journal else nullcontext():
        link(*refs, client=api if journal else None, caller=caller)


def _set_native_status(
    issue: tuple[IssueRef, str, str],
    context: tuple[GitHubClient, str, issue_journal.IssueJournal | None],
    receipt: Json | None,
) -> None:
    ref, node_id, status = issue
    api, _, journal = context
    # Managed creates with a Work project always carry a journal and a receipt.
    request_id = cast("Json", receipt)["request_id"]
    # Journal the write so a retry keeps a status the operator set after it.
    scope = cast("issue_journal.IssueJournal", journal).request(f"{request_id}:status")
    write = issue_journal.write_request(
        (ref,), "set_status", {"status": status}, ("set_status",), lambda _: None
    )
    with scope, write as state:
        journal_state, entry = cast(
            "tuple[issue_journal.IssueJournal, issue_journal.IssueReceipt]", state
        )
        if not entry.pending_steps:
            return
        status_id = native_status.status_option_id(api, ref.owner, status)
        native_status.set_status(api, node_id, status_id)
        journal_state.advance(entry, "set_status", ref.issue_id)


def _preview(
    payload: Json,
    parent: IssueRef | None,
    values: dict[str, str],
    work: tuple[str | None, Mapping[str, Json] | None, str],
    receipt: Json | None,
) -> None:
    project, fields, status = work
    plan = dict(payload)
    if parent is not None:
        plan["parent"] = parent.issue_id
    if project is not None:
        plan.update(
            org_fields=values,
            status=status,
            work=issue_journal.project_preview(
                project, "<created-issue-node-id>", fields
            ),
        )
    if receipt is None:
        print(json.dumps(plan))
    else:
        receipt["preview"] = plan


def _verify_and_print(
    api: GitHubClient,
    ref: IssueRef,
    payload: Json,
    receipt: Json | None,
    *,
    as_json: bool,
) -> Json:
    current: Json = {}
    if receipt is not None:
        receipt["issue_id"] = ref.issue_id
        _finish(receipt, "create_issue")
        _finish(receipt, "add_to_work")
        current = api.rest("GET", ref.path)
        marker = f"<!-- tbhbdev-issue-id:{receipt['request_id']} -->"
        _verify_created_issue(current, payload, marker)
        _finish(receipt, "verify_issue")
    if not as_json:
        print(f"https://github.com/{ref.owner}/{ref.repo}/issues/{ref.number}")
        print(ref.number, flush=True)
    return current


def _check_payload(
    api: GitHubClient, args: argparse.Namespace, payload: Json, request_id: str | None
) -> tuple[IssueRef | None, dict[str, str], str]:
    repo = args.repo
    visibility_name = visibility(api, repo)
    for text, what in (
        (args.title, "issue title"),
        (cast("str", payload["body"]), "issue body"),
        (args.type, "issue type"),
        *((label, "issue label") for label in args.label),
    ):
        content.check_text(api, text, what, visibility_name, repo=repo)
    parent = relationship.issue_ref(args.parent, repo) if args.parent else None
    if parent is not None and args.type == "Task":
        task_parent.check_task_parent(parent, client=api)
    values, status = (
        _org_values(args, request_id) if request_id is not None else ({}, _BACKLOG)
    )
    for text in values.values():
        content.check_text(api, text, "issue field", visibility_name, repo=repo)
    return parent, values, status


def _link_blockers(
    ref: IssueRef,
    args: argparse.Namespace,
    context: tuple[GitHubClient, str, issue_journal.IssueJournal | None],
    receipt: Json | None,
) -> None:
    journal = context[2]
    request_id = receipt["request_id"] if receipt is not None else None
    blockers = [relationship.issue_ref(raw, args.repo) for raw in args.blocked_by]
    legacy = f"{request_id}:blocker"
    # The issue admits one pending journal request at a time, so an old receipt
    # for the last blocker must finish before any other blocker is written.
    legacy_first = (
        journal is not None and journal.receipt(legacy) is not None and bool(blockers)
    )
    if legacy_first:
        blockers.insert(0, blockers.pop())
    for index, blocker in enumerate(blockers):
        _link_created_issue(
            (ref, blocker),
            "blocker",
            context,
            receipt,
            legacy_candidate=legacy_first and index == 0,
        )
    if args.blocked_by:
        _finish(receipt, "link_blocker")


def _create_on_github(args: argparse.Namespace, receipt: Json | None) -> None:
    caller = "tbhbdev issue create"
    if args.reason is not None:
        caller += f": {args.reason}"
    request_id = cast("str", receipt["request_id"]) if receipt is not None else None
    marker = f"<!-- tbhbdev-issue-id:{request_id} -->" if request_id else None
    payload = _payload(args, marker)
    api = GitHubClient()
    repo = args.repo
    app = "requests" if args.type in _REQUESTS_APP_TYPES else "issues"
    api.configure(repo, projects=receipt is not None, app=app)
    parent, values, status = _check_payload(api, args, payload, request_id)
    project, work_fields = _work_target(api, repo, status) if values else (None, None)
    if args.dry_run:
        _preview(
            payload,
            parent,
            values,
            (project, work_fields, status),
            receipt if args.json else None,
        )
        return

    journal = issue_journal.IssueJournal() if request_id is not None else None
    with journal.request(cast("str", request_id)) if journal else nullcontext():
        ref = issue_create.create_issue(
            (api, repo, payload, caller), (project, work_fields)
        )
    current = _verify_and_print(api, ref, payload, receipt, as_json=args.json)
    link_context = (api, caller, journal)
    if parent is not None:
        _link_created_issue((parent, ref), "parent", link_context, receipt)
        _finish(receipt, "link_parent")
    # A pending blocker receipt from an earlier CLI holds the issue, so it must
    # finish before the status write can reserve its own request.
    blockers_first = _legacy_blocker_pending(journal, request_id)
    if blockers_first:
        _link_blockers(ref, args, link_context, receipt)
    if project is not None:
        written = _write_work_fields(
            (ref, values, status),
            (api, caller, journal),
            receipt,
            cast("str", current["node_id"]),
        )
        _finish(receipt, "set_fields")
        _verify_fields(api, ref, written, (project, current["node_id"]))
        _finish(receipt, "read_back")
    if not blockers_first:
        _link_blockers(ref, args, link_context, receipt)


def _legacy_blocker_pending(
    journal: issue_journal.IssueJournal | None, request_id: str | None
) -> bool:
    if journal is None:
        return False
    legacy = journal.receipt(f"{request_id}:blocker")
    return legacy is not None and bool(legacy.pending_steps)


def _write_work_fields(
    issue: tuple[IssueRef, dict[str, str], str],
    context: tuple[GitHubClient, str, issue_journal.IssueJournal | None],
    receipt: Json | None,
    node_id: str,
) -> dict[str, str]:
    ref, values, status = issue
    api, caller, journal = context
    done = cast("issue_journal.IssueJournal", journal).receipt(
        f"{cast('Json', receipt)['request_id']}:status"
    )
    # The fields precede the status write, so a completed status receipt means a
    # retry must not restore the initial Readiness over the operator's change,
    # and only the ID is still expected to match.
    rewrite = done is None or bool(done.pending_steps)
    if rewrite:
        org_fields.set_org_fields(ref, values, client=api, caller=caller)
    _set_native_status((ref, node_id, status), context, receipt)
    return values if rewrite else {"ID": values["ID"]}


def _field(raw: str) -> tuple[str, str]:
    name, sep, text = raw.partition("=")
    if not sep or not name.strip():
        msg = f"expected NAME=VALUE, got {raw!r}"
        raise argparse.ArgumentTypeError(msg)
    return name, text


def _new_receipt(args: argparse.Namespace, request_id: UUID) -> Json:
    pending = ["create_issue", "add_to_work", "verify_issue"]
    if args.parent is not None:
        pending.append("link_parent")
    pending.extend(("set_fields", "read_back"))
    if args.blocked_by:
        pending.append("link_blocker")
    return {
        "request_id": str(request_id),
        "id": str(request_id),
        "issue_id": None,
        "completed_steps": [],
        "pending_steps": pending,
    }


def main(argv: list[str], prog: str, *, env: Mapping[str, str] | None = None) -> int:
    """Parse the issue creation command and send its writes to GitHub."""
    parser = argparse.ArgumentParser(prog=f"{prog} create")
    close.add_creation_arguments(parser)
    parser.add_argument(
        "--request-id", type=UUID, help="UUID to reserve before writing."
    )
    parser.add_argument("--json", action="store_true", help="Print the issue receipt.")
    parser.add_argument(
        "--status",
        type=close.non_blank,
        help="Work project Status (default: Backlog) and Work status where available.",
    )
    parser.add_argument(
        "--field",
        action="append",
        type=_field,
        default=[],
        metavar="NAME=VALUE",
        help="Organization field to set; repeat for more.",
    )
    args = parser.parse_args(argv)
    repo: str = args.repo
    public = repo.casefold() == _PUBLIC_REPO
    extended = any((args.request_id, args.json, args.status, args.field))
    managed = repo.partition("/")[0].casefold() == "tbhb-dev"
    if extended and not managed:
        parser.error(
            "--request-id, --json, --status and --field require --repo in tbhb-dev"
        )
    if not public:
        close.trailer(os.environ if env is None else env)
    args.repo = _PUBLIC_REPO if public else repo
    request_id = args.request_id or uuid7()
    if request_id.version not in (4, 7):
        parser.error("--request-id must be a UUID v4 or v7")
    work = managed and (public or extended or args.type not in _SEPARATE_TYPES)
    receipt = _new_receipt(args, request_id) if work else None
    return _run(args, receipt)


def _run(args: argparse.Namespace, receipt: Json | None) -> int:
    try:
        if receipt is not None and args.type in _SEPARATE_TYPES:
            msg = f"{args.type} issues use a separate app"
            raise content.Refused(msg)
        _create_on_github(args, receipt)
    except GHCommandError as exc:
        print(f"GitHub is unreachable or refused the request: {exc}", file=sys.stderr)
        print(exc.stderr, end="", file=sys.stderr)
        return exc.returncode
    except subprocess.CalledProcessError as exc:
        print(exc.stderr, end="", file=sys.stderr)
        return exc.returncode
    except (
        OSError,
        RuntimeError,
        TypeError,
        ValueError,
        subprocess.SubprocessError,
    ) as exc:
        print(exc, file=sys.stderr)
        return 1
    finally:
        if args.json and receipt is not None:
            receipt["status"] = "pending" if receipt["pending_steps"] else "completed"
            print(json.dumps(receipt))
    return 0
