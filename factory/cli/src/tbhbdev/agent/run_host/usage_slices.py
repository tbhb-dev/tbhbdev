"""Cut a run's provider usage at each account reset, one slice per window.

Before host completion, a metering source can atomically publish
`<run>.provider-usage.json` alongside the run files. The receipt identifies the
`run_id` and `account`, gives the metered interval as Unix seconds (`started_at` and
`ended_at`), and gives the run's total `charged_units`. Each entry in `windows`
gives Unix `reset_start` and `reset_end` bounds and a positive `allowance` in
the same units as the charge. Supply a single cadence across the interval.
"""

import json
from dataclasses import dataclass
from fractions import Fraction
from itertools import pairwise
from sys import float_info
from typing import TYPE_CHECKING, cast

from tbhbdev.support.json import as_dict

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


def _apportion(total: int, weights: Sequence[Fraction]) -> list[int]:
    """Split TOTAL by WEIGHTS into whole units that add back to TOTAL."""
    weight_sum = sum(weights)
    exact = [total * duration / weight_sum for duration in weights]
    shares = [int(value) for value in exact]
    by_remainder = sorted(range(len(shares)), key=lambda i: shares[i] - exact[i])
    for index in by_remainder[: total - sum(shares)]:
        shares[index] += 1
    return shares


def _unmeasured(run_id: str, account: str) -> tuple[Slice, ...]:
    return (Slice(run_id, account, None, None, None, None, UNMEASURED),)


def collect(
    run_id: str,
    account: str,
    span: tuple[float, float],
    *,
    charged: int | None,
    windows: Sequence[Window],
) -> tuple[Slice, ...]:
    """The slices of a run that charged CHARGED units between SPAN's start and end.

    A run with no provider evidence (CHARGED is None), or one the WINDOWS do not
    cover end to end, is one unmeasured slice. Otherwise the run is cut at each
    reset; a run inside one window is measured, and the bins of a run that
    crosses a reset are modeled shares that add back to CHARGED.
    """
    checked_span = _span(*span)
    checked_charged = _units(charged)
    if checked_span is None or checked_charged is None:
        return _unmeasured(run_id, account)
    parsed: list[Window] = []
    for window in windows:
        bounds = _span(window.start, window.end)
        allowance = _units(window.allowance)
        if bounds is None or bounds[0] >= bounds[1] or not allowance:
            return _unmeasured(run_id, account)
        parsed.append(Window(*bounds, allowance))
    ordered = sorted(parsed, key=lambda w: (w.start, w.end))
    start, end = checked_span
    inside = [
        w for w in ordered if w.end > start and (w.start < end or w.start <= start)
    ]
    covered = (
        inside
        and not any(a.end > b.start for a, b in pairwise(ordered))
        and inside[0].start <= start
        and inside[-1].end >= end
        and all(a.end == b.start for a, b in pairwise(inside))
    )
    if not covered:
        return _unmeasured(run_id, account)
    if len(inside) == 1:
        only = inside[0]
        return (
            Slice(
                run_id,
                account,
                checked_charged,
                only.allowance,
                only.start,
                only.end,
                MEASURED,
            ),
        )
    spans = [Fraction(min(w.end, end)) - Fraction(max(w.start, start)) for w in inside]
    shares = _apportion(checked_charged, spans)
    return tuple(
        Slice(run_id, account, units, w.allowance, w.start, w.end, MODELED)
        for w, units in zip(inside, shares, strict=True)
    )


def measured_units(slices: Sequence[Slice]) -> int:
    """The units the provider measured, leaving out modeled and unmeasured bins."""
    return sum(item.units or 0 for item in slices if item.basis == MEASURED)


def _span(start: object, end: object) -> tuple[float, float] | None:
    match start, end:
        case bool(), _:
            return None
        case _, bool():
            return None
        case (int() | float(), int() | float()) if 0 <= start <= end <= float_info.max:
            return float(start), float(end)
        case _:
            return None


def _units(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def from_receipt(run_id: str, account: str, text: str) -> tuple[Slice, ...]:
    """Read a provider charge and its allowance windows for this run and account."""
    try:
        receipt = as_dict(json.loads(text))
    except ValueError, RecursionError:
        return _unmeasured(run_id, account)

    if receipt is None or (receipt.get("run_id"), receipt.get("account")) != (
        run_id,
        account,
    ):
        return _unmeasured(run_id, account)
    span = _span(receipt.get("started_at"), receipt.get("ended_at"))
    charged = _units(receipt.get("charged_units"))
    records = receipt.get("windows")
    if span is None or charged is None or not isinstance(records, list):
        return _unmeasured(run_id, account)

    windows: list[Window] = []
    for item in cast("list[object]", records):
        window = as_dict(item)
        if window is None:
            return _unmeasured(run_id, account)
        bounds = _span(window.get("reset_start"), window.get("reset_end"))
        allowance = _units(window.get("allowance"))
        if bounds is None or allowance is None:
            return _unmeasured(run_id, account)
        windows.append(Window(*bounds, allowance))
    return collect(run_id, account, span, charged=charged, windows=windows)
