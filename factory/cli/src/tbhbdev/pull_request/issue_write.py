# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Argument parsing and execution for ``tbhbdev issue create``."""

import argparse
import json
import subprocess  # nosec B404
import sys
from typing import TYPE_CHECKING, cast

from tbhbdev.content import issues as content
from tbhbdev.content import task_parent

if TYPE_CHECKING:
    from collections.abc import Callable


def field_assignment(text: str) -> tuple[str, dict[str, object]]:
    """Parse a ``KEY=VALUE`` field assignment."""
    key, sep, raw = text.partition("=")
    if not sep or not key.strip():
        message = "expected KEY=VALUE"
        raise argparse.ArgumentTypeError(message)
    return key.strip(), {"text": raw}


def write_issue(
    args: argparse.Namespace,
    *,
    validate: Callable[[argparse.Namespace, str], None],
) -> int:
    """Create a GitHub issue, optionally verifying and printing JSON."""
    caller = "tbhbdev issue create"
    if args.reason is not None:
        caller += f": {args.reason}"
    receipt_out: dict[str, object] = {}
    try:
        body = args.body_file.read_text(encoding="utf-8")
        validate(args, body)
        if args.type == "Task" and args.parent is not None:
            repo, number = args.parent
            owner, name = (repo or args.repo).split("/")
            task_parent.check_task_parent(content.IssueRef(owner, name, number))
        fields = dict(args.field)
        checked = bool(
            fields
            or args.assignee
            or args.json
            or args.request_id
            or content.is_pilot_repo(args.repo)
        )
        result = content.create_issue(
            args.repo,
            args.title,
            body,
            issue_type=args.type,
            labels=args.label,
            assignees=args.assignee,
            fields=fields or None,
            caller=caller,
            dry_run=args.dry_run,
            verify=checked,
            request_id=args.request_id,
            receipt_out=receipt_out if checked else None,
        )
        if not isinstance(result, content.IssueRef):
            if checked and args.parent is not None:
                cast("list[str]", result["operations"]).append("link_sub_issue")
            print(json.dumps(result))
            return 0
        if not checked or not args.json:
            print(
                f"https://github.com/{result.owner}/{result.repo}/issues/{result.number}"
            )
            print(result.number, flush=True)
        if args.parent is not None:
            repo, number = args.parent
            owner, name = (repo or args.repo).split("/")
            content.link_sub_issue(
                content.IssueRef(owner, name, number), result, caller=caller
            )
        if checked and args.json:
            print(json.dumps(receipt_out.get("item", {"number": result.number})))
    except (
        OSError,
        UnicodeError,
        content.Refused,
        subprocess.CalledProcessError,
    ) as exc:
        if args.json and "receipt" in receipt_out:
            print(json.dumps(receipt_out["receipt"]))
        if isinstance(exc, subprocess.CalledProcessError):
            print(exc.stderr, end="", file=sys.stderr)
            return exc.returncode
        print(exc, file=sys.stderr)
        return 1
    return 0
