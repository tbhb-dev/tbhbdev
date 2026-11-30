"""Summarizing Bazel build event streams."""

import json
from pathlib import Path

import pytest

from tbhbdev.bazel import build_events

DATA = Path(__file__).with_name("testdata")


def test_cached_run() -> None:
    with (DATA / "cached.jsonl").open(encoding="utf-8") as events:
        assert build_events.summarize(events) == {
            "command": "test",
            "patterns": ["//factory/cli/tests/unit:small"],
            "class": "narrow",
            "exit_code": 0,
            "wall_ms": None,
            "analysis_ms": None,
            "execution_ms": None,
            "actions_executed": 3,
            "runners": {"total": 3, "disk cache hit": 1, "internal": 2},
            "action_cache_hits": 7,
            "action_cache_misses": 3,
            "tests_total": 1,
            "tests_cached": 1,
            "tests_failed": 0,
            "finished": True,
            "skipped_lines": 0,
        }


def test_cold_build() -> None:
    with (DATA / "cold.jsonl").open(encoding="utf-8") as events:
        summary = build_events.summarize(events)

    assert summary["class"] == "wide"
    assert summary["patterns"] == ["//...", "-//factory/experimental/..."]
    assert summary["actions_executed"] == 12
    assert summary["action_cache_hits"] == 0
    assert summary["action_cache_misses"] == 12
    assert summary["wall_ms"] == 810
    assert summary["analysis_ms"] == 430
    assert summary["execution_ms"] == 290
    assert summary["tests_total"] is None


def test_cold_build_reports_zero_hits_not_null() -> None:
    # Bazel's proto JSON omits zero-valued fields; a null would drop the day in Loki.
    with (DATA / "cold.jsonl").open(encoding="utf-8") as events:
        summary = build_events.summarize(events)

    assert summary["action_cache_hits"] == 0
    assert summary["action_cache_misses"] == 12


def test_missing_cache_statistics_stay_null() -> None:
    events = [
        json.dumps({"id": {"buildMetrics": {}}, "buildMetrics": {"actionSummary": {}}})
    ]

    summary = build_events.summarize(events)

    assert summary["action_cache_hits"] is None
    assert summary["action_cache_misses"] is None


def test_failed_build() -> None:
    with (DATA / "failed.jsonl").open(encoding="utf-8") as events:
        summary = build_events.summarize(events)

    assert summary["command"] == "build"
    assert summary["exit_code"] == 1
    assert summary["finished"] is True


def test_interrupted_run() -> None:
    with (DATA / "interrupted.jsonl").open(encoding="utf-8") as events:
        assert build_events.summarize(events) == {
            "command": "test",
            "patterns": ["//factory/..."],
            "class": "narrow",
            "exit_code": None,
            "wall_ms": None,
            "analysis_ms": None,
            "execution_ms": None,
            "actions_executed": None,
            "runners": None,
            "action_cache_hits": None,
            "action_cache_misses": None,
            "tests_total": 1,
            "tests_cached": None,
            "tests_failed": 1,
            "finished": False,
            "skipped_lines": 1,
        }


@pytest.mark.parametrize(
    ("pattern", "expected"),
    [
        ("//...", "wide"),
        ("...", "wide"),
        ("@repo//...", "wide"),
        ("//factory/...", "narrow"),
        ("//factory:tool", "narrow"),
    ],
)
def test_classification(pattern: str, expected: str) -> None:
    event = {"id": {"pattern": {"pattern": [pattern]}}}
    summary = build_events.summarize([json.dumps(event)])

    assert summary["patterns"] == [pattern]
    assert summary["class"] == expected


@pytest.mark.parametrize(
    ("verb", "residual", "expanded", "expected"),
    [
        ("run", ["//factory:tool", "REDACTED"], [], ["//factory:tool"]),
        (
            "cquery",
            ["filter('private text', //factory:tool)"],
            ["//factory:tool"],
            ["//factory:tool"],
        ),
        ("query", ["filter('private text', //factory:tool)"], [], None),
    ],
)
def test_only_target_patterns(
    verb: str, residual: list[str], expanded: list[str], expected: list[str] | None
) -> None:
    section = {"sectionLabel": "residual", "chunkList": {"chunk": residual}}
    events = (
        {"started": {"command": verb}},
        {
            "structuredCommandLine": {
                "commandLineLabel": "original",
                "sections": [section],
            }
        },
        {"id": {"pattern": {"pattern": expanded}}},
    )

    summary = build_events.summarize(map(json.dumps, events))

    assert summary["command"] == verb
    assert summary["patterns"] == expected


def test_empty_stream() -> None:
    summary = build_events.summarize([])

    assert summary["patterns"] is None
    assert summary["class"] == "narrow"
    assert summary["finished"] is False
    assert summary["skipped_lines"] == 0


def test_build_without_targets() -> None:
    lines = [
        '{"started":{"command":"build"}}',
        '{"id":{"pattern":{}},"expanded":{}}',
        '{"id":{"patternSkipped":{}},"expanded":{}}',
        '{"finished":{"exitCode":{"name":"SUCCESS"}}}',
    ]

    summary = build_events.summarize(lines)

    assert summary["command"] == "build"
    assert summary["patterns"] is None
    assert summary["class"] == "narrow"
    assert summary["exit_code"] == 0
