"""Read the usage and limit notices a harness wrote in its run output."""

import json
import re
from typing import TYPE_CHECKING, cast

from tbhbdev.agent.model import Harness
from tbhbdev.agent.run_host.tool_use import codex_events
from tbhbdev.support.json import as_dict

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

NOT_REPORTED = "not reported"
LOG_TAIL_BYTES = 8 * 1024
_KEYS = ("input_tokens", "output_tokens", "total_tokens", "cost_usd")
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
    numbers = {key: _number(figures.get(key)) for key in _KEYS}
    return {k: NOT_REPORTED if v is None else v for k, v in numbers.items()} | {
        "source": source
    }


def unreported() -> dict[str, Value]:
    return _record(NOT_REPORTED)


def combine(records: Sequence[Mapping[str, Value]]) -> dict[str, Value]:
    """Combine sub-run usage records; any missing figure stays not reported."""
    if not records:
        return unreported()
    figures: dict[str, object] = {}
    for key in _KEYS:
        values = [_number(record.get(key)) for record in records]
        if None not in values:
            figures[key] = sum(cast("list[int | float]", values))
    sources = {record.get("source") for record in records} - {None, NOT_REPORTED}
    only = next(iter(sources)) if figures and len(sources) == 1 else NOT_REPORTED
    source = only if isinstance(only, str) else NOT_REPORTED
    return _record(source, **figures)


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
    reports usage in JSON output or a total in its log. Claude reports a result
    object on the output when it ran with `--output-format json`. Other harnesses
    and output without usage give an all-unreported record.
    """
    if harness is Harness.CODEX:
        if out:
            return _codex_result(out)
        found = _CODEX_TOKENS.findall(log_tail)
        if not found:
            return unreported()
        return _record("codex log", total_tokens=int(found[-1].replace(",", "")))
    if harness is Harness.CLAUDE:
        return _result(out)
    return unreported()


def _codex_result(out: str) -> dict[str, Value]:
    for event in codex_events(reversed(out.splitlines())):
        if event.get("type") == "turn.completed":
            usage = as_dict(event.get("usage")) or {}
            inputs = _number(usage.get("input_tokens"))
            outputs = _number(usage.get("output_tokens"))
            return _record(
                "codex json",
                input_tokens=inputs,
                output_tokens=outputs,
                total_tokens=inputs + outputs
                if inputs is not None and outputs is not None
                else None,
            )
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
