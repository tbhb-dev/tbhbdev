"""Assign each build an arm from a hash of its issue key, and record the arm."""

import hashlib
import json
from dataclasses import asdict, dataclass
from itertools import accumulate
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

ARMS = ("sonnet", "hydrogen", "codex")
EQUAL: Mapping[str, float] = dict.fromkeys(ARMS, 1.0)
VERSION = 1
_SPAN = 2**64


def assign(issue_key: str, weights: Mapping[str, float] = EQUAL) -> str:
    """Pick an arm by where the hash of ISSUE_KEY falls among the WEIGHTS.

    The same key always gets the same arm, and an arm of weight zero gets none.
    """
    totals = list(accumulate(weights[name] for name in ARMS))
    digest = hashlib.sha256(issue_key.encode()).digest()
    point = int.from_bytes(digest[:8], "big") / _SPAN * totals[-1]
    return next(name for name, total in zip(ARMS, totals, strict=True) if point < total)


@dataclass(frozen=True)
class Build:
    """A build: its run and branch, the arm assigned and the arm that ran.

    The two arms differ when the assigned arm was out of capacity and the build
    ran on another.
    """

    issue_key: str
    run: str
    branch: str
    repo: str
    assigned_arm: str
    ran_arm: str

    def __post_init__(self) -> None:
        for name in (self.assigned_arm, self.ran_arm):
            if name not in ARMS:
                msg = f"unknown arm {name!r}"
                raise ValueError(msg)

    def to_json(self) -> str:
        """The build as one JSON line."""
        return json.dumps({"version": VERSION, **asdict(self)}, sort_keys=True)


def started(issue_key: str, run: str, branch: str, repo: str) -> Build:
    """The record of a build that ran on the arm assigned to its issue key."""
    chosen = assign(issue_key)
    return Build(issue_key, run, branch, repo, chosen, chosen)
