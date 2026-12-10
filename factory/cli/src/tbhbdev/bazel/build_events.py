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


def _json_records(lines: Iterable[str]) -> Iterable[tuple[Event, bool]]:
    """Yield each record and whether its line was malformed."""
    for line in lines:
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            yield {}, True
        else:
            yield record, False


def run_summary(
    lines: Iterable[str],
) -> tuple[dict[str, int], dict[str, object] | None]:
    """Sum cache counts and return the first invocation by its start time."""
    totals = dict.fromkeys(COUNT_KEYS, 0)
    first = None
    first_started = None
    for summary, _ in _json_records(lines):
        for key in COUNT_KEYS:
            totals[key] += cast("int | None", summary.get(key)) or 0
        started = cast("int | None", summary.get("started_ns"))
        if started is not None and (first_started is None or started < first_started):
            first_started = started
            first = {
                key: summary.get(key)
                for key in ("wall_seconds", "server_start_seconds", "analysis_seconds")
            }
    return totals, first


def summarize(lines: Iterable[str]) -> JSON:
    """Summarize the events available in a complete or interrupted build."""
    groups: defaultdict[str, list[Event]] = defaultdict(list)
    skipped_lines = 0

    for event, malformed in _json_records(lines):
        skipped_lines += malformed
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
    sections = _sections(command_lines.values(), "command options")
    options = {
        option.get("optionName"): option.get("optionValue")
        for option in _repeated((_message(s, "optionList") for s in sections), "option")
    }
    startup_ms = _number(options.get("startup_time"))
    # Bazel reports client startup on both cold and warm servers. The restart
    # reason marks invocations in which it started a new server.
    server_start_ms = startup_ms
    if startup_ms is not None and not options.get("restart_reason"):
        server_start_ms = 0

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
    classes = (("wide", wide), ("affected", "target_pattern_file" in options))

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
        "server_start_ms": server_start_ms,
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
