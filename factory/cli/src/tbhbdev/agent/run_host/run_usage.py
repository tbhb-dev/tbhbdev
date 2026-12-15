"""Read the usage and limit notices a harness wrote in its run output."""

import json
import re
from typing import TYPE_CHECKING

from tbhbdev.agent.model import Harness

if TYPE_CHECKING:
    from collections.abc import Iterable

NOT_REPORTED = "not reported"
LOG_TAIL_BYTES = 8 * 1024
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


def _number(value: object) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        return None
    return value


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


def _claude_counts(
    usage: dict[str, object],
) -> tuple[int | float | None, int | float | None, int | float | None]:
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
    return input_tokens, output_tokens, total


def _sum_counts(values: Iterable[int | float | None]) -> int | float | None:
    numbers = [value for value in values if value is not None]
    return sum(numbers) if numbers else None


def _transcript_entry(
    line: str,
) -> (
    tuple[object, tuple[int | float | None, int | float | None, int | float | None]]
    | None
):
    try:
        record = json.loads(line)
    except ValueError:
        return None
    if not isinstance(record, dict) or record.get("type") != "assistant":
        return None
    message = record.get("message")
    if not isinstance(message, dict):
        return None
    usage = message.get("usage")
    if not isinstance(usage, dict):
        return None
    counts = _claude_counts(usage)
    if counts == (None, None, None):
        return None
    msg_id = message.get("id")
    key: object = msg_id if isinstance(msg_id, str) and msg_id else object()
    return key, counts


def claude_transcript(lines: Iterable[str]) -> dict[str, Value]:
    """Sum token counts from Claude assistant lines, deduplicated by message id."""
    seen: dict[
        object, tuple[int | float | None, int | float | None, int | float | None]
    ] = {}
    for line in lines:
        if "assistant" not in line or "usage" not in line:
            continue
        entry = _transcript_entry(line)
        if entry is not None:
            seen[entry[0]] = entry[1]
    if not seen:
        return unreported()
    entries = seen.values()
    return _record(
        "claude transcript",
        input_tokens=_sum_counts(item[0] for item in entries),
        output_tokens=_sum_counts(item[1] for item in entries),
        total_tokens=_sum_counts(item[2] for item in entries),
    )


def _result(text: str) -> dict[str, Value]:
    try:
        item = json.loads(text)
    except ValueError:
        return unreported()
    usage = item.get("usage") if isinstance(item, dict) else None
    if not isinstance(usage, dict):
        return unreported()
    input_tokens, output_tokens, total = _claude_counts(usage)
    if {input_tokens, output_tokens, total} == {None}:
        return unreported()
    return _record(
        "claude result",
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=total,
        cost_usd=item.get("total_cost_usd"),
    )
