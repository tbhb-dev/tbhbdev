"""Create and verify typed GitHub issues from the CLI."""

import argparse
import json
import os
import re
import subprocess  # nosec B404
import sys
from contextlib import nullcontext
from typing import TYPE_CHECKING, Literal, cast
from urllib.parse import urlparse
from uuid import UUID, uuid7

from tbhbdev import issue_check
from tbhbdev.content import issues as content
from tbhbdev.content import org_fields, task_parent
from tbhbdev.content.issue import native_status, transitions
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
_RECOVERY_MARKER = re.compile(r"<!-- tbhbdev-issue:[0-9a-f]{32} -->")
_WORK_QUERY = (
    "query($owner: String!) { organization(login: $owner) { projectsV2(first: 20, "
    'query: "Work") { nodes { id title } } } }'
)
_NATIVE_STATUS_STEP = "set_native_status"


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


def _work_project(api: GitHubClient, repo: str) -> str:
    """Find the Work project for the new issue."""
    owner = repo.partition("/")[0]
    data = cast("Json", api.graphql(_WORK_QUERY, {"owner": owner})["data"])
    found = cast("Json", cast("Json", data["organization"])["projectsV2"])
    project = next(
        (n for n in cast("list[Json]", found["nodes"]) if n["title"] == "Work"), None
    )
    if project is None:
        msg = f"{owner} has no Work project"
        raise content.Refused(msg)
    return cast("str", project["id"])


def _write_created_fields(
    target: tuple[IssueRef, str],
    values: dict[str, str],
    selection: tuple[str, str] | None,
    context: tuple[GitHubClient, str, issue_journal.IssueJournal],
    receipt: Json,
) -> None:
    ref, node_id = target
    api, caller, journal = context
    org_fields.set_org_fields(ref, values, client=api, caller=caller)
    _finish(receipt, "set_fields")
    stored = org_fields.read_org_fields(ref, client=api)
    if mismatch := ", ".join(
        key
        for key, value in values.items()
        if stored.get(key) != org_fields.OrgFieldValue(value)
    ):
        msg = f"GitHub issue read-back failed for {mismatch}"
        raise content.Refused(msg)
    _finish(receipt, "read_back")
    if selection is None:
        return
    status, status_id = selection
    key = f"{receipt['request_id']}:native-status"
    with journal.request(key), journal.lock_ids([f"request:{key}", ref.issue_id]):
        resuming = journal.receipt(key) is not None
        saved = journal.reserve(
            issue_journal.request_digest(
                _NATIVE_STATUS_STEP, {"issue": ref.issue_id, "status": status}
            ),
            (_NATIVE_STATUS_STEP,),
            ref.issue_id,
        )
        if saved.pending_steps:
            current = native_status.read_status(api, ref) if resuming else None
            if current != status:
                native_status.apply_status(
                    api,
                    ref,
                    node_id,
                    native_status.StatusWrite(status_id, current),
                    (status, caller),
                )
            journal.advance(saved, _NATIVE_STATUS_STEP, ref.issue_id)
    _finish(receipt, _NATIVE_STATUS_STEP)


def _finish(receipt: Json | None, step: str) -> None:
    if receipt is not None:
        cast("list[str]", receipt["pending_steps"]).remove(step)
        cast("list[str]", receipt["completed_steps"]).append(step)


def default_priority(specs: dict[str, Json]) -> str:
    """Return Low, or the last listed Priority option when the org lacks Low."""
    options = [
        cast("str", option["name"])
        for option in cast("list[Json]", specs.get("Priority", {}).get("options", []))
    ]
    return "Low" if "Low" in options or not options else options[-1]


def _org_values(
    api: GitHubClient, args: argparse.Namespace, request_id: str
) -> dict[str, str]:
    specs = org_fields.org_field_specs(api, args.repo.partition("/")[0])
    return {
        "Readiness": "Ready" if args.status not in (None, "Backlog") else "Draft",
        "Priority": default_priority(specs),
        **dict(args.field),
        "ID": request_id,
    }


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


