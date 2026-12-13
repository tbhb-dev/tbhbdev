"""Read the usage and limit notices a harness wrote in its run output."""

import json
import math
import re
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, cast

from tbhbdev.agent.model import Harness
from tbhbdev.support.json import as_dict

if TYPE_CHECKING:
    from tbhbdev.support.json import JSON

NOT_REPORTED = "not reported"
LOG_TAIL_BYTES = 8 * 1024
PROVIDER_USAGE_SUFFIX = "provider-usage.json"
MEASURED = "measured"
UNMEASURED = "unmeasured"
_UNIT_QUANTUM = Decimal("0.000001")
type Value = int | float | str

# Codex prints the count on the line after the label, with thousands separators.
_CODEX_TOKENS = re.compile(r"^tokens used\n([0-9][0-9,]*)$", re.MULTILINE)
# Claude writes one plain line to `.out` when an account hits a usage limit.
_LIMIT_NOTICE = re.compile(r"You've hit your (\S+) limit(?: \xb7 resets (\S.*))?")
# Antigravity writes `error: Individual quota reached, Resets in 15m` to its log.
_AGY_LIMIT_NOTICE = re.compile(
    r"^error:\s*(\S+) quota reached(?:,\s*Resets\s+(\S.*))?$",
    re.MULTILINE,
)


def _finite(value: object) -> int | float | None:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
    ):
        return None
    return value


def _number(value: object) -> int | float | None:
    found = _finite(value)
    return None if found is None or found < 0 else found


def _record(source: str, **figures: object) -> dict[str, Value]:
    keys = ("input_tokens", "output_tokens", "total_tokens", "cost_usd")
    numbers = {key: _number(figures.get(key)) for key in keys}
    return {k: NOT_REPORTED if v is None else v for k, v in numbers.items()} | {
        "source": source
    }


def unreported() -> dict[str, Value]:
    return _record(NOT_REPORTED)


def limit_notice(out: str) -> dict[str, str | None] | None:
    """The provider limit notice in a run's output or log, or None when absent."""
    match = _LIMIT_NOTICE.fullmatch(out.rstrip("\r\n"))
    if match is not None:
        return {"limit": match.group(1), "resets": match.group(2)}
    agy = _AGY_LIMIT_NOTICE.search(out)
    if agy is None:
        return None
    resets = agy.group(2)
    return {
        "limit": agy.group(1).lower(),
        "resets": resets.rstrip("\r") if resets is not None else None,
    }


def parse(harness: Harness, log_tail: str, out: str) -> dict[str, Value]:
    """The usage record of a run, from the end of its log and from its output.

    A figure the harness did not report is `"not reported"`, never zero. Codex
    reports a total on its log. Claude reports a result object on the output
    when it ran with `--output-format json`. Any other harness, and text that
    is not one such object, gives an all-unreported record, never an exception.
    """
    if harness is Harness.CODEX:
        found = _CODEX_TOKENS.findall(log_tail)
        if not found:
            return unreported()
        return _record("codex log", total_tokens=int(found[-1].replace(",", "")))
    if harness is Harness.CLAUDE:
        return _result(out)
    return unreported()


def _result(text: str) -> dict[str, Value]:
    try:
        item = json.loads(text)
    except ValueError:
        return unreported()
    usage = item.get("usage") if isinstance(item, dict) else None
    if not isinstance(usage, dict):
        return unreported()
    input_tokens = _number(usage.get("input_tokens"))
    output_tokens = _number(usage.get("output_tokens"))
    total = _number(usage.get("total_tokens"))
    if total is None and None not in (input_tokens, output_tokens):
        # Claude counts the cache apart from `input_tokens`.
        counted = (
            input_tokens,
            output_tokens,
            _number(usage.get("cache_read_input_tokens")),
            _number(usage.get("cache_creation_input_tokens")),
        )
        total = sum(count for count in counted if count is not None)
    if {input_tokens, output_tokens, total} == {None}:
        return unreported()
    return _record(
        "claude result",
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=total,
        cost_usd=item.get("total_cost_usd"),
    )


def _unmeasured(run_id: str, account: str) -> JSON:
    return {
        "run_id": run_id,
        "account": account,
        "status": UNMEASURED,
        "measured": False,
        "measured_units": None,
        "allowance_share": None,
        "slices": [],
    }


def _parse_window(raw: object) -> tuple[float, float, float] | None:
    item = as_dict(raw)
    if item is None:
        return None
    reset_start = _finite(item.get("reset_start"))
    reset_end = _finite(item.get("reset_end"))
    allowance = _finite(item.get("allowance"))
    if (
        reset_start is None
        or reset_end is None
        or allowance is None
        or reset_end <= reset_start
        or allowance <= 0
    ):
        return None
    return float(reset_start), float(reset_end), float(allowance)


