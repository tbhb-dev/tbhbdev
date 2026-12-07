"""Write and remove the parent, blocker, and duplicate edges of an issue.

Each edge runs its link check first, then sends one write. A related link is
not an edge here and never gates work. A pull request prerequisite is
satisfied only by a merge: closing the pull request unmerged does not count.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, cast

from tbhbdev.content import issue_link_checks
from tbhbdev.content_model import Json, Refused

if TYPE_CHECKING:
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


_DIRECTIONS = {
    Kind.PARENT: ("parent", "sub_issue"),
    Kind.BLOCKER: ("blocked_by", "blocks"),
    Kind.DUPLICATE: ("duplicate_of", "duplicates"),
}


def _id(api: Client, ref: IssueRef) -> int:
    return cast("int", api.rest("GET", ref.path)["id"])


def _check(api: Client, kind: Kind, issue: IssueRef, target: IssueRef) -> None:
    if kind is Kind.PARENT:
        issue_link_checks.check_sub_issue(api, target, issue)
    elif kind is Kind.BLOCKER:
        issue_link_checks.check_dependency(api, issue, target)
    elif issue == target:
        message = f"{issue.issue_id} cannot be its own duplicate"
        raise Refused(message)


def set_edge(api: Client, kind: Kind, issue: IssueRef, target: IssueRef) -> Edge:
    """Check, then set the parent, blocker, or duplicate target of ``issue``.

    Raises:
        Refused: A link check fails; nothing is written.
    """
    _check(api, kind, issue, target)
    body: Json
    if kind is Kind.PARENT:
        body = {"sub_issue_id": _id(api, issue)}
        api.rest("POST", f"{target.path}/sub_issues", body)
    elif kind is Kind.BLOCKER:
        body = {"issue_id": _id(api, target)}
        api.rest("POST", f"{issue.path}/dependencies/blocked_by", body)
    else:
        body = {
            "state": "closed",
            "state_reason": "duplicate",
            "duplicate_of": target.number,
        }
        api.rest("PATCH", issue.path, body)
    return Edge(kind, issue, target, *_DIRECTIONS[kind])


def remove_edge(api: Client, kind: Kind, issue: IssueRef, target: IssueRef) -> Edge:
    """Remove the parent, blocker, or duplicate target of ``issue``."""
    if kind is Kind.PARENT:
        child: Json = {"sub_issue_id": _id(api, issue)}
        api.rest("DELETE", f"{target.path}/sub_issue", child)
    elif kind is Kind.BLOCKER:
        path = f"{issue.path}/dependencies/blocked_by/{_id(api, target)}"
        api.rest("DELETE", path)
    else:
        api.rest("PATCH", issue.path, {"state": "open", "duplicate_of": None})
    return Edge(kind, issue, target, *_DIRECTIONS[kind])


def satisfied(api: Client, blocker: IssueRef) -> bool:
    """Say whether a blocker or prerequisite no longer holds work back.

    A pull request is satisfied only once merged; any other issue, once closed.
    """
    issue = api.rest("GET", blocker.path)
    if "pull_request" not in issue:
        return issue.get("state") == "closed"
    pull = api.rest("GET", blocker.path.replace("/issues/", "/pulls/"))
    return pull.get("merged") is True
