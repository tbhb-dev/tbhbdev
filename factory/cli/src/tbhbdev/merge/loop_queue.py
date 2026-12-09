"""Decide what a queued pull request's merge queue state means for the PR loop."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, TypedDict

if TYPE_CHECKING:
    from datetime import datetime

    from tbhbdev.support.json import JSON

type _Kind = Literal["done", "wait", "needs_model", "requeue"]
type _Event = dict[str, str | int]


class Recorded(TypedDict, total=False):
    """The loop state keys this module reads."""

    head: str
    ejected: int
    ejections: int
    requeue: str
    history: list[_Event]


@dataclass(frozen=True)
class QueueStep:
    """The next step, its one-line reason, and the changes to the loop state."""

    kind: _Kind
    reason: str
    updates: dict[str, object]
    removes: tuple[str, ...]


def _iso(now: datetime) -> str:
    return now.isoformat(timespec="seconds")


def queue_step(view: JSON | None, recorded: Recorded, now: datetime) -> QueueStep:
    """Read the merge queue state of a queued pull request."""
    if view is None:
        head = recorded.get("head", "")[:8]
        return QueueStep("wait", f"merge queue read failed at {head}", {}, ())
    head = str(view["headRefOid"])[:8]
    if view["merged"] or view["state"] == "MERGED":
        return QueueStep("done", f"state=MERGED head={head}", {"done": 1}, ())
    if view["state"] != "OPEN":
        return QueueStep("done", f"state={view['state']} head={head}", {"done": 1}, ())
    entry = view["mergeQueueEntry"]
    ejected = recorded.get("ejected")
    if isinstance(entry, dict):
        reason = (
            f"in the merge queue at {head} "
            f"(position {entry['position']}, {entry['state']})"
        )
        removes = ("ejected",) if ejected else ()
        return QueueStep("wait", reason, {}, removes)

    ejections = recorded.get("ejections", 0)
    updates: dict[str, object] = {}
    if not ejected:
        ejections += 1
        updates = {"ejected": 1, "ejected_at": _iso(now), "ejections": ejections}
    requeue = recorded.get("requeue")
    if requeue:
        return QueueStep("requeue", f"re-queue (reason: {requeue})", updates, ())
    reason = (
        f"ejected from the merge queue at {head} (ejection {ejections}): "
        "classify the failed merge group before re-queueing"
    )
    return QueueStep("needs_model", reason, updates, ())


def record_requeue(
    recorded: Recorded, head: str, reason: str, now: datetime
) -> tuple[dict[str, object], tuple[str, ...]]:
    """Record a re-queue that succeeded: the state changes to apply."""
    event: _Event = {
        "at": _iso(now),
        "event": "requeue",
        "ejection": recorded.get("ejections", 0),
        "head": head,
        "reason": reason,
    }
    updates: dict[str, object] = {
        "history": [*recorded.get("history", []), event],
        "last_requeue_reason": reason,
    }
    return updates, ("requeue", "ejected")
