"""Write and remove the parent, blocker, and duplicate edges of an issue.

Each edge runs its link check first, then sends one write. A related link is
not an edge here and never gates work. A pull request prerequisite is
satisfied only by a merge: closing the pull request unmerged does not count.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, cast

from tbhbdev.content.issue import journal as issue_journal
from tbhbdev.content.issue import link_checks as issue_link_checks
from tbhbdev.content.model import Refused
lazy from tbhbdev.support.json import Json

if TYPE_CHECKING:
    from collections.abc import Sequence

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


def _unmark_duplicate(api: Client, duplicate_id: str, canonical_id: str) -> str:
    sent: Json = {
        "duplicateId": duplicate_id,
        "canonicalId": canonical_id,
    }
    reply = api.graphql(_UNMARK, {"input": sent})
    data = cast("Json", reply["data"])
    result = cast("Json", data["unmarkIssueAsDuplicate"])
    return cast("str", cast("Json", result["duplicate"]).get("state") or "")


def _reopen_duplicate(api: Client, duplicate_id: str) -> None:
    api.graphql(_REOPEN, {"input": {"issueId": duplicate_id}})


def _validate_duplicate(
    api: Client, issue: IssueRef, target: IssueRef, *, remove: bool
) -> dict[str, str]:
    duplicate, canonical = issue_link_checks.read_endpoints(api, (issue, target))
    if duplicate["id"] == canonical["id"]:
        message = f"{issue.issue_id} cannot be its own duplicate"
        raise Refused(message)
    if not remove and issue_link_checks.exposes_private_target(api, issue, target):
        message = (
            f"a public issue cannot name a private duplicate target: {target.issue_id}"
        )
        raise Refused(message)
    return {
        "duplicate_id": cast("str", duplicate["node_id"]),
        "canonical_id": cast("str", canonical["node_id"]),
    }


def _apply_duplicate(
    api: Client, duplicate_id: str, canonical_id: str, *, remove: bool
) -> None:
    if remove:
        if _unmark_duplicate(api, duplicate_id, canonical_id) == "CLOSED":
            _reopen_duplicate(api, duplicate_id)
        return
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


def _journaled_duplicate(
    api: Client,
    ledger: issue_journal.IssueJournal,
    receipt: issue_journal.IssueReceipt,
    issue_id: str,
    *,
    remove: bool,
) -> None:
    duplicate_id = cast("str", receipt.data["duplicate_id"])
    canonical_id = cast("str", receipt.data["canonical_id"])
    if not remove:
        _apply_duplicate(api, duplicate_id, canonical_id, remove=False)
        ledger.advance(receipt, "link_duplicate", issue_id)
        return
    if "unlink_duplicate" in receipt.pending_steps:
        dup_state = _unmark_duplicate(api, duplicate_id, canonical_id)
        receipt = ledger.advance(
            receipt,
            "unlink_duplicate",
            issue_id,
            data={"duplicate_state": dup_state},
        )
    if "reopen_duplicate" in receipt.pending_steps:
        if receipt.data.get("duplicate_state") == "CLOSED":
            _reopen_duplicate(api, duplicate_id)
        ledger.advance(receipt, "reopen_duplicate", issue_id)


def write_duplicate(
    api: Client,
    issue: IssueRef,
    target: IssueRef,
    *,
    remove: bool,
    dry_run: bool = False,
) -> Edge:
    """Check and set or remove a duplicate relationship through GitHub."""
    operation = "unlink_duplicate" if remove else "link_duplicate"
    steps: tuple[str, ...] = (
        ("resolve_endpoints", operation, "reopen_duplicate")
        if remove
        else ("resolve_endpoints", operation)
    )
    resolved: dict[str, str] = {}

    def validate(pending: Sequence[str]) -> None:
        if steps[0] in pending:
            resolved.update(_validate_duplicate(api, issue, target, remove=remove))

    if dry_run:
        validate(steps)
        return Edge.between(Kind.DUPLICATE, issue, target)

    inputs = {"endpoint": target.issue_id}
    with issue_journal.write_request(
        (issue, target), operation, inputs, steps, validate
    ) as state:
        if state is None:
            _apply_duplicate(
                api, resolved["duplicate_id"], resolved["canonical_id"], remove=remove
            )
        else:
            ledger, receipt = state
            if receipt.pending_steps:
                if resolved:
                    receipt = ledger.advance(
                        receipt, steps[0], issue.issue_id, data=resolved
                    )
                _journaled_duplicate(
                    api, ledger, receipt, issue.issue_id, remove=remove
                )
    return Edge.between(Kind.DUPLICATE, issue, target)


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
