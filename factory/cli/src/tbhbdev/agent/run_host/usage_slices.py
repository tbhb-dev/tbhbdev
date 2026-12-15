"""Cut a run's provider usage at each account reset, one slice per window."""

import json
from dataclasses import dataclass
from datetime import datetime
from itertools import pairwise
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

MEASURED = "measured"
MODELED = "modeled"
UNMEASURED = "unmeasured"
_CLAUDE_WINDOWS = (("five_hour", 5 * 3600), ("seven_day", 7 * 86400))


@dataclass(frozen=True)
class Window:
    """One allowance period of an account, from one reset to the next."""

    start: float
    end: float
    allowance: int | None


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
    start, end = span
    inside = sorted(
        (
            w
            for w in windows
            if w.start < w.end and w.end > start and (w.start < end or w.start <= start)
        ),
        key=lambda w: w.start,
    )
    covered = (
        inside
        and inside[0].start <= start
        and inside[-1].end >= end
        and all(a.end == b.start for a, b in pairwise(inside))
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


def _as_dict(value: object) -> dict[str, object] | None:
    return cast("dict[str, object]", value) if isinstance(value, dict) else None


def _parse_json_dict(line: str) -> dict[str, object] | None:
    try:
        parsed: object = json.loads(line)
    except ValueError:
        return None
    return _as_dict(parsed)


def _positive_float(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None
    return float(value)


def _timestamp(value: object) -> float | None:
    if not isinstance(value, str):
        return _positive_float(value)
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return _positive_float(parsed.timestamp()) if parsed.tzinfo else None


def _select_cadence(by_duration: dict[int, set[float]]) -> tuple[Window, ...]:
    if not by_duration:
        return ()
    duration = min(by_duration)
    return tuple(
        Window(end - duration, end, None) for end in sorted(by_duration[duration])
    )


def _add_codex_limits(
    by_duration: dict[int, set[float]], limits: dict[str, object]
) -> None:
    for key in ("primary", "secondary"):
        entry = _as_dict(limits.get(key))
        if entry is None:
            continue
        minutes = entry.get("window_minutes")
        if isinstance(minutes, bool) or not isinstance(minutes, int) or minutes <= 0:
            continue
        resets_at = _positive_float(entry.get("resets_at"))
        if resets_at is not None:
            by_duration.setdefault(minutes * 60, set()).add(resets_at)


def _scan_windows(
    lines: Iterable[str],
    marker: str,
    kind: str,
    parse: Callable[[dict[str, object], dict[int, set[float]]], None],
) -> tuple[Window, ...]:
    by_duration: dict[int, set[float]] = {}
    for line in lines:
        if marker in line:
            rec = _parse_json_dict(line)
            if rec is not None and rec.get("type") == kind:
                parse(rec, by_duration)
    return _select_cadence(by_duration)


def _add_codex_record(
    rec: dict[str, object], by_duration: dict[int, set[float]]
) -> None:
    payload = _as_dict(rec.get("payload"))
    if payload is None or payload.get("type") != "token_count":
        return
    limits = _as_dict(payload.get("rate_limits"))
    if limits is not None and limits.get("limit_name") in (None, "Codex"):
        _add_codex_limits(by_duration, limits)


def codex_windows(lines: Iterable[str]) -> tuple[Window, ...]:
    """Read non-overlapping Codex reset windows at the shortest reported cadence."""
    return _scan_windows(lines, "rate_limits", "event_msg", _add_codex_record)


def _add_claude_windows(
    by_duration: dict[int, set[float]], unified: dict[str, object]
) -> None:
    for key, duration in _CLAUDE_WINDOWS:
        entry = _as_dict(unified.get(key))
        if entry is None:
            continue
        raw = entry.get("resetsAt")
        resets_at = _timestamp(entry.get("reset_time") if raw is None else raw)
        if resets_at is not None:
            by_duration.setdefault(duration, set()).add(resets_at)


def _add_claude_record(
    rec: dict[str, object], by_duration: dict[int, set[float]]
) -> None:
    info = _as_dict(rec.get("rate_limit_info"))
    unified = _as_dict(info.get("unifiedWindows")) if info is not None else None
    if unified is not None:
        _add_claude_windows(by_duration, unified)


def claude_windows(lines: Iterable[str]) -> tuple[Window, ...]:
    """Read non-overlapping Claude reset windows at the shortest reported cadence."""
    return _scan_windows(
        lines, "rate_limit_event", "rate_limit_event", _add_claude_record
    )
