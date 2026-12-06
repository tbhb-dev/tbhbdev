# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Checked ``tbhbdev issue create`` arguments and execution."""

import argparse
import json
import sys
from typing import TYPE_CHECKING, cast

from tbhbdev.content import issues as content

if TYPE_CHECKING:
    from collections.abc import Callable


def field_assignment(text: str) -> tuple[str, dict[str, object]]:
    """Parse a ``KEY=VALUE`` field assignment."""
    key, sep, raw = text.partition("=")
    if not sep or not key.strip():
        message = "expected KEY=VALUE"
        raise argparse.ArgumentTypeError(message)
    return key.strip(), {"text": raw}


def add_checked_args(
    creating: argparse.ArgumentParser, non_blank: Callable[[str], str]
) -> None:
    """Register typed-create flags on ``creating``."""
    creating.add_argument("--assignee", action="append", default=[], metavar="LOGIN")
    creating.add_argument(
        "--field", action="append", default=[], type=field_assignment, metavar="K=V"
    )
    creating.add_argument("--request-id", type=non_blank, metavar="ID")
    creating.add_argument("--project", type=non_blank, metavar="ID")
    creating.add_argument("--json", action="store_true")


def is_checked(args: argparse.Namespace) -> bool:
    """Return whether ``args`` uses the checked create path."""
    return any(
        (args.field, args.assignee, args.json, args.request_id, args.project)
    ) or content.is_pilot_repo(args.repo)


def write_checked_issue(args: argparse.Namespace, body: str, caller: str) -> int:
    """Execute checked issue creation, optional parent link, and JSON output."""
    receipt_out: dict[str, object] = {}
    try:
        res = content.create_issue(
            args.repo,
            args.title,
            body,
            caller=caller,
            dry_run=args.dry_run,
            issue_type=args.type,
            labels=args.label,
            assignees=args.assignee,
            fields=dict(args.field) or None,
            project=args.project,
            verify=True,
            request_id=args.request_id,
            receipt_out=receipt_out,
        )
        if not isinstance(res, content.IssueRef):
            if args.parent is not None:
                cast("list[str]", res["operations"]).append("link_sub_issue")
            print(json.dumps(res))
            return 0
        if args.parent is not None:
            repo, number = args.parent
            owner, name = (repo or args.repo).split("/")
            content.link_sub_issue(
                content.IssueRef(owner, name, number), res, caller=caller
            )
        if args.json:
            print(json.dumps(receipt_out.get("item", {"number": res.number})))
        else:
            print(f"https://github.com/{res.owner}/{res.repo}/issues/{res.number}")
            print(res.number, flush=True)
    except (OSError, UnicodeError, content.Refused) as exc:
        if args.json and "receipt" in receipt_out:
            print(json.dumps(receipt_out["receipt"]))
        print(exc, file=sys.stderr)
        return 1
    return 0
