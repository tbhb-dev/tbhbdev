"""Append, drop and reorder the members of a Plan issue.

A Plan's members are its sub-issues, in the order GitHub lists them. Each
write checks the plan, the member and the rank before it sends anything, then
reads the order back.
"""

import hashlib
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from tbhbdev.content.issue import journal as issue_journal
from tbhbdev.content.issue_client import Client, GitHubClient, IssueRef, audit
from tbhbdev.content.model import Refused
lazy from tbhbdev.support.json import Json

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

__all__ = ["PlanChange", "revision", "write_members"]

_PER_PAGE = 100
_OPERATIONS = ("append", "drop", "reorder")


@dataclass(frozen=True)
class PlanChange:
    """One membership change: the member, its one-based rank and the guard."""

    operation: str
    member: IssueRef
    rank: int | None = None
    expected_revision: str | None = None


def revision(member_ids: Sequence[int]) -> str:
    """Name an ordered membership, so a changed order changes the name."""
    digest = hashlib.sha256(",".join(map(str, member_ids)).encode()).hexdigest()
    return digest[:12]


def _members(api: Client, plan: IssueRef) -> list[Json]:
    found = api.rest("GET", f"{plan.path}/sub_issues?per_page={_PER_PAGE}")
    return cast("list[Json]", cast("object", found))


def _ids(members: Sequence[Json]) -> list[int]:
    return [cast("int", item["id"]) for item in members]


def _check(
    change: PlanChange, plan_issue: Json, member_issue: Json, current: Sequence[int]
) -> None:
    plan_type = plan_issue.get("type")
    if not isinstance(plan_type, dict) or plan_type.get("name") != "Plan":
        msg = "the target of a membership change must be a Plan issue"
        raise Refused(msg)
    if change.expected_revision not in (None, revision(current)):
        msg = (
            f"stale membership: expected {change.expected_revision}, "
            f"got {revision(current)}"
        )
        raise issue_journal.JournalConflict(msg)
    _check_member(change, plan_issue, member_issue, current)
    _check_rank(change, current)


def _check_member(
    change: PlanChange, plan_issue: Json, member_issue: Json, current: Sequence[int]
) -> None:
    member_id = member_issue["id"]
    present = member_id in current
    if change.operation == "append":
        if member_id == plan_issue["id"]:
            msg = "a Plan cannot be its own member"
            raise Refused(msg)
        if present:
            msg = f"{change.member.issue_id} is already a member"
            raise Refused(msg)
        if member_issue.get("parent_issue_url"):
            msg = f"{change.member.issue_id} already has a parent"
            raise Refused(msg)
    elif not present:
        msg = f"{change.member.issue_id} is not a member"
        raise Refused(msg)


def _check_rank(change: PlanChange, current: Sequence[int]) -> None:
    if change.rank is None:
        if change.operation == "reorder":
            msg = "reorder needs a rank"
            raise Refused(msg)
        return
    size = len(current) + (change.operation == "append") - (change.operation == "drop")
    if change.operation == "drop" or not 1 <= change.rank <= size:
        msg = f"rank {change.rank} is outside 1..{size}"
        raise Refused(msg)


def _steps(change: PlanChange) -> tuple[str, ...]:
    # The order can change before validation holds the lock, so a ranked change
    # always lists its placement; the step skips itself when the rank is held.
    placed = change.rank is not None
    return (
        "resolve_member",
        *(["link_sub_issue"] if change.operation == "append" else []),
        *(["unlink_sub_issue"] if change.operation == "drop" else []),
        *(["reorder_sub_issue"] if placed else []),
    )


def _place(api: Client, plan: IssueRef, member_id: int, rank: int) -> None:
    listed = _ids(_members(api, plan))
    if listed.index(member_id) + 1 == rank:
        return
    others = [i for i in listed if i != member_id]
    anchor: Json = (
        {"before_id": others[0]} if rank == 1 else {"after_id": others[rank - 2]}
    )
    payload: Json = {"sub_issue_id": member_id, **anchor}
    api.rest("PATCH", f"{plan.path}/sub_issues/priority", payload)


