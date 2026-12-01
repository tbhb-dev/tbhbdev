"""Alert when the build loop launches nothing for an hour with work waiting."""

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta

WINDOW = timedelta(minutes=60)
TOP = 3


@dataclass(frozen=True)
class Pass:
    """One build pass: what it launched, what was free and which PRs refused it."""

    at: datetime
    launched: int
    free_slots: int
    ready: int
    refused_by: tuple[int, ...]


@dataclass
class Watch:
    """Track a run of starved passes and raise `BUILD-STARVED` once per run."""

    since: datetime | None = None
    alerted: bool = False
    refusals: Counter[int] = field(default_factory=Counter)

    def record(self, finished: Pass) -> str | None:
        """Add a pass; return the alert line when the run reaches the window."""
        if finished.launched or finished.free_slots <= 0 or finished.ready <= 0:
            self.since, self.alerted = None, False
            self.refusals.clear()
            return None
        if self.since is None:
            self.since = finished.at
        self.refusals.update(finished.refused_by)
        if self.alerted or finished.at - self.since < WINDOW:
            return None
        self.alerted = True
        top = ", ".join(f"#{pr} ({n})" for pr, n in self.refusals.most_common(TOP))
        return (
            f"BUILD-STARVED: no launch since {self.since:%H:%MZ} with "
            f"{finished.free_slots} slots free and {finished.ready} ready; "
            f"top refusing PRs: {top or 'none'}"
        )
