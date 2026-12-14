"""Edit named fields and sections of a GitHub issue."""

import argparse
import json
import sys
from contextlib import nullcontext
from dataclasses import asdict
from typing import NoReturn, override
from uuid import uuid4

from tbhbdev.content.issue.edit import IssueEdit, edit_issue
from tbhbdev.content.issue.journal import IssueJournal
from tbhbdev.content.issue.read import qualified_ref
from tbhbdev.content.issue_client import IssueRef, SubprocessError
from tbhbdev.content.model import Refused
from tbhbdev.support.exit_codes import EXIT_ERROR, EXIT_FAILURE, EXIT_OK, EXIT_USAGE


class _UsageError(Exception):
    """Invalid command-line usage."""


class _Parser(argparse.ArgumentParser):
    @override
    def error(self, message: str) -> NoReturn:
        raise _UsageError(message)


def _pair(raw: str) -> tuple[str, str]:
    name, sep, text = raw.partition("=")
    if not sep or not name.strip():
        msg = f"expected NAME=TEXT, got {raw!r}"
        raise argparse.ArgumentTypeError(msg)
    return name, text


def _build_parser(prog: str) -> _Parser:
    parser = _Parser(prog=f"{prog} edit", description="Edit an existing issue.")
    parser.add_argument("id", help="owner/repo#N.")
    parser.add_argument("--title")
    parser.add_argument("--type", dest="issue_type")
    parser.add_argument("--label", action="append", help="Replace all labels.")
    parser.add_argument("--assignee", action="append", help="Replace all assignees.")
    parser.add_argument(
        "--section",
        action="append",
        type=_pair,
        default=[],
        metavar="NAME=TEXT",
        help="Use preamble as the name to replace text before the first section.",
    )
    parser.add_argument(
        "--clear-preamble",
        action="store_true",
        help="Remove text preceding the first section.",
    )
    parser.add_argument(
        "--field",
        action="append",
        type=_pair,
        default=[],
        metavar="NAME=VALUE",
        help="Set an organization field; repeat for more.",
    )
    parser.add_argument("--clear-field", action="append", default=[], metavar="NAME")
    parser.add_argument("--if-version", type=int)
    parser.add_argument(
        "--request-id", type=str.strip, help="Reuse the same ID to retry a write."
    )
    parser.add_argument("--dry-run", action="store_true")
    return parser


def _parse(argv: list[str], prog: str) -> tuple[IssueRef, IssueEdit, bool, str | None]:
    args = _build_parser(prog).parse_args(argv)
    if args.request_id == "":
        msg = "--request-id must not be blank"
        raise _UsageError(msg)
    if (ref := qualified_ref(args.id)) is None:
        msg = f"expected owner/repo#N, got {args.id!r}"
        raise _UsageError(msg)
    patch = IssueEdit(
        title=args.title,
        issue_type=args.issue_type,
        labels=args.label,
        assignees=args.assignee,
        sections=dict(args.section) or None,
        clear_preamble=args.clear_preamble,
        fields=dict(args.field) or None,
        clear_fields=args.clear_field,
        expected_version=args.if_version,
    )
    return ref, patch, args.dry_run, args.request_id


def main(argv: list[str], prog: str) -> int:
    """Patch the named fields and sections of an issue and print the result."""
    request_id = None
    try:
        ref, patch, dry_run, supplied_id = _parse(argv, prog)
        journal = None if dry_run else IssueJournal()
        request_id = (supplied_id or uuid4().hex) if journal is not None else None
        with journal.request(request_id) if journal and request_id else nullcontext():
            result = edit_issue(ref, patch, caller=f"{prog} edit", dry_run=dry_run)
        if journal and request_id and (receipt := journal.receipt(request_id)):
            result["receipt"] = asdict(receipt)
    except _UsageError as exc:
        print(f"{prog} edit: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except Refused as exc:
        print(f"{prog} edit: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    except (OSError, RuntimeError, TypeError, ValueError, SubprocessError) as exc:
        suffix = f" (request ID {request_id})" if request_id else ""
        print(f"{prog} edit: {exc}{suffix}", file=sys.stderr)
        return EXIT_ERROR
    print(json.dumps(result))
    return EXIT_OK
