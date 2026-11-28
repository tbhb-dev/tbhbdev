"""Summarize Bazel's newline-delimited Build Event Protocol JSON."""

import json
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable


def _number(value: int | str | None) -> int | None:
    # Protobuf JSON writes int64 fields as decimal strings.
    return int(value) if value is not None else None


def summarize(lines: Iterable[str]) -> dict[str, object]:
    """Summarize the events available in a complete or interrupted build."""
    payloads: dict[str, dict[str, Any]] = {}
    command_lines: list[dict[str, Any]] = []
    tests: list[dict[str, Any]] = []
    expanded_patterns: list[str] = []
    skipped_lines = 0

    for line in lines:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            skipped_lines += 1
            continue

        for name in ("started", "finished", "buildMetrics"):
            if name in event:
                payloads[name] = event[name]

        if "structuredCommandLine" in event:
            command_lines.append(event["structuredCommandLine"])
        if "testSummary" in event:
            tests.append(event["testSummary"])

        event_id = event.get("id", {})
        for name in ("pattern", "patternSkipped"):
            expanded_patterns.extend(event_id.get(name, {}).get("pattern", []))

    sections = [
        (command_line.get("commandLineLabel"), section)
        for command_line in command_lines
        for section in command_line.get("sections", [])
    ]
    residual = next(
        (
            section.get("chunkList", {}).get("chunk")
            for label, section in sections
            if label == "original" and section.get("sectionLabel") == "residual"
        ),
        None,
    )
    pattern_file = any(
        option.get("optionName") == "target_pattern_file"
        for _, section in sections
        if section.get("sectionLabel") == "command options"
        for option in section.get("optionList", {}).get("option", [])
    )
    patterns = residual or expanded_patterns or None
    build_class = None
    if patterns and any(
        pattern in {"//...", "..."}
        or (pattern.startswith("@") and pattern.partition("//")[2] == "...")
        for pattern in patterns
    ):
        build_class = "wide"
    elif pattern_file:
        build_class = "affected"
    elif patterns is not None:
        build_class = "narrow"

    metrics = payloads.get("buildMetrics", {})
    timing = metrics.get("timingMetrics", {})
    actions = metrics.get("actionSummary", {})
    cache = actions.get("actionCacheStatistics", {})
    runners = actions.get("runnerCount")

    exit_code = payloads.get("finished", {}).get("exitCode", {})
    code = 0 if exit_code.get("name") == "SUCCESS" else exit_code.get("code")
    cache_counts = [
        test["totalNumCached"] == test.get("totalRunCount")
        for test in tests
        if "totalNumCached" in test
    ]
    statuses = [test["overallStatus"] for test in tests if "overallStatus" in test]

    return {
        "command": payloads.get("started", {}).get("command"),
        "patterns": patterns,
        "class": build_class,
        "exit_code": code,
        "wall_ms": _number(timing.get("wallTimeInMs")),
        "analysis_ms": _number(timing.get("analysisPhaseTimeInMs")),
        "execution_ms": _number(timing.get("executionPhaseTimeInMs")),
        "actions_executed": _number(actions.get("actionsExecuted")),
        "runners": (
            {runner["name"]: runner["count"] for runner in runners}
            if runners is not None
            else None
        ),
        "action_cache_hits": cache.get("hits"),
        "action_cache_misses": cache.get("misses"),
        "tests_total": len(tests) if tests else None,
        "tests_cached": sum(cache_counts) if cache_counts else None,
        "tests_failed": (
            sum(status not in {"PASSED", "FLAKY"} for status in statuses)
            if statuses
            else None
        ),
        "finished": "finished" in payloads,
        "skipped_lines": skipped_lines,
    }
