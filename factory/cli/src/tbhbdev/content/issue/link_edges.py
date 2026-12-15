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
from tbhbdev.content.issue_client import CalledProcessError, rejected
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
_UNMARK_STATE = (
    "query($id: ID!) { node(id: $id) { ... on Issue { state duplicateOf { id } "
    "timelineItems(last: 1, itemTypes: [MARKED_AS_DUPLICATE_EVENT, "
    "UNMARKED_AS_DUPLICATE_EVENT]) { nodes { __typename "
    "... on UnmarkedAsDuplicateEvent { canonical { ... on Issue { id } } } } } } } }"
)


def _unmark_duplicate(api: Client, duplicate_id: str, canonical_id: str) -> str:
    sent: Json = {"duplicateId": duplicate_id, "canonicalId": canonical_id}
    reply = api.graphql(_UNMARK, {"input": sent})
    data = cast("Json", reply["data"])
    result = cast("Json", data["unmarkIssueAsDuplicate"])
    return cast("str", cast("Json", result["duplicate"]).get("state") or "")


def _reconcile_unmark(api: Client, dup_id: str, canon_id: str) -> str | None:
    data = api.graphql(_UNMARK_STATE, {"id": dup_id}).get("data")
    node = data.get("node") if isinstance(data, dict) else None
    if not isinstance(node, dict) or node.get("duplicateOf") is not None:
        return None
    tl = node.get("timelineItems")
    nodes = tl.get("nodes") if isinstance(tl, dict) else None
    ev = nodes[-1] if isinstance(nodes, list) and nodes else None
    if not isinstance(ev, dict) or ev.get("__typename") != "UnmarkedAsDuplicateEvent":
        return None
    canon, state = ev.get("canonical"), cast("object", node.get("state"))
    ok = isinstance(canon, dict) and canon.get("id") == canon_id
    return cast("str", state) if ok and state in {"OPEN", "CLOSED"} else None


def _unmark_or_reconcile(
    api: Client, dup_id: str, canon_id: str, *, replay: bool
) -> str:
    try:
        return _unmark_duplicate(api, dup_id, canon_id)
    except (CalledProcessError, Refused) as exc:
        ok = isinstance(exc, Refused) or rejected(exc)
        if (
            replay
            and ok
            and (dup := _reconcile_unmark(api, dup_id, canon_id)) is not None
        ):
            return dup
        raise


type _State = tuple[issue_journal.IssueJournal, issue_journal.IssueReceipt]


def _advance(
    state: _State | None, step: str, issue_id: str, data: dict[str, str] | None = None
) -> _State | None:
    return (
        None
        if state is None
        else (state[0], state[0].advance(state[1], step, issue_id, data=data))
    )


def _run_duplicate(
    api: Client,
    state: _State | None,
    ids: tuple[str, str, str],
    *,
    remove: bool,
    replay: bool,
) -> None:
    issue_id, dup_id, canon_id = ids
    if not remove:
        sent: Json = {"issueId": dup_id, "stateReason": "DUPLICATE"}
        sent["duplicateIssueId"] = canon_id
        api.graphql(_CLOSE, {"input": sent})
        _advance(state, "link_duplicate", issue_id)
        return
    rec = state[1] if state is not None else None
    dup_state = rec.data.get("duplicate_state") if rec else None
    if rec is None or "unlink_duplicate" in rec.pending_steps:
        dup_state = _unmark_or_reconcile(api, dup_id, canon_id, replay=replay)
        state = _advance(
            state, "unlink_duplicate", issue_id, {"duplicate_state": dup_state}
        )
    rec = state[1] if state is not None else None
    if rec is None or "reopen_duplicate" in rec.pending_steps:
        if dup_state == "CLOSED":
            api.graphql(_REOPEN, {"input": {"issueId": dup_id}})
        _advance(state, "reopen_duplicate", issue_id)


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

    if dry_run:
        validate(steps)
        return Edge.between(Kind.DUPLICATE, issue, target)

    iid, inp = issue.issue_id, {"endpoint": target.issue_id}
    with issue_journal.write_request((issue, target), op, inp, steps, validate) as req:
        if req is None or req[1].pending_steps:
            cur = _advance(req, steps[0], iid, resolved) if resolved else req
            data = cur[1].data if cur is not None else resolved
            ids = (iid, str(data["duplicate_id"]), str(data["canonical_id"]))
            _run_duplicate(api, cur, ids, remove=remove, replay=not resolved)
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
