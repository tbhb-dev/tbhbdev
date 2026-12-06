"""CLI support for `tbhbdev issue edit`."""

import argparse
import json
import re
import subprocess  # nosec B404
import sys
from contextlib import nullcontext
from typing import TYPE_CHECKING

from tbhbdev.content import issue_edit as content_edit
from tbhbdev.content import issue_journal
from tbhbdev.content.issue_client import GhClient, IssueRef
from tbhbdev.content_model import Refused

if TYPE_CHECKING:
    from collections.abc import Callable

_REFERENCE = re.compile(r"(?P<owner>[\w.-]+)/(?P<repo>[\w.-]+)#(?P<number>[1-9][0-9]*)")


def _reference(raw: str) -> IssueRef:
    match = _REFERENCE.fullmatch(raw.strip())
    if match is None:
        msg = f"expected OWNER/REPO#N, got {raw!r}"
        raise argparse.ArgumentTypeError(msg)
    return IssueRef(match["owner"], match["repo"], int(match["number"]))


def _key_value(raw: str) -> tuple[str, str]:
    key, sep, value = raw.partition("=")
    if not sep or not key.strip():
        msg = f"expected KEY=VALUE, got {raw!r}"
        raise argparse.ArgumentTypeError(msg)
    return key.strip(), value


def add_parser(
    sub: argparse._SubParsersAction[argparse.ArgumentParser],
    add_write_flags: Callable[[argparse.ArgumentParser], None],
    non_blank: Callable[[str], str],
) -> None:
    """Register the `edit` subcommand parser."""
    edit = sub.add_parser("edit", help="Edit fields and sections of a GitHub issue.")
    edit.add_argument("id", type=_reference)
    edit.add_argument("--title", type=non_blank)
    edit.add_argument("--type", dest="issue_type", type=non_blank)
    for flag in ("--label", "--assignee", "--clear-field"):
        edit.add_argument(flag, action="append", type=non_blank)
    for flag in ("--field", "--section"):
        edit.add_argument(flag, action="append", type=_key_value)
    for flag in ("--clear-labels", "--clear-assignees"):
        edit.add_argument(flag, action="store_true")
    add_write_flags(edit)


def run(args: argparse.Namespace, prog: str) -> int:
    """Execute `tbhbdev issue edit` and return its exit code."""
    if (args.label and args.clear_labels) or (args.assignee and args.clear_assignees):
        print(f"{prog}: cannot combine value and --clear-* flags", file=sys.stderr)
        return 64
    journal = issue_journal.IssueJournal()
    scope = (
        journal.request(args.request_id, expected_revision=args.if_version)
        if args.request_id is not None and not args.dry_run
        else nullcontext()
    )
    patch = content_edit.IssueEdit(
        args.title,
        args.issue_type,
        [] if args.clear_labels else args.label,
        [] if args.clear_assignees else args.assignee,
        dict(args.section) if args.section else None,
        dict(args.field) if args.field else None,
        tuple(args.clear_field or ()),
        args.if_version,
    )
    try:
        with scope:
            res = content_edit.edit_issue(
                args.id,
                patch,
                client=GhClient(),
                caller="tbhbdev issue edit",
                dry_run=args.dry_run,
            )
    except Refused as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 1
    except (
        OSError,
        subprocess.SubprocessError,
        ValueError,
        RuntimeError,
        TypeError,
    ) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(res))
    return 0
