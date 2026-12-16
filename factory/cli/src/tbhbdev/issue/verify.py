"""Verify a Defect issue with cited reproduction evidence."""

import json
from argparse import ArgumentTypeError
from typing import TYPE_CHECKING
from uuid import uuid4

from tbhbdev.content.issue import verify as content_verify
from tbhbdev.content.issue.journal import IssueJournal
from tbhbdev.content.issue.read import qualified_ref

if TYPE_CHECKING:
    from argparse import ArgumentParser, Namespace
    from collections.abc import Callable

    from tbhbdev.content.issue_client import IssueRef


def _parse_ref(raw: str) -> IssueRef:
    ref = qualified_ref(raw)
    if ref is None:
        msg = f"invalid issue reference {raw!r}; use owner/repo#N"
        raise ArgumentTypeError(msg)
    return ref


def add_arguments(parser: ArgumentParser, non_blank: Callable[[str], str]) -> None:
    """Register arguments for ``tbhbdev issue verify``."""
    parser.add_argument("id", type=_parse_ref, metavar="OWNER/REPO#N")
    parser.add_argument(
        "--evidence", type=non_blank, required=True, help="Reproduction evidence."
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--request-id", type=non_blank, help="Retry request ID.")
    parser.set_defaults(handler=run)


def run(args: Namespace) -> str:
    """Verify the Defect and return JSON with the result."""
    caller = "tbhbdev issue verify"
    if args.dry_run:
        res = content_verify.verify_issue(
            args.id, args.evidence, caller=caller, dry_run=True
        )
        return json.dumps(res)
    args.request_id = args.request_id or uuid4().hex
    with IssueJournal().request(args.request_id, release_rejected=True):
        return json.dumps(
            content_verify.verify_issue(args.id, args.evidence, caller=caller)
        )