def _has_parent(current: Json, parent: IssueRef) -> bool:
    parent_url = current.get("parent_issue_url")
    return (
        isinstance(parent_url, str)
        and urlparse(parent_url).path.casefold() == parent.path.casefold()
    )


def _complete_parent_link(
    parent: IssueRef,
    ref: IssueRef,
    journal: issue_journal.IssueJournal,
    receipt: Json,
) -> None:
    request_id = receipt["request_id"]
    legacy = f"{request_id}:parent"
    key = (
        legacy
        if journal.receipt(legacy) is not None
        else f"{request_id}:parent:{ref.issue_id}"
    )
    with journal.lock_ids([f"request:{key}", parent.issue_id, ref.issue_id]):
        existing = journal.receipt(key)
        if existing is None or not existing.pending_steps:
            return
        for step in existing.pending_steps:
            existing = journal.advance(existing, step, parent.issue_id)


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
    with journal.request(key, release_rejected=True) if journal else nullcontext():
        link(*refs, client=api if journal else None, caller=caller)


def _preview(
    payload: Json,
    parent: IssueRef | None,
    values: dict[str, str],
    destination: tuple[str | None, str | None],
    receipt: Json | None,
) -> None:
    project, status = destination
    plan = dict(payload)
    if parent is not None:
        plan["parent"] = parent.issue_id
    if project is not None:
        plan["org_fields"] = values
        plan["work"] = issue_journal.project_preview(
            project, "<created-issue-node-id>", None
        )
    if status is not None:
        plan["status"] = status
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
) -> tuple[IssueRef | None, dict[str, str], tuple[str, str] | None]:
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
    values = _org_values(api, args, request_id) if request_id is not None else {}
    for text in values.values():
        content.check_text(api, text, "issue field", visibility_name, repo=repo)
    status: str | None = args.status
    if status is None:
        return parent, values, None
    if status != "Backlog":
        transitions.check_entry_gates(values, args.type, status)
    owner = repo.partition("/")[0]
    return parent, values, (status, native_status.status_option_id(api, owner, status))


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
    parent, values, selection = _check_payload(api, args, payload, request_id)
    project = _work_project(api, repo) if values else None
    if args.dry_run:
        _preview(
            payload,
            parent,
            values,
            (project, args.status),
            receipt if args.json else None,
        )
        return

    journal = issue_journal.IssueJournal() if request_id is not None else None
    with journal.request(cast("str", request_id)) if journal else nullcontext():
        ref = issue_create.create_issue((api, repo, payload, caller), (project, None))
    current = _verify_and_print(api, ref, payload, receipt, as_json=args.json)
    link_context = (api, caller, journal)
    if parent is not None:
        if _has_parent(current, parent):
            if journal is not None and receipt is not None:
                _complete_parent_link(parent, ref, journal, receipt)
        else:
            _link_created_issue((parent, ref), "parent", link_context, receipt)
        _finish(receipt, "link_parent")
    if journal is not None and receipt is not None:
        _write_created_fields(
            (ref, cast("str", current["node_id"])),
            values,
            selection,
            (api, caller, journal),
            receipt,
        )
    _link_blockers(ref, args, link_context, receipt)


def _field(raw: str) -> tuple[str, str]:
    name, sep, text = raw.partition("=")
    if not sep or not name.strip():
        msg = f"expected NAME=VALUE, got {raw!r}"
        raise argparse.ArgumentTypeError(msg)
    if name.strip().casefold() == "work status":
        msg = "use --status to set the native issue status"
        raise argparse.ArgumentTypeError(msg)
    return name, text


def _new_receipt(args: argparse.Namespace, request_id: UUID) -> Json:
    pending = ["create_issue", "add_to_work", "verify_issue"]
    if args.parent is not None:
        pending.append("link_parent")
    pending.extend(("set_fields", "read_back"))
    if args.status is not None:
        pending.append(_NATIVE_STATUS_STEP)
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
        choices=transitions.OPEN_WORK_STATUSES,
        help="Native GitHub issue status to set and verify.",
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
