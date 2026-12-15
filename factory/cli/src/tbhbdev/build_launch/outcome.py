"""Join build records with pull request data into one outcome row per build."""

import json
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from tbhbdev.build_launch.arm import Build

NO_PULL = "none"
BLOCK = "BLOCK"
VERSION = 1


@dataclass(frozen=True)
class Review:
    """One review round: the severity of each finding it raised."""

    severities: tuple[str, ...]


@dataclass(frozen=True)
class Pull:
    """What GitHub says of a pull request: its state, fix rounds and review rounds."""

    state: str
    fix_rounds: int
    reviews: tuple[Review, ...]


@dataclass(frozen=True)
class Outcome:
    """The ledger row of one build."""

    run: str
    issue_key: str
    assigned_arm: str
    ran_arm: str
    pr_state: str
    fix_rounds: int
    review_rounds: int
    block_findings: int


def _row(build: Build, pull: Pull | None) -> Outcome:
    arms = (build.run, build.issue_key, build.assigned_arm, build.ran_arm)
    if pull is None:
        return Outcome(*arms, NO_PULL, 0, 0, 0)
    blocks = sum(s == BLOCK for review in pull.reviews for s in review.severities)
    return Outcome(*arms, pull.state, pull.fix_rounds, len(pull.reviews), blocks)


def join(
    builds: Iterable[Build],
    pulls: Mapping[tuple[str, str], Pull],
    ledger: Iterable[Outcome],
) -> list[Outcome]:
    """Return LEDGER with one row per build, each build's row made from PULLS.

    PULLS is keyed by repository and head branch. A row for a build already in
    the ledger is replaced, so a later night updates the state. A ledger row for
    a build no longer listed stays.
    """
    rows = {row.run: row for row in ledger}
    for build in builds:
        rows[build.run] = _row(build, pulls.get((build.repo, build.branch)))
    return list(rows.values())


def lines(rows: Iterable[Outcome]) -> str:
    """The ledger as JSON lines, one per row."""
    return "".join(
        json.dumps({"version": VERSION, **asdict(row)}, sort_keys=True) + "\n"
        for row in rows
    )
