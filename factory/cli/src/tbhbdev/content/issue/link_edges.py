"""Write and remove the parent, blocker, and duplicate edges of an issue.

Each edge runs its link check first, then sends one write. A related link is
not an edge here and never gates work. A pull request prerequisite is
satisfied only by a merge: closing the pull request unmerged does not count.
"""

from dataclasses import dataclass
from enum import StrEnum
from functools import partial
from typing import TYPE_CHECKING, cast

from tbhbdev.content.issue import journal as issue_journal
from tbhbdev.content.issue import link_checks as issue_link_checks
from tbhbdev.content.issue_client import SubprocessError, rejected
from tbhbdev.content.model import Refused
lazy from tbhbdev.support.json import Json

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from tbhbdev.content.issue_client import Client, IssueRef


class Kind(StrEnum):
    PARENT = "parent"
    BLOCKER = "blocker"
    DUPLICATE = "duplicate"


@dataclass(frozen=True)
class Edge:
    """An edge from ``issue`` to ``target``, named from each endpoint's side."""

    kind: Kind
    issue: IssueRef
    target: IssueRef
    forward: str
    reverse: str

    @classmethod
    def between(cls, kind: Kind, issue: IssueRef, target: IssueRef) -> Edge:
        """Name both directions of the edge from the issue to the target."""
        return cls(kind, issue, target, *_DIRECTIONS[kind])


_DIRECTIONS = {
    Kind.PARENT: ("parent", "sub_issue"),
    Kind.BLOCKER: ("blocked_by", "blocks"),
    Kind.DUPLICATE: ("duplicate_of", "duplicates"),
}


def _id(api: Client, ref: IssueRef) -> int:
    return cast("int", api.rest("GET", ref.path)["id"])


_CLOSE = """mutation($input: CloseIssueInput!) {
  closeIssue(input: $input) { issue { state } }
}"""
_UNMARK = """mutation($input: UnmarkIssueAsDuplicateInput!) {
  unmarkIssueAsDuplicate(input: $input) {
    duplicate { ... on Issue { state } }
  }
}"""
_REOPEN = """mutation($input: ReopenIssueInput!) {
  reopenIssue(input: $input) { issue { state } }
}"""


def unmark_duplicate(api: Client, node_ids: tuple[str, str]) -> bool:
    """Clear the duplicate relationship and say whether the issue is left closed."""
    duplicate_id, canonical_id = node_ids
    sent: Json = {
        "duplicateId": duplicate_id,
        "canonicalId": canonical_id,
    }
    reply = api.graphql(_UNMARK, {"input": sent})
    data = cast("Json", reply["data"])
    result = cast("Json", data["unmarkIssueAsDuplicate"])
    return cast("Json", result["duplicate"]).get("state") == "CLOSED"


def reopen_duplicate(api: Client, node_ids: tuple[str, str]) -> None:
    """Reopen the issue that an unmark left closed."""
    api.graphql(_REOPEN, {"input": {"issueId": node_ids[0]}})


def check_duplicate(
    api: Client, issue: IssueRef, target: IssueRef, *, remove: bool
) -> tuple[str, str]:
    """Check a duplicate edge and return the duplicate and canonical node IDs."""
    duplicate, canonical = issue_link_checks.read_endpoints(api, (issue, target))
    if duplicate["id"] == canonical["id"]:
        message = f"{issue.issue_id} cannot be its own duplicate"
        raise Refused(message)
    if not remove and issue_link_checks.exposes_private_target(api, issue, target):
        message = (
            f"a public issue cannot name a private duplicate target: {target.issue_id}"
        )
        raise Refused(message)
    return cast("str", duplicate["node_id"]), cast("str", canonical["node_id"])


def mark_duplicate(api: Client, node_ids: tuple[str, str]) -> None:
    """Close the first issue as a duplicate of the second."""
    duplicate_id, canonical_id = node_ids
    api.graphql(
        _CLOSE,
        {
            "input": {
                "issueId": duplicate_id,
                "stateReason": "DUPLICATE",
                "duplicateIssueId": canonical_id,
            }
        },
    )