def _send(
    api: Client, plan: IssueRef, change: PlanChange, step: str, member_id: int
) -> None:
    listed = _ids(_members(api, plan))
    if step == "link_sub_issue" and member_id not in listed:
        api.rest("POST", f"{plan.path}/sub_issues", {"sub_issue_id": member_id})
    elif step == "unlink_sub_issue" and member_id in listed:
        api.rest("DELETE", f"{plan.path}/sub_issue", {"sub_issue_id": member_id})
    elif step == "reorder_sub_issue":
        _place(api, plan, member_id, cast("int", change.rank))


def write_members(
    plan: IssueRef,
    change: PlanChange,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json:
    """Check a membership change, write it, and read the order back.

    A revision names the order the caller read. A request that crashed
    resumes at its first unfinished step.

    Raises:
        Refused: The plan, member, rank or revision is wrong; nothing is written.
        RuntimeError: The read-back does not show the requested change.
    """
    if change.operation not in _OPERATIONS:
        msg = f"unknown membership operation: {change.operation!r}"
        raise Refused(msg)
    api = client if client is not None else GitHubClient()
    plan_issue = api.rest("GET", plan.path)
    member_issue = api.rest("GET", change.member.path)
    steps = _steps(change)
    resolved: dict[str, int] = {}
    validated: list[int] = []

    def validate(pending: Sequence[str]) -> None:
        if "resolve_member" in pending:
            current = _ids(_members(api, plan))
            _check(change, plan_issue, member_issue, current)
            validated[:] = current
            resolved["github_id"] = cast("int", member_issue["id"])

    out: Json = {"plan": plan.issue_id, "member": change.member.issue_id}
    if dry_run:
        validate(steps)
        return {
            **out,
            "dry_run": True,
            "steps": list(steps),
            "revision": revision(validated),
        }
    _Run(api, plan, change, caller).write(steps, validate, resolved)
    after = _read_back(api, plan, change, cast("int", member_issue["id"]))
    return {**out, "dry_run": False, "revision": revision(after), "members": after}


@dataclass(frozen=True)
class _Run:
    api: Client
    plan: IssueRef
    change: PlanChange
    caller: str

    def write(
        self,
        steps: Sequence[str],
        validate: Callable[[Sequence[str]], None],
        resolved: dict[str, int],
    ) -> None:
        plan, change = self.plan, self.change
        # The journal releases a rejected request while its first write is pending.
        first_write = (*steps[1:], steps[0])[0]
        inputs = {"member": change.member.issue_id, "rank": change.rank}
        with issue_journal.write_request(
            (plan, change.member), first_write, inputs, steps, validate
        ) as state:
            self._apply(state, steps, resolved)

    def _apply(
        self,
        state: tuple[issue_journal.IssueJournal, issue_journal.IssueReceipt] | None,
        steps: Sequence[str],
        resolved: dict[str, int],
    ) -> None:
        if state is None:
            for step in steps[1:]:
                self._step(step, resolved["github_id"])
            return
        journal, receipt = state
        if not receipt.pending_steps:
            return
        if resolved:
            receipt = journal.advance(
                receipt, "resolve_member", self.plan.issue_id, data=resolved
            )
        member_id = cast("int", receipt.data["github_id"])
        for step in receipt.pending_steps:
            self._step(step, member_id)
            receipt = journal.advance(receipt, step, self.plan.issue_id)

    def _step(self, step: str, member_id: int) -> None:
        _send(self.api, self.plan, self.change, step, member_id)
        audit(self.plan, step, caller=self.caller)


def _read_back(
    api: Client, plan: IssueRef, change: PlanChange, member_id: int
) -> list[int]:
    after = _ids(_members(api, plan))
    position = after.index(member_id) + 1 if member_id in after else None
    want = None if change.operation == "drop" else change.rank
    if (change.operation == "drop") != (position is None) or (
        want is not None and position != want
    ):
        msg = f"read-back of {plan.issue_id} does not show the {change.operation}"
        raise RuntimeError(msg)
    return after
