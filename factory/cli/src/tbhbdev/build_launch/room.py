"""Count a plan's open pull requests against its work-in-progress limit."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

    import httpx2


@dataclass(frozen=True)
class Run:
    """A build run of a plan: the branch it pushes to and whether it is still live."""

    repo: str
    branch: str
    live: bool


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


def room(
    limit: int, runs: Collection[Run], open_by_repo: Mapping[str, Collection[str]]
) -> int:
    """Return the limit minus the runs that are live or whose pull request is open."""
    held = sum(run.live or run.branch in open_by_repo.get(run.repo, ()) for run in runs)
    return max(limit - held, 0)