def _send_step(
    api: Client,
    node_ids: tuple[str, str],
    step: str,
    *,
    closed: bool,
    release: Callable[[], None] | None = None,
) -> bool:
    """Send one duplicate write and say whether the issue is still closed."""
    try:
        if step == "link_duplicate":
            mark_duplicate(api, node_ids)
        elif step == "unlink_duplicate":
            return unmark_duplicate(api, node_ids)
        elif closed:
            reopen_duplicate(api, node_ids)
    except (RuntimeError, SubprocessError) as exc:
        # A lost reply may hide a write GitHub applied, so only a rejection
        # drops the reservation and with it the pending reopen.
        if release is not None and rejected(exc):
            release()
        raise
    return closed


def write_journaled_duplicate(
    api: Client,
    refs: tuple[IssueRef, IssueRef],
    audit: Callable[[str], None],
    *,
    remove: bool,
    dry_run: bool = False,
) -> Edge:
    """Write a duplicate relationship one step at a time under the active request."""
    issue, target = refs
    edge = Edge.between(Kind.DUPLICATE, issue, target)
    if dry_run:
        check_duplicate(api, issue, target, remove=remove)
        return edge
    operation = "unlink_duplicate" if remove else "link_duplicate"
    steps = (operation, "reopen_duplicate") if remove else (operation,)
    checked: list[tuple[str, str]] = []

    def validate(_pending: Sequence[str]) -> None:
        checked.append(check_duplicate(api, issue, target, remove=remove))

    with issue_journal.write_request(
        refs, operation, {"endpoint": target.issue_id}, steps, validate
    ) as state:
        journal, receipt = state or (None, None)
        closed = True
        for step in steps if receipt is None else receipt.pending_steps:
            release = None
            if journal and receipt and step == steps[0]:
                # A retry may follow a lost reply that hid an applied write, so
                # only the first send may drop the reservation on a rejection.
                receipt, retried = journal.attempt(receipt)
                if not retried:
                    release = partial(journal.release, receipt, issue.issue_id)
            closed = _send_step(api, checked[-1], step, closed=closed, release=release)
            if step == operation:
                audit(operation)
            if journal and receipt:
                receipt = journal.advance(receipt, step, issue.issue_id)
    return edge


def write_duplicate(
    api: Client, issue: IssueRef, target: IssueRef, *, remove: bool
) -> Edge:
    """Check and set or remove a duplicate relationship through GitHub."""
    return write_journaled_duplicate(
        api, (issue, target), lambda _operation: None, remove=remove
    )


def set_edge(api: Client, kind: Kind, issue: IssueRef, target: IssueRef) -> Edge:
    """Check, then set the parent, blocker, or duplicate target of ``issue``.

    Raises:
        Refused: A link check fails; nothing is written.
    """
    if kind is Kind.PARENT:
        _, child_id = issue_link_checks.check_sub_issue(api, target, issue)
        api.rest("POST", f"{target.path}/sub_issues", {"sub_issue_id": child_id})
    elif kind is Kind.BLOCKER:
        _, blocker_id = issue_link_checks.check_dependency(api, issue, target)
        api.rest(
            "POST", f"{issue.path}/dependencies/blocked_by", {"issue_id": blocker_id}
        )
    else:
        return write_duplicate(api, issue, target, remove=False)
    return Edge.between(kind, issue, target)


def remove_edge(api: Client, kind: Kind, issue: IssueRef, target: IssueRef) -> Edge:
    """Remove the parent, blocker, or duplicate target of ``issue``."""
    if kind is Kind.PARENT:
        child: Json = {"sub_issue_id": _id(api, issue)}
        api.rest("DELETE", f"{target.path}/sub_issue", child)
    elif kind is Kind.BLOCKER:
        path = f"{issue.path}/dependencies/blocked_by/{_id(api, target)}"
        api.rest("DELETE", path)
    else:
        return write_duplicate(api, issue, target, remove=True)
    return Edge.between(kind, issue, target)


def satisfied(api: Client, blocker: IssueRef) -> bool:
    """Say whether a blocker or prerequisite no longer holds work back.

    A pull request is satisfied only once merged; any other issue, once closed.
    """
    issue = api.rest("GET", blocker.path)
    if "pull_request" not in issue:
        return issue.get("state") == "closed"
    pull = api.rest("GET", blocker.path.replace("/issues/", "/pulls/"))
    return pull.get("merged") is True
