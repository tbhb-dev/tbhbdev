# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""``tbhbdev issue`` relationship writes: link, block and their removals."""

import json
import subprocess  # nosec B404
import sys
from contextlib import nullcontext
from dataclasses import asdict
from typing import TYPE_CHECKING, cast
from uuid import uuid4
lazy from collections.abc import Callable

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
    fresh = None if _reserved(ledger, request_id) else ledger
    try:
        with ledger.request(request_id) if ledger and request_id else nullcontext():
            edge, result = _send_replay(args, verb, refs, (ledger, fresh, request_id))
    except subprocess.CalledProcessError as exc:
        print(exc.stderr, end="", file=sys.stderr)
        _release_rejected(fresh, request_id, first_ref, exc)
        if batch_id:
            print(f"request ID {batch_id}", file=sys.stderr)
        return exc.returncode
    except (content.Refused, RuntimeError) as exc:
        print(exc, file=sys.stderr)
        _release_rejected(fresh, request_id, first_ref, exc)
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


def _send_replay(
    args: argparse.Namespace,
    verb: str,
    refs: tuple[content.IssueRef, content.IssueRef],
    state: tuple[journal.IssueJournal | None, journal.IssueJournal | None, str | None],
) -> tuple[content.Edge, object | None]:
    """Send one edge, finishing a replayed removal whose link is already gone."""
    try:
        return _send(args, verb, refs)
    except subprocess.CalledProcessError as exc:
        if not _finish_removed(*state, exc, lambda: _edge_gone(verb, refs)):
            raise
        return _send(args, verb, refs)


def _reserved(ledger: journal.IssueJournal | None, request_id: str | None) -> bool:
    """Say whether the write reserved its journal entry, so a retry can resume."""
    return bool(ledger and request_id and ledger.receipt(request_id))


def _finish_removed(
    ledger: journal.IssueJournal | None,
    fresh: journal.IssueJournal | None,
    request_id: str | None,
    exc: subprocess.CalledProcessError,
    gone: Callable[[], bool],
) -> bool:
    """Complete a replayed removal that finds its link already gone.

    The first attempt applied the removal and lost its reply, so the retry's
    404 means the work is done, once ``gone`` reads the edge back to confirm
    it; leaving the receipt pending would reserve the parent for every later
    write.
    """
    receipt = ledger.receipt(request_id) if ledger and request_id else None
    if (
        ledger is None
        or fresh is not None
        or receipt is None
        or receipt.pending_steps not in {("unlink_sub_issue",), ("unlink_dependency",)}
        or "(HTTP 404)" not in (exc.stderr or "")
        or not gone()
    ):
        return False
    ledger.advance(receipt, receipt.pending_steps[0], str(receipt.issue_id))
    return True


def _edge_gone(verb: str, refs: tuple[content.IssueRef, content.IssueRef]) -> bool:
    """Read the edge back, since a 404 may be an App token without access."""
    first, second = refs
    api = content.GitHubClient()
    try:
        if verb == "unlink-sub":
            child = cast("dict[str, object]", api.rest("GET", second.path))
            return not str(child.get("parent_issue_url") or "").endswith(first.path)
        listed = api.rest("GET", f"{first.path}/dependencies/blocked_by?per_page=100")
    except subprocess.CalledProcessError, RuntimeError, content.Refused:
        return False
    blockers = cast("list[dict[str, object]]", cast("object", listed))
    return not any(str(b.get("url")).endswith(second.path) for b in blockers)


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
    receives any write, so it frees the reservation too.
    """
    if ledger is None or request_id is None:
        return
    receipt = ledger.receipt(request_id)
    if (
        receipt
        and set(receipt.completed_steps) <= {"resolve_endpoint"}
        and (isinstance(exc, content.Refused) or rejected(exc))
    ):
        ledger.release(receipt, ref.issue_id)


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
