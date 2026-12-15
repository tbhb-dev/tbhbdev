"""Write and remove the parent, blocker, and duplicate edges of an issue.

Each edge runs its link check first, then sends one write. A related link is
not an edge here and never gates work. A pull request prerequisite is
satisfied only by a merge: closing the pull request unmerged does not count.
"""

import hashlib
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, cast

from tbhbdev import userconfig
from tbhbdev.content.issue import close_status, native_status
from tbhbdev.content.issue import link_checks as issue_link_checks
from tbhbdev.content.model import Refused
lazy from tbhbdev.support.json import Json

if TYPE_CHECKING:
    from pathlib import Path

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
_DUPLICATE_STATE = (
    "query($id: ID!) { node(id: $id) { ... on Issue { state duplicateOf { id } } } }"
)
_UNMARK = """mutation($input: UnmarkIssueAsDuplicateInput!) {
  unmarkIssueAsDuplicate(input: $input) {
    duplicate { ... on Issue { state } }
  }
}"""
_REOPEN = """mutation($input: ReopenIssueInput!) {
  reopenIssue(input: $input) { issue { state } }
}"""
_REOPEN_STATUS = "Backlog"


def duplicate_state(api: Client, duplicate_id: str) -> tuple[str | None, str | None]:
    """Read an issue's state and duplicate target through GitHub GraphQL."""
    data = api.graphql(_DUPLICATE_STATE, {"id": duplicate_id}).get("data")
    node = data.get("node") if isinstance(data, dict) else None
    issue = node if isinstance(node, dict) else {}
    s, canonical = issue.get("state"), issue.get("duplicateOf")
    cid = canonical.get("id") if isinstance(canonical, dict) else None
    return s if isinstance(s, str) else None, cid if isinstance(cid, str) else None


def _marker(kind: str, duplicate_id: str, canonical_id: str) -> Path:
    key = hashlib.sha256(f"{duplicate_id}:{canonical_id}".encode()).hexdigest()
    return userconfig.issue_journal_path() / f"{kind}-{key}.pending"


def _persist_marker(marker: Path) -> None:
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.parent.chmod(0o700)
    marker.touch(mode=0o600)


def _apply_reopen_status(
    api: Client, issue: IssueRef, dup_id: str, plan: native_status.StatusWrite
) -> None:
    native_status.apply_status(api, issue, dup_id, plan, (_REOPEN_STATUS, "tbhbdev"))
    if native_status.read_project_status(api, dup_id) != _REOPEN_STATUS:
        msg = "GitHub issue read-back failed for Work project Status"
        raise RuntimeError(msg)


def _mark_duplicate(api: Client, issue: IssueRef, dup_id: str, canon_id: str) -> None:
    plan = native_status.plan_status(api, issue, close_status.DONE)
    state, current_canonical = duplicate_state(api, dup_id)
    marker = _marker("mark", dup_id, canon_id)
    _persist_marker(marker)
    if (state, current_canonical) != ("CLOSED", canon_id):
        body = {
            "issueId": dup_id,
            "stateReason": "DUPLICATE",
            "duplicateIssueId": canon_id,
        }
        api.graphql(_CLOSE, {"input": body})
    close_status.set_done(api, issue, plan, "tbhbdev")
    marker.unlink(missing_ok=True)


def _unmark_duplicate(api: Client, issue: IssueRef, dup_id: str, canon_id: str) -> None:
    plan = native_status.plan_status(api, issue, _REOPEN_STATUS)
    state, current_canonical = duplicate_state(api, dup_id)
    marker = _marker("unmark", dup_id, canon_id)
    pending = current_canonical is None and marker.is_file()
    reopened = state == "CLOSED" and pending
    needs_status = pending
    if not pending and (current_canonical is not None or state != "OPEN"):
        if current_canonical == canon_id and (
            state == "CLOSED" or plan.current == close_status.DONE
        ):
            _persist_marker(marker)
            needs_status = True
        sent: Json = {"duplicateId": dup_id, "canonicalId": canon_id}
        data = cast("Json", api.graphql(_UNMARK, {"input": sent})["data"])
        dup = cast("Json", cast("Json", data["unmarkIssueAsDuplicate"])["duplicate"])
        reopened = dup.get("state") == "CLOSED"
        needs_status = needs_status or reopened
    if reopened:
        api.graphql(_REOPEN, {"input": {"issueId": dup_id}})
    if needs_status:
        _apply_reopen_status(api, issue, dup_id, plan)
    marker.unlink(missing_ok=True)


def write_duplicate(
    api: Client,
    issue: IssueRef,
    target: IssueRef,
    *,
    remove: bool,
    dry_run: bool = False,
) -> Edge:
    """Check and set or remove a duplicate relationship through GitHub."""
    duplicate, canonical = issue_link_checks.read_endpoints(api, (issue, target))
    if duplicate["id"] == canonical["id"]:
        message = f"{issue.issue_id} cannot be its own duplicate"
        raise Refused(message)
    if not remove and issue_link_checks.exposes_private_target(api, issue, target):
        message = (
            f"a public issue cannot name a private duplicate target: {target.issue_id}"
        )
        raise Refused(message)
    if not dry_run:
        duplicate_id = cast("str", duplicate["node_id"])
        canonical_id = cast("str", canonical["node_id"])
        if remove:
            _unmark_duplicate(api, issue, duplicate_id, canonical_id)
        else:
            _mark_duplicate(api, issue, duplicate_id, canonical_id)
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
