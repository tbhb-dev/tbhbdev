"""Write and remove the parent, blocker, and duplicate edges of an issue.

Each edge runs its link check before writing. A related link never gates work.
A pull request prerequisite is satisfied only by a merge.
"""

import hashlib
import os
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, cast

from tbhbdev import userconfig
from tbhbdev.content.issue import close_status, native_status
from tbhbdev.content.issue import journal as issue_journal
from tbhbdev.content.issue import link_checks as issue_link_checks
from tbhbdev.content.model import Refused
from tbhbdev.support import locks
lazy from tbhbdev.support.json import Json

if TYPE_CHECKING:
    from collections.abc import Generator, Sequence
    from pathlib import Path

    from tbhbdev.content.issue_client import Client, IssueRef


class DuplicateRemovalInProgressError(Refused):
    """Another duplicate removal already holds the pending marker."""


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
_DUPLICATE_STATE = (
    "query($id: ID!) { node(id: $id) { ... on Issue { state "
    "timelineItems(last: 1, itemTypes: [MARKED_AS_DUPLICATE_EVENT, "
    "UNMARKED_AS_DUPLICATE_EVENT]) { nodes { __typename "
    "... on MarkedAsDuplicateEvent { canonical { ... on Issue { id } } } "
    "... on UnmarkedAsDuplicateEvent { canonical { ... on Issue { id } } } } } } } }"
)
_REOPEN_STATUS = "Backlog"


def _duplicate_state(api: Client, dup_id: str) -> tuple[str, object, object]:
    data = api.graphql(_DUPLICATE_STATE, {"id": dup_id}).get("data")
    node = data.get("node") if isinstance(data, dict) else None
    timeline = node.get("timelineItems") if isinstance(node, dict) else None
    nodes = timeline.get("nodes") if isinstance(timeline, dict) else None
    event = nodes[-1] if isinstance(nodes, list) and nodes else {}
    state: object = node.get("state") if isinstance(node, dict) else None
    if state not in ("OPEN", "CLOSED") or not isinstance(event, dict):
        msg = "GitHub issue read-back failed for duplicate state"
        raise RuntimeError(msg)
    canonical = event.get("canonical")
    canon_id = canonical.get("id") if isinstance(canonical, dict) else None
    return cast("str", state), event.get("__typename"), canon_id


def _intent(op: str, dup_id: str, canon_id: str) -> Path:
    key = hashlib.sha256(f"{dup_id}:{canon_id}".encode()).hexdigest()
    return userconfig.issue_journal_path() / f"{op}-{key}.pending"


def _persist(marker: Path) -> None:
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.parent.chmod(0o700)
    marker.touch(mode=0o600)


