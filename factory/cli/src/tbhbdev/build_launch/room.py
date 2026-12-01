"""Count a plan's live runs and unrecorded pull requests against its limit."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

    import httpx2

PR_GRACE_SECONDS = 1800.0


@dataclass(frozen=True)
class Run:
    """A build run of a plan: its branch, liveness, and when it ended with a push."""

    repo: str
    branch: str
    live: bool
    pushed_at: float | None = None


def open_branches(client: httpx2.Client, runs: Collection[Run]) -> dict[str, set[str]]:
    """List the head branches of open pull requests, one call per repository."""
    found: dict[str, set[str]] = {}
    for repo in sorted({run.repo for run in runs}):
        response = client.get(
            f"https://api.github.com/repos/{repo}/pulls",
            params={"state": "open", "per_page": 100},
        ).raise_for_status()
        found[repo] = {pull["head"]["ref"] for pull in response.json()}
    return found


def _holds(run: Run, open_branches_of_repo: Collection[str], now: float) -> bool:
    if run.live or run.branch in open_branches_of_repo:
        return True
    return run.pushed_at is not None and now - run.pushed_at < PR_GRACE_SECONDS


def room(
    limit: int,
    runs: Collection[Run],
    open_by_repo: Mapping[str, Collection[str]],
    now: float,
) -> int:
    """Return the limit minus the runs that still hold a slot.

    A run holds a slot while it is live, while its pull request is open, and for
    `PR_GRACE_SECONDS` after it ended with a pushed branch, so the loop can record
    its pull request before another build launches.
    """
    held = sum(_holds(run, open_by_repo.get(run.repo, ()), now) for run in runs)
    return max(limit - held, 0)
