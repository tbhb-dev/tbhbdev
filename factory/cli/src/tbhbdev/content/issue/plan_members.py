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
from tbhbdev.support.gh_command import GHCommandError
lazy from tbhbdev.support.json import Json

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = ["PlanChange", "revision", "write_members"]

_PER_PAGE = 100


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


def _members(api: Client, plan: IssueRef) -> list[int]:
    found = api.rest("GET", f"{plan.path}/sub_issues?per_page={_PER_PAGE}")
    return [
        cast("int", item["id"]) for item in cast("list[Json]", cast("object", found))
    ]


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
    return (
        "resolve_member",
        *(["link_sub_issue"] if change.operation == "append" else []),
        *(["unlink_sub_issue"] if change.operation == "drop" else []),
        *(["reorder_sub_issue"] if change.rank is not None else []),
    )


def _place(api: Client, plan: IssueRef, member_id: int, rank: int) -> None:
    listed = _members(api, plan)
    if listed.index(member_id) + 1 == rank:
        return
    others = [i for i in listed if i != member_id]
    key, at = ("before_id", 0) if rank == 1 else ("after_id", rank - 2)
    payload: Json = {"sub_issue_id": member_id, key: others[at]}
    api.rest("PATCH", f"{plan.path}/sub_issues/priority", payload)


def _send(
    api: Client, plan: IssueRef, change: PlanChange, step: str, member_id: int
) -> None:
    if step == "reorder_sub_issue":
        _place(api, plan, member_id, cast("int", change.rank))
        return
    # A resumed request may find its link or unlink already applied.
    unlink = step == "unlink_sub_issue"
    if unlink == (member_id in _members(api, plan)):
        method, suffix = ("DELETE", "") if unlink else ("POST", "s")
        api.rest(method, f"{plan.path}/sub_issue{suffix}", {"sub_issue_id": member_id})


def _write(
    api: Client,
    plan: IssueRef,
    change: PlanChange,
    caller: str,
    journaled: tuple[
        tuple[issue_journal.IssueJournal, issue_journal.IssueReceipt] | None,
        dict[str, int],
    ],
) -> list[int] | None:
    """Run the pending steps; return the order verified at the last step."""
    state, resolved = journaled

    def run(step: str, github_id: int) -> None:
        _send(api, plan, change, step, github_id)
        audit(plan, step, caller=caller)

    if state is None:
        for step in _steps(change)[1:]:
            run(step, resolved["github_id"])
        return None
    journal, receipt = state
    if resolved:
        receipt = journal.advance(
            receipt, "resolve_member", plan.issue_id, data=resolved
        )
    pending = receipt.pending_steps
    after: list[int] | None = None
    for step in pending:
        member_id = cast("int", receipt.data["github_id"])
        run(step, member_id)
        done: dict[str, str | int] | None = None
        if step == pending[-1]:
            # Verify before the last step completes the receipt, so a failed
            # read-back leaves it pending and a retry writes again. The receipt
            # keeps the verified order for replays.
            after = _read_back(api, plan, change, member_id)
            done = {"members": ",".join(map(str, after))}
        receipt = journal.advance(receipt, step, plan.issue_id, data=done)
    if not pending and "members" in receipt.data:
        # A completed receipt replays its verified order, which a later edit
        # may have changed in the live plan.
        kept = str(receipt.data["members"])
        after = [int(item) for item in kept.split(",") if item]
    return after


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
        RuntimeError: The read-back fails or does not show the requested change.
    """
    api = client if client is not None else GitHubClient()
    plan_issue = api.rest("GET", plan.path)
    member_issue = api.rest("GET", change.member.path)
    steps = _steps(change)
    resolved: dict[str, int] = {}
    validated: list[int] = []

    def validate(pending: Sequence[str]) -> None:
        if "resolve_member" in pending:
            current = _members(api, plan)
            _check(change, plan_issue, member_issue, current)
            validated[:] = current
            resolved["github_id"] = cast("int", member_issue["id"])

    out: Json = {"plan": plan.issue_id, "member": change.member.issue_id}
    if dry_run:
        validate(steps)
        return dict(out, dry_run=True, steps=list(steps), revision=revision(validated))

    member_id = cast("int", member_issue["id"])
    # The journal releases a rejected request while its first write is pending.
    first_write = (*steps[1:], steps[0])[0]
    inputs = {"member": change.member.issue_id, "rank": change.rank}
    with issue_journal.write_request(
        (plan, change.member), first_write, inputs, steps, validate
    ) as state:
        after = _write(api, plan, change, caller, (state, resolved))
        # Verify under the lock, so a queued write cannot change the order first.
        if after is None:
            after = _read_back(api, plan, change, member_id)
    return {**out, "dry_run": False, "revision": revision(after), "members": after}


def _read_back(
    api: Client, plan: IssueRef, change: PlanChange, member_id: int
) -> list[int]:
    try:
        after = _members(api, plan)
    except GHCommandError as exc:
        # A refused read is not a refused write: keep the journal from releasing
        # the receipt of a mutation GitHub already applied.
        msg = f"read-back of {plan.issue_id} failed after the {change.operation}"
        raise RuntimeError(msg) from exc
    position = after.index(member_id) + 1 if member_id in after else 0
    want = 0 if change.operation == "drop" else change.rank or max(position, 1)
    if position != want:
        msg = f"read-back of {plan.issue_id} does not show the {change.operation}"
        raise RuntimeError(msg)
    return after
