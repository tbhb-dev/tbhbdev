"""Cut a run's provider usage at each account reset, one slice per window."""

from dataclasses import dataclass
from itertools import pairwise
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

MEASURED = "measured"
MODELED = "modeled"
UNMEASURED = "unmeasured"


@dataclass(frozen=True)
class Window:
    """One allowance period of an account, from one reset to the next."""

    start: float
    end: float
    allowance: int


@dataclass(frozen=True)
class Slice:
    """The units one run charged to one account within one reset window.

    `basis` is `measured` when the provider charged the whole run inside this
    window, `modeled` when the charge was apportioned across a reset, and
    `unmeasured` when the provider gave no evidence, so `units` is None.
    """

    run_id: str
    account: str
    units: int | None
    allowance: int | None
    reset_start: float | None
    reset_end: float | None
    basis: str


def _apportion(total: int, weights: Sequence[float]) -> list[int]:
    """Split TOTAL by WEIGHTS into whole units that add back to TOTAL."""
    weight_sum = sum(weights)
    exact = [total * weight / weight_sum for weight in weights]
    shares = [int(value) for value in exact]
    by_remainder = sorted(range(len(shares)), key=lambda i: shares[i] - exact[i])
    for index in by_remainder[: total - sum(shares)]:
        shares[index] += 1
    return shares


def collect(  # noqa: PLR0913 - one run's identity, span, charge and windows
    run_id: str,
    account: str,
    start: float,
    end: float,
    *,
    charged: int | None,
    windows: Sequence[Window],
) -> tuple[Slice, ...]:
    """The slices of a run that charged CHARGED units between START and END.

    A run with no provider evidence (CHARGED is None), or one the WINDOWS do not
    cover end to end, is one unmeasured slice. Otherwise the run is cut at each
    reset; a run inside one window is measured, and the bins of a run that
    crosses a reset are modeled shares that add back to CHARGED.
    """
    inside = sorted(
        (w for w in windows if w.end > start and (w.start < end or w.start <= start)),
        key=lambda w: w.start,
    )
    covered = (
        inside
        and inside[0].start <= start
        and inside[-1].end >= end
        and all(a.end >= b.start for a, b in pairwise(inside))
    )
    if charged is None or not covered:
        return (Slice(run_id, account, None, None, None, None, UNMEASURED),)
    if len(inside) == 1:
        only = inside[0]
        return (
            Slice(
                run_id, account, charged, only.allowance, only.start, only.end, MEASURED
            ),
        )
    spans = [min(w.end, end) - max(w.start, start) for w in inside]
    shares = _apportion(charged, spans)
    return tuple(
        Slice(run_id, account, units, w.allowance, w.start, w.end, MODELED)
        for w, units in zip(inside, shares, strict=True)
    )


def measured_units(slices: Sequence[Slice]) -> int:
    """The units the provider measured, leaving out modeled and unmeasured bins."""
    return sum(item.units or 0 for item in slices if item.basis == MEASURED)
