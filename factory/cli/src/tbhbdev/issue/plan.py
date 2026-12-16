"""Read and change the ordered membership of a GitHub Plan issue."""

import json
from argparse import ArgumentTypeError
from typing import TYPE_CHECKING
from uuid import uuid4

from tbhbdev.content.issue import plan_members
from tbhbdev.content.issue.journal import IssueJournal
from tbhbdev.content.issue.read import qualified_ref
from tbhbdev.content.issue_client import GitHubClient

if TYPE_CHECKING:
    from argparse import ArgumentParser, Namespace
    from collections.abc import Callable

    from tbhbdev.content.issue_client import IssueRef


def _ref(raw: str) -> IssueRef:
    if (ref := qualified_ref(raw.casefold())) is None:
        msg = f"expected owner/repo#N, got {raw!r}"
        raise ArgumentTypeError(msg)
    return ref


def add_arguments(parser: ArgumentParser, non_blank: Callable[[str], str]) -> None:
    """Register the Plan membership commands."""
    actions = parser.add_subparsers(dest="plan_action", required=True)
    members = actions.add_parser(
        "members", help="Read ordered member IDs and revision."
    )
    members.add_argument("plan", type=_ref, metavar="PLAN")
    members.set_defaults(handler=run)
    for verb in ("append", "drop", "reorder"):
        command = actions.add_parser(verb, help=f"{verb.capitalize()} a Plan member.")
        command.add_argument("plan", type=_ref, metavar="PLAN")
        command.add_argument("member", type=_ref, metavar="MEMBER")
        if verb != "drop":
            command.add_argument(
                "--rank",
                type=int,
                required=verb == "reorder",
                help="One-based position in the resulting order.",
            )
        command.add_argument(
            "--if-revision",
            type=non_blank,
            required=verb != "append",
            help="Membership revision from the members command.",
        )
        command.add_argument("--dry-run", action="store_true")
        command.add_argument(
            "--request-id", type=non_blank, help="Reuse the same ID to retry a write."
        )
        command.set_defaults(handler=run)


def run(args: Namespace) -> str:
    """Return JSON with the read result, preview, or verified write receipt."""
    api = GitHubClient()
    if args.plan_action == "members":
        return json.dumps(plan_members.read_members(api, args.plan))
    change = plan_members.PlanChange(
        args.plan_action, args.member, getattr(args, "rank", None), args.if_revision
    )
    if args.dry_run:
        return json.dumps(
            plan_members.write_members(args.plan, change, client=api, dry_run=True)
        )
    args.request_id = args.request_id or uuid4().hex
    with IssueJournal().request(args.request_id, release_rejected=True):
        return json.dumps(plan_members.write_members(args.plan, change, client=api))