def _parse_windows(raw: object) -> list[tuple[float, float, float]] | None:
    if not isinstance(raw, list) or not raw:
        return None
    windows: list[tuple[float, float, float]] = []
    for entry in cast("list[object]", raw):
        parsed = _parse_window(entry)
        if parsed is None:
            return None
        windows.append(parsed)
    windows.sort()
    for index in range(1, len(windows)):
        if windows[index - 1][1] > windows[index][0]:
            return None
    return windows


def _point_overlap(
    moment: float, windows: list[tuple[float, float, float]]
) -> list[tuple[float, float, float, Decimal]] | None:
    for reset_start, reset_end, allowance in windows:
        if reset_start <= moment < reset_end:
            return [(reset_start, reset_end, allowance, Decimal(1))]
    return None


def _window_overlaps(
    started_at: float,
    ended_at: float,
    windows: list[tuple[float, float, float]],
) -> list[tuple[float, float, float, Decimal]] | None:
    if started_at == ended_at:
        return _point_overlap(started_at, windows)
    overlaps: list[tuple[float, float, float, Decimal]] = []
    cursor = started_at
    for reset_start, reset_end, allowance in windows:
        start = max(started_at, reset_start)
        end = min(ended_at, reset_end)
        if end <= start:
            continue
        if start != cursor:
            return None
        overlaps.append(
            (reset_start, reset_end, allowance, Decimal(str(end)) - Decimal(str(start)))
        )
        cursor = end
    return overlaps if cursor == ended_at else None


def _allocate_units(
    total_charge: Decimal, overlaps: list[tuple[float, float, float, Decimal]]
) -> list[Decimal]:
    if len(overlaps) == 1:
        return [total_charge]
    total_duration = sum((duration for _, _, _, duration in overlaps), Decimal(0))
    cum_duration = Decimal(0)
    allocated = Decimal(0)
    shares: list[Decimal] = []
    for index, (_, _, _, duration) in enumerate(overlaps):
        cum_duration += duration
        if index == len(overlaps) - 1:
            target = total_charge
        else:
            target = min(
                total_charge,
                (total_charge * cum_duration / total_duration).quantize(
                    _UNIT_QUANTUM, rounding=ROUND_HALF_UP
                ),
            )
        shares.append(target - allocated)
        allocated = target
    return shares


def _split_provider_bin(
    run_id: str, account: str, item: JSON
) -> tuple[list[JSON], Decimal, Decimal] | None:
    started_at = _finite(item.get("started_at"))
    ended_at = _finite(item.get("ended_at"))
    charged = _number(item.get("charged_units"))
    windows = _parse_windows(item.get("windows"))
    if (
        started_at is None
        or ended_at is None
        or charged is None
        or windows is None
        or ended_at < started_at
    ):
        return None
    overlaps = _window_overlaps(float(started_at), float(ended_at), windows)
    if overlaps is None:
        return None
    total_charge = Decimal(str(charged))
    shares = _allocate_units(total_charge, overlaps)
    slices: list[JSON] = []
    allowance_share = Decimal(0)
    for (reset_start, reset_end, allowance, _), share in zip(
        overlaps, shares, strict=True
    ):
        slices.append(
            {
                "run_id": run_id,
                "account": account,
                "charged_units": float(share),
                "allowance": allowance,
                "reset_start": reset_start,
                "reset_end": reset_end,
                "measured": True,
                "source": "provider",
            }
        )
        allowance_share += share / Decimal(str(allowance))
    return slices, total_charge, allowance_share


def _read_bins(text: str | None) -> list[object] | None:
    if text is None:
        return None
    try:
        payload = as_dict(json.loads(text))
    except ValueError:
        return None
    bins = payload.get("bins") if payload is not None else None
    return cast("list[object]", bins) if isinstance(bins, list) else None


def _collect_bin(
    run_id: str, account: str, raw_bin: object
) -> tuple[list[JSON], Decimal, Decimal] | None:
    item = as_dict(raw_bin)
    if item is None:
        return None
    source = item.get("source")
    if source == "modeled":
        return [], Decimal(0), Decimal(0)
    if source != "provider":
        return None
    return _split_provider_bin(run_id, account, item)


def collect_account_slices(run_id: str, account: str, text: str | None) -> JSON:
    """Attribute metered provider account slices for a run, or mark unmeasured."""
    bins = _read_bins(text)
    if bins is None:
        return _unmeasured(run_id, account)
    slices: list[JSON] = []
    total_units = Decimal(0)
    total_share = Decimal(0)
    for raw_bin in bins:
        split = _collect_bin(run_id, account, raw_bin)
        if split is None:
            return _unmeasured(run_id, account)
        bin_slices, bin_units, bin_share = split
        slices.extend(bin_slices)
        total_units += bin_units
        total_share += bin_share
    if not slices:
        return _unmeasured(run_id, account)
    return {
        "run_id": run_id,
        "account": account,
        "status": MEASURED,
        "measured": True,
        "measured_units": float(total_units),
        "allowance_share": float(total_share),
        "slices": slices,
    }
