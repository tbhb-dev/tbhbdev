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
    from collections.abc import Mapping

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


def _node_id(api: Client, ref: IssueRef) -> str:
    return cast("str", api.rest("GET", ref.path)["node_id"])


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


def _unmark_duplicate(api: Client, issue: IssueRef, target: IssueRef) -> None:
    sent: Json = {
        "duplicateId": _node_id(api, issue),
        "canonicalId": _node_id(api, target),
    }
    reply = api.graphql(_UNMARK, {"input": sent})
    data = cast("Json", reply["data"])
    result = cast("Json", data["unmarkIssueAsDuplicate"])
    if cast("Json", result["duplicate"]).get("state") == "CLOSED":
        api.graphql(_REOPEN, {"input": {"issueId": sent["duplicateId"]}})


def _check(
    api: Client,
    kind: Kind,
    issue: IssueRef,
    target: IssueRef,
    versions: Mapping[str, str],
) -> tuple[int, int] | tuple[str, str]:
    if kind is Kind.PARENT:
        return issue_link_checks.check_sub_issue(api, target, issue, versions=versions)
    if kind is Kind.BLOCKER:
        return issue_link_checks.check_dependency(api, issue, target, versions=versions)
    if issue == target:
        message = f"{issue.issue_id} cannot be its own duplicate"
        raise Refused(message)
    issue_data, target_data = issue_link_checks.read_endpoints(
        api, (issue, target), versions
    )
    return cast("str", issue_data["node_id"]), cast("str", target_data["node_id"])


def set_edge(
    api: Client,
    kind: Kind,
    issue: IssueRef,
    target: IssueRef,
    *,
    versions: Mapping[str, str] = {},
) -> Edge:
    """Check, then set the parent, blocker, or duplicate target of ``issue``.

    Raises:
        Refused: A link check fails; nothing is written.
    """
    first, second = _check(api, kind, issue, target, versions)
    body: Json
    if kind is Kind.PARENT:
        body = {"sub_issue_id": second}
        api.rest("POST", f"{target.path}/sub_issues", body)
    elif kind is Kind.BLOCKER:
        body = {"issue_id": second}
        api.rest("POST", f"{issue.path}/dependencies/blocked_by", body)
    else:
        body = {
            "issueId": first,
            "stateReason": "DUPLICATE",
            "duplicateIssueId": second,
        }
        api.graphql(_CLOSE, {"input": body})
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
        _unmark_duplicate(api, issue, target)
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
