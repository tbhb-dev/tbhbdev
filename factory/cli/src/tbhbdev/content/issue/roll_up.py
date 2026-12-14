"""Move a Ready Epic or Initiative to In progress once work under it starts."""

import re
from typing import cast

from tbhbdev.content.issue import native_status
from tbhbdev.content.issue import transitions as issue_transitions
from tbhbdev.content.issue.link_checks import _issue_type
from tbhbdev.content.issue.transitions import (
    TransitionContext,
    _read_field_values,
)
from tbhbdev.content.issue_client import CheckText, Client, IssueRef
lazy from tbhbdev.support.json import Json

type Target = tuple[Client, CheckText, str]

_ROLL_UP_TYPES = frozenset({"Epic", "Initiative"})
_STARTED_STATUSES = frozenset({"In progress", "In review"})
_ISSUE_URL = re.compile(
    r"/repos/(?P<owner>[^/]+)/(?P<repo>[^/]+)/issues/(?P<number>\d+)$"
)
_PAGE_SIZE = 100


def _ref_from_url(url: object) -> IssueRef | None:
    match = _ISSUE_URL.search(url) if isinstance(url, str) else None
    return match and IssueRef(match["owner"], match["repo"], int(match["number"]))


def _roll_up(
    target: Target, ref: IssueRef, issue: Json, values: dict[str, str]
) -> bool:
    """Move a Ready Epic or Initiative to In progress; report whether it moved."""
    api, check_text, caller = target
    if _issue_type(issue) not in _ROLL_UP_TYPES or values.get("Readiness") != "Ready":
        return False
    if native_status.read_status(api, ref) != "Todo":
        return False
    ctx = TransitionContext(client=api, caller=caller)
    reason = "An issue under this one started or closed."
    issue_transitions.move_issue(ref, "In progress", reason, (api, check_text), ctx=ctx)
    return True


def roll_up_ancestors(
    ref: IssueRef, ops: tuple[Client, CheckText], caller: str
) -> list[str]:
    """Move each Ready Epic or Initiative above ref to In progress.

    Only a Todo ancestor whose Readiness is Ready moves, so an ancestor never
    moves backward and is never closed. Return the ids of the issues moved.
    """
    api, check_text = ops
    moved: list[str] = []
    issue = api.rest("GET", ref.path)
    while (parent := _ref_from_url(issue.get("parent_issue_url"))) is not None:
        issue = api.rest("GET", parent.path)
        values = _read_field_values(api, parent)
        if _roll_up((api, check_text, caller), parent, issue, values):
            moved.append(parent.issue_id)
    return moved


def sub_issues(api: Client, ref: IssueRef) -> list[IssueRef]:
    found: list[IssueRef] = []
    page = 1
    while True:
        path = f"{ref.path}/sub_issues?per_page={_PAGE_SIZE}&page={page}"
        children = cast("list[Json]", cast("object", api.rest("GET", path)))
        found += [c for child in children if (c := _ref_from_url(child.get("url")))]
        if len(children) < _PAGE_SIZE:
            return found
        page += 1


def _repair(target: Target, ref: IssueRef, moved: list[str]) -> bool:
    """Roll up below ref first, then report whether ref's tree has started."""
    api = target[0]
    issue = api.rest("GET", ref.path)
    closed = issue.get("state") == "closed"
    values = dict[str, str]() if closed else _read_field_values(api, ref)
    status = None if closed else native_status.read_status(api, ref)
    below = [_repair(target, child, moved) for child in sub_issues(api, ref)]
    if any(below) and _roll_up(target, ref, issue, values):
        moved.append(ref.issue_id)
    return closed or status in _STARTED_STATUSES or any(below)


def repair_roll_up(
    ref: IssueRef, ops: tuple[Client, CheckText], caller: str
) -> list[str]:
    """Move each Ready Epic or Initiative in ref's tree that has started work.

    Walk ref and everything under it. An ancestor moves to In progress when a
    descendant is In progress, In review, or closed. Return the ids moved.
    """
    moved: list[str] = []
    _repair((*ops, caller), ref, moved)
    return moved
