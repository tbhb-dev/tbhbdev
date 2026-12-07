"""Create and verify typed GitHub issues from the CLI."""

import argparse
import json
import os
import sys
from typing import cast
from uuid import UUID, uuid4

from tbhbdev import issue_check
from tbhbdev.content import issue_client, issue_create, issue_journal, task_parent
from tbhbdev.content import issues as content
from tbhbdev.content.issue_client import (
    ISSUES_APP,
    REQUESTS_APP,
    GitHubClient,
    visibility,
)
from tbhbdev.content.issues import _outgoing_body
from tbhbdev.pull_request import close

_PUBLIC_REPO = "tbhb-dev/tbhbdev"


def _verify_created_issue(
    current: content.Json, payload: content.Json, marker: str
) -> None:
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
    }
    if mismatch := ", ".join(field for field, matches in checks.items() if not matches):
        msg = f"GitHub issue verification failed for {mismatch}"
        raise content.Refused(msg)


def _create_on_github(args: argparse.Namespace, receipt: content.Json) -> None:
    caller = "tbhbdev issue create"
    if args.reason is not None:
        caller += f": {args.reason}"
    body = args.body_file.read_text(encoding="utf-8")
    close.validate_issue(args, body)
    marker = f"<!-- tbhbdev-issue-id:{receipt['request_id']} -->"
    body = _outgoing_body(body).rstrip("\r\n")
    body = f"{body}\n\n{marker}"
    payload: content.Json = {
        "title": args.title,
        "body": body,
        "type": args.type,
        "labels": args.label,
    }
    api = GitHubClient()
    if args.type in {"Decision", "Request"}:
        api.configure(_PUBLIC_REPO, app=REQUESTS_APP)
    else:
        api.configure(_PUBLIC_REPO, app=ISSUES_APP)
    visibility_name = visibility(api, _PUBLIC_REPO)
    for text, what in (
        (args.title, "issue title"),
        (body, "issue body"),
        (args.type, "issue type"),
        *((label, "issue label") for label in args.label),
    ):
        content.check_text(api, text, what, visibility_name, repo=_PUBLIC_REPO)
    parent = close.issue_ref(args.parent, _PUBLIC_REPO) if args.parent else None
    if parent is not None and args.type == "Task":
        task_parent.check_task_parent(parent, client=api)
    if args.dry_run:
        if args.json:
            receipt["preview"] = payload
        else:
            print(json.dumps(payload))
        return

    request_id = cast("str", receipt["request_id"])
    pending = cast("list[str]", receipt["pending_steps"])
    journal = issue_journal.IssueJournal()
    with journal.request(request_id):
        ref = issue_create.create_issue(
            (api, _PUBLIC_REPO, payload, caller), (None, None)
        )
    receipt["issue_id"] = ref.issue_id
    pending.remove("create_issue")
    _verify_created_issue(api.rest("GET", ref.path), payload, marker)
    pending.remove("verify_issue")
    if not args.json:
        print(f"https://github.com/{ref.owner}/{ref.repo}/issues/{ref.number}")
        print(ref.number, flush=True)
    if parent is not None:
        with journal.request(f"{request_id}:parent"):
            content.link_sub_issue(parent, ref, client=api, caller=caller)
        pending.remove("link_parent")
    if args.blocked_by is not None:
        blocker = close.issue_ref(args.blocked_by, _PUBLIC_REPO)
        with journal.request(f"{request_id}:blocker"):
            content.link_dependency(ref, blocker, client=api, caller=caller)
        pending.remove("link_blocker")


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
    request_id = args.request_id or uuid4()
    if request_id.version not in (4, 7):
        parser.error("--request-id must be a UUID v4 or v7")
    pending = ["create_issue", "verify_issue"]
    if args.parent is not None:
        pending.append("link_parent")
    if args.blocked_by is not None:
        pending.append("link_blocker")
    receipt: content.Json = {
        "request_id": str(request_id),
        "issue_id": None,
        "pending_steps": pending,
    }
    try:
        if os.environ.get("TBHBDEV_ISSUE_WRITER") != "github":
            msg = (
                f"{_PUBLIC_REPO} uses the local vault as its issue tracker; "
                "create a local issue file instead of a GitHub issue"
            )
            raise content.Refused(msg)
        if args.type in {"Incident", "Problem"}:
            msg = f"{args.type} issues use a separate app"
            raise content.Refused(msg)
        _create_on_github(args, receipt)
    except issue_client.CalledProcessError as exc:
        print(exc.stderr, end="", file=sys.stderr)
        return exc.returncode
    except (
        OSError,
        RuntimeError,
        TypeError,
        ValueError,
        issue_client.SubprocessError,
    ) as exc:
        print(exc, file=sys.stderr)
        return 1
    finally:
        if args.json:
            receipt["status"] = "pending" if pending else "completed"
            print(json.dumps(receipt))
    return 0
