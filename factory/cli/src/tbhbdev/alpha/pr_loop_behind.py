"""Decide when to hold a dependency-bot pull request behind main."""

from dataclasses import dataclass
from typing import Literal

BEHIND_PASSES = 3


@dataclass(frozen=True)
class Recorded:
    """The counted head, its behind passes, and the last head asked to rebase."""

    behind_head: str | None
    behind_n: int
    rebase_asked_head: str | None


def is_dependency_bot(author_login: str | None) -> bool:
    """Recognize Renovate logins regardless of case."""
    return "renovate" in (author_login or "").lower()


def behind_decision(
    recorded: Recorded, head: str, behind_by: int | None
) -> tuple[Literal["wait", "rebase"] | None, int, Recorded]:
    """Return the action, pass count, and updated counters for this observation.

    An unreadable base waits so a review never starts without a known base status.
    The caller records the asked head after requesting a rebase.
    """
    if behind_by is None:
        return "wait", recorded.behind_n, recorded
    if behind_by == 0:
        return None, 0, recorded

    passes = (recorded.behind_n if recorded.behind_head == head else 0) + 1
    updated = Recorded(head, passes, recorded.rebase_asked_head)
    if passes > BEHIND_PASSES and recorded.rebase_asked_head != head:
        return "rebase", passes, updated
    return "wait", passes, updated