@contextmanager
def _claim_marker(marker: Path) -> Generator[None]:
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.parent.chmod(0o700)
    descriptor = os.open(marker.with_suffix(".lock"), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            locks.acquire(descriptor, blocking=False)
        except BlockingIOError:
            msg = "duplicate removal is already in progress"
            raise DuplicateRemovalInProgressError(msg) from None
        yield
    finally:
        os.close(descriptor)


type _State = tuple[issue_journal.IssueJournal, issue_journal.IssueReceipt]


def _advance(
    state: _State | None, step: str, issue_id: str, data: dict[str, str] | None = None
) -> _State | None:
    if state is None:
        return None
    return state[0], state[0].advance(state[1], step, issue_id, data=data)


def _plan_status(
    api: Client, issue: IssueRef, status: str
) -> native_status.StatusWrite:
    return native_status.StatusWrite(
        native_status.status_option_id(api, issue.owner, status),
        native_status.read_status(api, issue),
    )


def _mark_duplicate(
    api: Client, issue: IssueRef, ids: tuple[str, str], state: _State | None
) -> None:
    dup_id, canon_id = ids
    plan = _plan_status(api, issue, close_status.DONE)
    marker = _intent("mark", dup_id, canon_id)
    done = ("CLOSED", "MarkedAsDuplicateEvent", canon_id)
    already_marked = marker.is_file() and _duplicate_state(api, dup_id) == done
    _persist(marker)
    if not already_marked:
        sent: Json = {"issueId": dup_id, "stateReason": "DUPLICATE"}
        api.graphql(_CLOSE, {"input": sent | {"duplicateIssueId": canon_id}})
    close_status.set_verified(api, issue, dup_id, plan, (close_status.DONE, "tbhbdev"))
    marker.unlink(missing_ok=True)
    _advance(state, "link_duplicate", issue.issue_id)


def _unlink(
    api: Client, ids: tuple[str, str], marker: Path, current: tuple[str, object, object]
) -> str:
    dup_id, canon_id = ids
    state, event, canonical = current
    same_target = canonical == canon_id
    pending = marker.is_file()
    if event == "UnmarkedAsDuplicateEvent" and same_target and pending:
        return state
    if event != "MarkedAsDuplicateEvent" and state == "OPEN" and not pending:
        return ""
    if event != "MarkedAsDuplicateEvent" or not same_target:
        msg = "GitHub duplicate points to a different issue or has no canonical issue"
        raise Refused(msg)
    _persist(marker)
    sent: Json = {"duplicateId": dup_id, "canonicalId": canon_id}
    data = cast("Json", api.graphql(_UNMARK, {"input": sent})["data"])
    result = cast("Json", data["unmarkIssueAsDuplicate"])
    return cast("str", cast("Json", result["duplicate"]).get("state") or state)


def _unmark_duplicate(
    api: Client, issue: IssueRef, ids: tuple[str, str], state: _State | None
) -> None:
    dup_id, canon_id = ids
    marker = _intent("unmark", dup_id, canon_id)
    with _claim_marker(marker):
        plan = _plan_status(api, issue, _REOPEN_STATUS)
        current = _duplicate_state(api, dup_id)
        receipt = state[1] if state else None
        if receipt is None or "unlink_duplicate" in receipt.pending_steps:
            unlinked = _unlink(api, ids, marker, current)
            data = {"duplicate_state": unlinked}
            state = _advance(state, "unlink_duplicate", issue.issue_id, data)
        else:
            unlinked = receipt.data.get("duplicate_state")
        if unlinked:
            _persist(marker)
            if unlinked == "CLOSED" and current[0] == "CLOSED":
                api.graphql(_REOPEN, {"input": {"issueId": dup_id}})
            close_status.set_verified(
                api, issue, dup_id, plan, (_REOPEN_STATUS, "tbhbdev")
            )
        marker.unlink(missing_ok=True)
        _advance(state, "reopen_duplicate", issue.issue_id)


def write_duplicate(
    api: Client,
    issue: IssueRef,
    target: IssueRef,
    *,
    remove: bool,
    dry_run: bool = False,
) -> Edge:
    """Check and set or remove a duplicate relationship through GitHub."""
    op = "unlink_duplicate" if remove else "link_duplicate"
    steps = ("resolve_endpoints", op, *(["reopen_duplicate"] if remove else []))
    resolved: dict[str, str] = {}

    def validate(pending: Sequence[str]) -> None:
        if steps[0] not in pending:
            return
        dup, canon = issue_link_checks.read_endpoints(api, (issue, target))
        if dup["id"] == canon["id"]:
            msg = f"{issue.issue_id} cannot be its own duplicate"
            raise Refused(msg)
        if not remove and issue_link_checks.exposes_private_target(api, issue, target):
            pre = "a public issue cannot name a private duplicate target"
            msg = f"{pre}: {target.issue_id}"
            raise Refused(msg)
        d_id, c_id = cast("str", dup["node_id"]), cast("str", canon["node_id"])
        resolved.update(duplicate_id=d_id, canonical_id=c_id)

    edge = Edge.between(Kind.DUPLICATE, issue, target)
    if dry_run:
        validate(steps)
        return edge

    iid, inp = issue.issue_id, {"endpoint": target.issue_id}
    with issue_journal.write_request((issue, target), op, inp, steps, validate) as req:
        if req and not req[1].pending_steps:
            return edge
        cur = _advance(req, steps[0], iid, resolved) if resolved else req
        data = cur[1].data if cur is not None else resolved
        ids = (str(data["duplicate_id"]), str(data["canonical_id"]))
        write = _unmark_duplicate if remove else _mark_duplicate
        write(api, issue, ids, cur)
    return edge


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
