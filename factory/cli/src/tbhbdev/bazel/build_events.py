"""Summarize Bazel's newline-delimited Build Event Protocol JSON."""

import json
import re
from collections import defaultdict
from itertools import chain
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from tbhbdev.support.json import JSON

type Event = JSON

# Number of residual arguments that are target patterns for each command.
PATTERN_LIMITS: dict[str | None, int | None] = {
    "build": None,
    "test": None,
    "coverage": None,
    "fetch": None,
    "mobile-install": None,
    "run": 1,
}


def _number(value: object) -> int | None:
    # Protobuf JSON writes int64 fields as decimal strings.
    return int(cast("int | str", value)) if value is not None else None


def _message(event: Event, field: str) -> Event:
    return cast("Event", event.get(field, {}))


def _cache_counts(actions: Event) -> JSON:
    """Hits and misses; 0 for a field Bazel's proto JSON omits, null with no message."""
    if "actionCacheStatistics" not in actions:
        return {"hits": None, "misses": None}
    cache = _message(actions, "actionCacheStatistics")
    return {"hits": cache.get("hits", 0), "misses": cache.get("misses", 0)}


def _repeated(events: Iterable[Event], field: str) -> Iterable[Event]:
    return chain.from_iterable(
        cast("list[Event]", event.get(field, ())) for event in events
    )


def _collect(groups: defaultdict[str, list[Event]], event: Event, *names: str) -> None:
    for name in names:
        if name in event:
            groups[name].append(_message(event, name))


def _first(events: Iterable[Event]) -> Event:
    return next(iter(events), {})


def _sections(command_lines: Iterable[Event], label: str) -> Iterable[Event]:
    return (
        section
        for section in _repeated(command_lines, "sections")
        if section.get("sectionLabel") == label
    )


def _count(
    tests: list[Event], field: str, matches: Callable[[Event], bool]
) -> int | None:
    results = [matches(test) for test in tests if field in test]
    return sum(results) if results else None


COUNTS_ENV = "TBHBDEV_BAZEL_COUNTS"
COUNTS_SUFFIX = "bazel-counts"
COUNT_KEYS = ("remote_hits", "disk_hits", "executed", "cacheable")


def _action_counts(runners: dict[str, int]) -> dict[str, int | None]:
    """Cache hits and executed actions, without Bazel's internal actions."""
    if not runners:
        return dict.fromkeys(COUNT_KEYS)
    remote = runners.get("remote cache hit", 0)
    disk = runners.get("disk cache hit", 0)
    cacheable = runners.get("total", 0) - runners.get("internal", 0)
    return {
        "remote_hits": remote,
        "disk_hits": disk,
        "executed": cacheable - remote - disk,
        "cacheable": cacheable,
    }


def add_counts(lines: Iterable[str]) -> dict[str, int]:
    """Sum the counts of the summary lines; a line without a count adds nothing."""
    totals = dict.fromkeys(COUNT_KEYS, 0)
    for line in lines:
        try:
            summary = json.loads(line)
        except json.JSONDecodeError:
            continue
        for key in COUNT_KEYS:
            totals[key] += summary.get(key) or 0
    return totals


def summarize(lines: Iterable[str]) -> JSON:
    """Summarize the events available in a complete or interrupted build."""
    groups: defaultdict[str, list[Event]] = defaultdict(list)
    skipped_lines = 0

    for line in lines:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            skipped_lines += 1
            continue

        _collect(
            groups,
            event,
            "started",
            "finished",
            "buildMetrics",
            "structuredCommandLine",
            "testSummary",
        )
        _collect(groups, _message(event, "id"), "pattern", "patternSkipped")

    command = cast("str | None", _first(groups["started"]).get("command"))
    command_lines = {
        line.get("commandLineLabel"): line for line in groups["structuredCommandLine"]
    }
    original = command_lines.get("original", {})
    chunks = _message(_first(_sections([original], "residual")), "chunkList")
    residual = cast("list[str]", chunks.get("chunk", []))
    options = _sections(command_lines.values(), "command options")
    pattern_file = any(
        option.get("optionName") == "target_pattern_file"
        for option in _repeated((_message(s, "optionList") for s in options), "option")
    )

    # Query residuals can contain expressions, and run can pass arguments to a binary.
    residual = residual[: PATTERN_LIMITS.get(command, 0)]
    expanded = list(
        chain.from_iterable(
            cast("list[str]", event.get("pattern", ()))
            for event in groups["pattern"] + groups["patternSkipped"]
        )
    )
    patterns = residual or expanded or None

    wide = any(re.fullmatch(r"(?:@[^/]*//|//)?\.\.\.", p) for p in patterns or ())
    classes = (("wide", wide), ("affected", pattern_file))

    metrics = _first(groups["buildMetrics"])
    timing = _message(metrics, "timingMetrics")
    actions = _message(metrics, "actionSummary")
    cache = _cache_counts(actions)
    runners = {
        runner["name"]: runner["count"]
        for runner in _repeated([actions], "runnerCount")
    }
    exit_code = _message(_first(groups["finished"]), "exitCode")
    code = exit_code.get("code", {"SUCCESS": 0}.get(cast("str", exit_code.get("name"))))
    tests = groups["testSummary"]

    return {
        "command": command,
        "patterns": patterns,
        "class": next((name for name, applies in classes if applies), "narrow"),
        "exit_code": code,
        "wall_ms": _number(timing.get("wallTimeInMs")),
        "analysis_ms": _number(timing.get("analysisPhaseTimeInMs")),
        "execution_ms": _number(timing.get("executionPhaseTimeInMs")),
        "actions_executed": _number(actions.get("actionsExecuted")),
        "runners": runners or None,
        **_action_counts(cast("dict[str, int]", runners)),
        "action_cache_hits": cache["hits"],
        "action_cache_misses": cache["misses"],
        "tests_total": len(tests) or None,
        "tests_cached": _count(
            tests,
            "totalNumCached",
            lambda test: test["totalNumCached"] == test.get("totalRunCount"),
        ),
        "tests_failed": _count(
            tests,
            "overallStatus",
            lambda test: test["overallStatus"] not in {"PASSED", "FLAKY"},
        ),
        "finished": bool(groups["finished"]),
        "skipped_lines": skipped_lines,
    }
