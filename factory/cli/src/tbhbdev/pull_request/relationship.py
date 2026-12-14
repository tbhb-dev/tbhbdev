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
from tbhbdev.content.issue_client import rejected
from tbhbdev.pull_request import repository as pr_repository

if TYPE_CHECKING:
    import argparse

RELATIONSHIP_WRITES = {
    "link-sub": content.link_sub_issue,
    "unlink-sub": content.unlink_sub_issue,
    "block": content.link_dependency,
    "unblock": content.unlink_dependency,
}
REMOVALS = frozenset({"unlink-sub", "unblock"})


def issue_ref(ref: tuple[str, int], default_repo: str) -> content.IssueRef:
    """Resolve a parsed reference against the command's default repository."""
    repo, number = ref
    owner, name = (repo or default_repo).split("/")
    return content.IssueRef(owner, name, number)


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
    """Send each relationship write to content with a request ID to retry it."""
    edges = relationship_edges(args)
    if args.request_id and any(verb == "duplicate" for verb, _, _ in edges):
        # A duplicate write runs outside the journal, so it cannot be retried.
        print("--request-id does not apply to a duplicate link", file=sys.stderr)
        return 1
    request_id = None if args.dry_run else args.request_id or uuid4().hex
    for index, (verb, first, second) in enumerate(edges):
        repo = pr_repository.origin_repository() if "" in (first[0], second[0]) else ""
        refs = issue_ref(first, repo), issue_ref(second, repo)
        key = request_id and (
            request_id if len(edges) == 1 else f"{request_id}:{index}"
        )
        keys = (None, None) if verb == "duplicate" else (key, request_id)
        if status := write_edge(args, verb, refs, keys):
            return status
    return 0


def write_edge(
    args: argparse.Namespace,
    verb: str,
    refs: tuple[content.IssueRef, content.IssueRef],
    keys: tuple[str | None, str | None] = (None, None),
) -> int:
    """Send one relationship write to content and print its receipt.

    ``keys`` holds the edge's journal key and the batch ID a retry passes back.
    """
    first_ref = refs[0]
    request_id, batch_id = keys
    ledger = journal.IssueJournal() if request_id else None
    # A retry keeps its receipt: an earlier lost reply may hide an applied write.
    # A replayed removal that GitHub rejects, such as a 404 for a link the lost
    # reply already removed, completes its receipt: that frees the parent for
    # later writes, and the same ID cannot remove a link restored since.
    replay = _reserved(ledger, request_id)
    fresh = None if replay else ledger
    try:
        with ledger.request(request_id) if ledger and request_id else nullcontext():
            edge, result = _send(args, verb, refs)
    except subprocess.CalledProcessError as exc:
        print(exc.stderr, end="", file=sys.stderr)
        _release_rejected(fresh, request_id, first_ref, exc)
        _settle_replayed_removal(
            ledger, request_id, first_ref, exc, replay=replay and verb in REMOVALS
        )
        if batch_id:
            print(f"request ID {batch_id}", file=sys.stderr)
        return exc.returncode
    except (content.Refused, RuntimeError) as exc:
        print(exc, file=sys.stderr)
        _release_rejected(fresh, request_id, first_ref, exc)
        _settle_replayed_removal(
            ledger, request_id, first_ref, exc, replay=replay and verb in REMOVALS
        )
        if batch_id and (batch_id != request_id or _reserved(ledger, request_id)):
            print(f"request ID {batch_id}", file=sys.stderr)
        return 1
    receipt = ledger.receipt(request_id) if ledger and request_id else None
    _print_result(args, (edge, result), receipt)
    return 0


def _send(
    args: argparse.Namespace,
    verb: str,
    refs: tuple[content.IssueRef, content.IssueRef],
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


def _reserved(ledger: journal.IssueJournal | None, request_id: str | None) -> bool:
    """Say whether the write reserved its journal entry, so a retry can resume."""
    return bool(ledger and request_id and ledger.receipt(request_id))


def _release_rejected(
    ledger: journal.IssueJournal | None,
    request_id: str | None,
    ref: content.IssueRef,
    exc: Exception,
) -> None:
    """Free the reservation when GitHub rejected the first write of a request.

    A write that already completed must stay in the receipt so a retry resumes
    after it instead of repeating it; resolving an endpoint is only a read. A
    refusal, such as an App token the vault will not mint, comes before GitHub
    receives any write, so it frees the reservation too. A journal conflict,
    such as the pending ID reused with a corrected target, rejects the new
    input and leaves the earlier receipt for its own retry.
    """
    if ledger is None or request_id is None or isinstance(exc, journal.JournalConflict):
        return
    receipt = ledger.receipt(request_id)
    if (
        receipt
        and set(receipt.completed_steps) <= {"resolve_endpoint"}
        and (isinstance(exc, content.Refused) or rejected(exc))
    ):
        ledger.release(receipt, ref.issue_id)


def _settle_replayed_removal(
    ledger: journal.IssueJournal | None,
    request_id: str | None,
    ref: content.IssueRef,
    exc: Exception,
    *,
    replay: bool,
) -> None:
    """Complete a replayed removal's receipt once GitHub rejects the replay.

    The rejection means the lost reply had already removed the link. Keeping
    the receipt, completed, frees the issue and makes any later retry with the
    same ID a no-op instead of removing a link the operator restored.
    """
    if not (replay and ledger and request_id) or isinstance(
        exc, journal.JournalConflict
    ):
        return
    receipt = ledger.receipt(request_id)
    if receipt is None or not rejected(exc):
        return
    for step in receipt.pending_steps:
        receipt = ledger.advance(receipt, step, ref.issue_id)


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
