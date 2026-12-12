"""Create and verify typed GitHub issues from the CLI."""

import argparse
import json
import os
import subprocess  # nosec B404
import sys
from typing import cast
from uuid import UUID, uuid7

from tbhbdev import issue_check
from tbhbdev.content import issues as content
from tbhbdev.content import org_fields, task_parent
from tbhbdev.content.issue_client import Client, GitHubClient, IssueRef, visibility
from tbhbdev.content.issues import _outgoing_body, issue_create, issue_journal
from tbhbdev.pull_request import close, issue_work
lazy from tbhbdev.support.json import Json

_PUBLIC_REPO = "tbhb-dev/tbhbdev"


def _verify_created_issue(
    api: Client,
    ref: IssueRef,
    payload: Json,
    marker: str,
    expected: tuple[str, str, str],
) -> None:
    request_id, work_id, status = expected
    current = api.rest("GET", ref.path)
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
    checks = {
        "title": current.get("title") == payload["title"],
        "type": issue_check.issue_type_name(current) == payload["type"],
        "labels": names is not None
        and all(isinstance(name, str) for name in names)
        and set(names) == set(cast("list[str]", payload["labels"])),
        "UUID": isinstance(body, str) and marker in body.splitlines(),
        **issue_work.verify_org_id_and_status(api, ref, request_id, work_id, status),
    }
    if mismatch := ", ".join(field for field, matches in checks.items() if not matches):
        msg = f"GitHub issue verification failed for {mismatch}"
        raise content.Refused(msg)


def _set_org_fields(
    ref: IssueRef,
    values: dict[str, str | float],
    *,
    api: Client,
    caller: str,
) -> None:
    inputs: Json = dict(values)
    with issue_journal.write_request(
        (ref,), "set_org_fields", inputs, ("set_org_fields",), lambda _pending: None
    ) as state:
        journal, receipt = state or (None, None)
        if receipt is not None and not receipt.pending_steps:
            return
        org_fields.set_org_fields(ref, values, client=api, caller=caller)
        if journal is not None and receipt is not None:
            journal.advance(receipt, "set_org_fields", ref.issue_id)


def _scan_issue_inputs(api: Client, args: argparse.Namespace, body: str) -> None:
    visibility_name = visibility(api, _PUBLIC_REPO)
    for text, what in (
        (args.title, "issue title"),
        (body, "issue body"),
        (args.type, "issue type"),
        *((label, "issue label") for label in args.label),
    ):
        content.check_text(api, text, what, visibility_name, repo=_PUBLIC_REPO)


def _link_relations(
    args: argparse.Namespace,
    ref: IssueRef,
    journal: issue_journal.IssueJournal,
    context: tuple[Client, str, str],
    finish: object,
) -> None:
    api, caller, request_id = context
    done = cast("list[str]", finish)
    if args.parent is not None:
        parent = close.issue_ref(args.parent, _PUBLIC_REPO)
        with journal.request(f"{request_id}:parent"):
            content.link_sub_issue(parent, ref, client=api, caller=caller)
        done.append("link_parent")
    if args.blocked_by is not None:
        blocker = close.issue_ref(args.blocked_by, _PUBLIC_REPO)
        with journal.request(f"{request_id}:blocker"):
            content.link_dependency(ref, blocker, client=api, caller=caller)
        done.append("link_blocker")


def _create_on_github(args: argparse.Namespace, receipt: Json) -> None:
    caller = "tbhbdev issue create"
    if args.reason is not None:
        caller += f": {args.reason}"
    body = args.body_file.read_text(encoding="utf-8")
    close.validate_issue(args, body)
    marker = f"<!-- tbhbdev-issue-id:{receipt['request_id']} -->"
    body = f"{_outgoing_body(body).rstrip('\r\n')}\n\n{marker}"
    payload: Json = {
        "title": args.title,
        "body": body,
        "type": args.type,
        "labels": args.label,
    }
    api = GitHubClient()
    if hasattr(api, "configure"):
        api.configure(_PUBLIC_REPO, projects=True, app="issues")
    _scan_issue_inputs(api, args, body)
    parent = close.issue_ref(args.parent, _PUBLIC_REPO) if args.parent else None
    if parent is not None and args.type == "Task":
        task_parent.check_task_parent(parent, client=api)
    request_id = cast("str", receipt["request_id"])
    work_id, project_fields, org_values = issue_work.plan_issue_writes(
        api, _PUBLIC_REPO, request_id, args.status
    )
    if args.dry_run:
        preview: Json = {
            **payload,
            "org_fields": org_values,
            "work": issue_journal.project_preview(
                work_id, "<created-issue-node-id>", project_fields
            ),
        }
        if args.json:
            receipt["preview"] = preview
        else:
            print(json.dumps(preview))
        return

    pending = cast("list[str]", receipt["pending_steps"])
    completed = cast("list[str]", receipt["completed_steps"])

    def finish(step: str) -> None:
        pending.remove(step)
        completed.append(step)

    journal = issue_journal.IssueJournal()
    with journal.request(request_id):
        ref = issue_create.create_issue(
            (api, _PUBLIC_REPO, payload, caller), (work_id, project_fields)
        )
    receipt["issue_id"] = ref.issue_id
    receipt["address"] = ref.issue_id
    finish("create_issue")
    finish("add_to_work")
    with journal.request(f"{request_id}:org_fields"):
        _set_org_fields(ref, org_values, api=api, caller=caller)
    finish("set_org_fields")
    _verify_created_issue(api, ref, payload, marker, (request_id, work_id, args.status))
    finish("verify_issue")
    if not args.json:
        print(f"https://github.com/{ref.owner}/{ref.repo}/issues/{ref.number}")
        print(ref.number, flush=True)
    linked: list[str] = []
    _link_relations(args, ref, journal, (api, caller, request_id), linked)
    for step in linked:
        finish(step)


def main(argv: list[str], prog: str) -> int:
    parser = argparse.ArgumentParser(prog=f"{prog} create")
    close.add_creation_arguments(parser)
    parser.add_argument(
        "--request-id", type=UUID, help="UUID to reserve before writing."
    )
    parser.add_argument("--json", action="store_true", help="Print the issue receipt.")
    args = parser.parse_args(argv)
    if args.repo.casefold() != _PUBLIC_REPO:
        if args.request_id is not None or args.json:
            parser.error(f"--request-id and --json require --repo {_PUBLIC_REPO}")
        close.trailer(os.environ)
        return close.write_issue(args)

    args.repo = _PUBLIC_REPO
    request_id = args.request_id or uuid7()
    if request_id.version not in (4, 7):
        parser.error("--request-id must be a UUID v4 or v7")
    pending = ["create_issue", "add_to_work", "set_org_fields", "verify_issue"]
    if args.parent is not None:
        pending.append("link_parent")
    if args.blocked_by is not None:
        pending.append("link_blocker")
    receipt: Json = {
        "request_id": str(request_id),
        "issue_id": None,
        "address": None,
        "completed_steps": [],
        "pending_steps": pending,
    }
    try:
        if os.environ.get("TBHBDEV_ISSUE_WRITER") != "github":
            msg = (
                f"{_PUBLIC_REPO} uses the local vault as its issue tracker; "
                "create a local issue file instead of a GitHub issue"
            )
            raise content.Refused(msg)
        if args.type in {"Incident", "Problem", "Request", "Decision"}:
            msg = f"{args.type} issues use a separate app"
            raise content.Refused(msg)
        _create_on_github(args, receipt)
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
        if args.json:
            receipt["status"] = "pending" if pending else "completed"
            print(json.dumps(receipt))
    return 0
