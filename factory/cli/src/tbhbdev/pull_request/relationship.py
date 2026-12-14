# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""``tbhbdev issue`` relationship writes: link, block and their removals."""

import json
import subprocess  # nosec B404
import sys
from contextlib import nullcontext
from dataclasses import asdict
from typing import TYPE_CHECKING
from uuid import uuid4

from tbhbdev.content import issues as content
from tbhbdev.content.issue import journal
from tbhbdev.content.issue_client import IssueRef
from tbhbdev.pull_request import repository as pr_repository

if TYPE_CHECKING:
    import argparse

RELATIONSHIP_WRITES = {
    "link-sub": content.link_sub_issue,
    "unlink-sub": content.unlink_sub_issue,
    "block": content.link_dependency,
    "unblock": content.unlink_dependency,
}


def issue_ref(ref: tuple[str, int], default_repo: str) -> IssueRef:
    """Resolve a parsed reference against the command's default repository."""
    repo, number = ref
    owner, name = (repo or default_repo).split("/")
    return IssueRef(owner, name, number)


def relationship_edges(
    args: argparse.Namespace,
) -> list[tuple[str, tuple[str, int], tuple[str, int]]]:
    """Normalize the verb and direction of each edge a relationship command writes."""
    verb = args.verb
    first, second = args.first, args.second
    if args.blocking is not None:
        first, second = args.blocking, first
    if verb == "link" and args.parent is not None:
        return [("unlink-sub" if args.remove else "link-sub", args.parent, first)]
    if verb == "link":
        if args.duplicate_of is not None:
            return [("duplicate", first, args.duplicate_of)]
        verb = "unblock" if args.remove else "block"
        return [(verb, first, blocker) for blocker in args.blockers]
    return [(verb, first, second)]


def write_relationship(args: argparse.Namespace) -> int:
    """Send each relationship write to content under a durable request ID."""
    edges = relationship_edges(args)
    request_id = None if args.dry_run else args.request_id or uuid4().hex
    for index, (verb, first, second) in enumerate(edges):
        if verb == "duplicate" and args.request_id:
            print(
                "duplicate links do not yet support --request-id; "
                "see tbhb-dev/tbhbdev#3154",
                file=sys.stderr,
            )
            return 1
        key = request_id and (
            request_id if len(edges) == 1 else f"{request_id}:{index}"
        )
        keys = (None, None) if verb == "duplicate" else (key, request_id)
        if status := write_edge(args, verb, (first, second), keys):
            return status
    return 0


def write_edge(
    args: argparse.Namespace,
    verb: str,
    endpoints: tuple[tuple[str, int], tuple[str, int]],
    keys: tuple[str | None, str | None],
) -> int:
    """Send one relationship write to content and print its receipt."""
    request_id, batch_id = keys
    first, second = endpoints
    try:
        repo = pr_repository.origin_repository() if "" in (first[0], second[0]) else ""
        refs = issue_ref(first, repo), issue_ref(second, repo)
        ledger = journal.IssueJournal() if request_id else None
        with (
            ledger.request(request_id, release_rejected=True)
            if ledger and request_id
            else nullcontext()
        ):
            edge, result = _send(args, verb, refs)
        receipt = ledger.receipt(request_id) if ledger and request_id else None
        _print_result(args, (edge, result), receipt)
    except (
        KeyError,
        OSError,
        RuntimeError,
        SystemExit,
        TypeError,
        ValueError,
        subprocess.SubprocessError,
    ) as exc:
        status, stderr = (
            (exc.returncode, exc.stderr)
            if isinstance(exc, subprocess.CalledProcessError)
            else (1, None)
        )
        print(stderr.rstrip() if stderr else exc, file=sys.stderr)
        if batch_id:
            print(f"request ID {batch_id}", file=sys.stderr)
        return status
    return 0


def _send(
    args: argparse.Namespace,
    verb: str,
    refs: tuple[IssueRef, IssueRef],
) -> tuple[content.Edge, object | None]:
    """Write one edge through content and return it with any result to print."""
    first_ref, second_ref = refs
    if verb == "duplicate":
        edge = content.write_duplicate(
            first_ref, second_ref, remove=args.remove, dry_run=args.dry_run
        )
        return edge, None
    result = RELATIONSHIP_WRITES[verb](
        first_ref, second_ref, caller="tbhbdev issue", dry_run=args.dry_run
    )
    if verb.endswith("-sub"):
        parent = content.Edge.between(content.EdgeKind.PARENT, second_ref, first_ref)
        return parent, result
    blocker = content.Edge.between(content.EdgeKind.BLOCKER, first_ref, second_ref)
    return blocker, result


def _print_result(
    args: argparse.Namespace,
    written: tuple[content.Edge, object | None],
    receipt: journal.IssueReceipt | None,
) -> None:
    edge, result = written
    out = {"receipt": asdict(receipt)} if receipt else {}
    if result is not None:
        print(json.dumps(result))
    elif args.verb == "link":
        link = {
            "issue": edge.issue.issue_id,
            "target": edge.target.issue_id,
            "forward": edge.forward,
            "reverse": edge.reverse,
        }
        print(json.dumps(link | out))
    elif out:
        print(json.dumps(out))
