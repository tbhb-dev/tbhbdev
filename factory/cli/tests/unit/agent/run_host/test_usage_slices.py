"""A run's provider usage is cut at each account reset and never overstated."""

# gazelle:include_pytest_conftest false

import json

from tbhbdev.agent.run_host import usage_slices
from tbhbdev.agent.run_host.usage_slices import Window

DAY = 86_400.0
FIRST = Window(start=0.0, end=DAY, allowance=1000)
SECOND = Window(start=DAY, end=2 * DAY, allowance=1500)
UNMEASURED = usage_slices.Slice(
    run_id="run-6",
    account="acct",
    units=None,
    allowance=None,
    reset_start=None,
    reset_end=None,
    basis="unmeasured",
)


def test_a_run_inside_one_window_is_one_measured_slice() -> None:
    (only,) = usage_slices.collect(
        "run-1", "acct", (100.0, 200.0), charged=40, windows=(FIRST, SECOND)
    )

    assert only == usage_slices.Slice(
        run_id="run-1",
        account="acct",
        units=40,
        allowance=1000,
        reset_start=0.0,
        reset_end=DAY,
        basis="measured",
    )


def test_a_run_crossing_a_reset_splits_there_and_the_totals_reconcile() -> None:
    # Three quarters of the run falls before the reset.
    slices = usage_slices.collect(
        "run-2",
        "acct",
        (DAY - 300.0, DAY + 100.0),
        charged=101,
        windows=(FIRST, SECOND),
    )

    before, after = slices
    assert (before.reset_end, after.reset_start) == (DAY, DAY)
    assert (before.allowance, after.allowance) == (1000, 1500)
    assert (before.units, after.units) == (76, 25)
    assert sum(item.units or 0 for item in slices) == 101


def test_split_bins_are_modeled_and_never_count_as_measured() -> None:
    crossing = usage_slices.collect(
        "run-3", "acct", (DAY - 50.0, DAY + 50.0), charged=10, windows=(FIRST, SECOND)
    )
    inside = usage_slices.collect(
        "run-4", "acct", (10.0, 20.0), charged=7, windows=(FIRST, SECOND)
    )

    assert [item.basis for item in crossing] == ["modeled", "modeled"]
    assert usage_slices.measured_units(crossing) == 0
    assert usage_slices.measured_units(crossing + inside) == 7


def test_unavailable_provider_evidence_is_unmeasured_not_zero() -> None:
    (only,) = usage_slices.collect(
        "run-5", "acct", (10.0, 20.0), charged=None, windows=(FIRST,)
    )

    assert (only.units, only.basis) == (None, "unmeasured")
    assert usage_slices.measured_units((only,)) == 0


def test_windows_that_do_not_cover_the_run_leave_it_unmeasured() -> None:
    (only,) = usage_slices.collect(
        "run-6", "acct", (DAY - 10.0, DAY + 10.0), charged=5, windows=(FIRST,)
    )

    assert only == UNMEASURED


def test_overlapping_gap_and_empty_windows_leave_run_unmeasured() -> None:
    overlap = (FIRST, Window(start=DAY / 2, end=2 * DAY, allowance=1500))
    gap = (
        Window(start=0.0, end=50.0, allowance=1000),
        Window(start=60.0, end=120.0, allowance=1500),
    )
    empty = (
        Window(start=100.0, end=100.0, allowance=1000),
        Window(start=200.0, end=100.0, allowance=1000),
    )

    assert usage_slices.collect(
        "run-6", "acct", (10.0, DAY + 10.0), charged=5, windows=overlap
    ) == (UNMEASURED,)
    assert usage_slices.collect(
        "run-6", "acct", (10.0, 100.0), charged=5, windows=gap
    ) == (UNMEASURED,)
    assert usage_slices.collect(
        "run-6", "acct", (10.0, 100.0), charged=5, windows=empty
    ) == (UNMEASURED,)


def _codex_line(
    rate_limits: object,
    *,
    event_type: str = "event_msg",
    payload_type: str = "token_count",
) -> str:
    return json.dumps(
        {
            "type": event_type,
            "payload": {"type": payload_type, "rate_limits": rate_limits},
        }
    )


def test_codex_windows_extracts_single_and_crossing_resets() -> None:
    single = _codex_line(
        {"limit_name": None, "primary": {"window_minutes": 300, "resets_at": 36000}}
    )
    assert usage_slices.codex_windows([single]) == (Window(18000.0, 36000.0, None),)

    lines = [
        _codex_line(
            {"limit_name": None, "primary": {"window_minutes": 300, "resets_at": 18000}}
        ),
        _codex_line(
            {
                "limit_name": "Codex",
                "primary": {"window_minutes": 300, "resets_at": 18000},
            }
        ),
        single,
    ]
    windows = usage_slices.codex_windows(lines)
    assert windows == (Window(0.0, 18000.0, None), Window(18000.0, 36000.0, None))
    slices = usage_slices.collect(
        "run-c", "acct", (17700.0, 18100.0), charged=101, windows=windows
    )
    assert [(s.units, s.basis, s.reset_start, s.reset_end) for s in slices] == [
        (76, "modeled", 0.0, 18000.0),
        (25, "modeled", 18000.0, 36000.0),
    ]
    assert sum(s.units or 0 for s in slices) == 101


def test_codex_windows_selects_shortest_cadence_and_ignores_invalid() -> None:
    both = _codex_line(
        {
            "primary": {"window_minutes": 300, "resets_at": 36000},
            "secondary": {"window_minutes": 10080, "resets_at": 700000},
        }
    )
    assert usage_slices.codex_windows([both]) == (Window(18000.0, 36000.0, None),)

    weekly_only = _codex_line(
        {
            "limit_name": "Codex",
            "secondary": {"window_minutes": 10080, "resets_at": 700000},
        }
    )
    assert usage_slices.codex_windows([weekly_only]) == (
        Window(700000.0 - 7 * DAY, 700000.0, None),
    )

    ignored = [
        "not rate limits at all",
        '{"rate_limits": broken',
        '["rate_limits"]',
        _codex_line(
            {"primary": {"window_minutes": 300, "resets_at": 36000}}, event_type="other"
        ),
        json.dumps({"type": "event_msg", "payload": "rate_limits"}),
        _codex_line(
            {"primary": {"window_minutes": 300, "resets_at": 36000}},
            payload_type="other",
        ),
        _codex_line("rate_limits"),
        _codex_line(
            {
                "limit_name": "Other",
                "primary": {"window_minutes": 300, "resets_at": 36000},
            }
        ),
        _codex_line(
            {
                "primary": "bad",
                "secondary": {"window_minutes": True, "resets_at": 36000},
            }
        ),
        _codex_line({"primary": {"window_minutes": 0, "resets_at": 36000}}),
        _codex_line({"primary": {"window_minutes": 300, "resets_at": True}}),
        _codex_line({"primary": {"window_minutes": 300, "resets_at": -5}}),
    ]
    assert usage_slices.codex_windows(ignored) == ()


def _claude_line(windows: object, *, event_type: str = "rate_limit_event") -> str:
    return json.dumps(
        {"type": event_type, "rate_limit_info": {"unifiedWindows": windows}}
    )


def test_claude_windows_selects_shortest_cadence_and_crossing_resets() -> None:
    both = _claude_line(
        {"five_hour": {"resetsAt": 36000}, "seven_day": {"resetsAt": 700000}}
    )
    assert usage_slices.claude_windows([both]) == (Window(18000.0, 36000.0, None),)

    crossing = [
        _claude_line({"five_hour": {"resetsAt": 18000}}),
        _claude_line({"five_hour": {"reset_time": "1970-01-01T10:00:00Z"}}),
    ]
    assert usage_slices.claude_windows(crossing) == (
        Window(0.0, 18000.0, None),
        Window(18000.0, 36000.0, None),
    )

    weekly_only = _claude_line({"seven_day": {"resetsAt": 700000}})
    assert usage_slices.claude_windows([weekly_only]) == (
        Window(700000.0 - 7 * DAY, 700000.0, None),
    )


def test_claude_windows_ignores_invalid_lines() -> None:
    ignored = [
        "no marker here",
        '{"rate_limit_event": broken',
        '["rate_limit_event"]',
        _claude_line({"five_hour": {"resetsAt": 36000}}, event_type="assistant"),
        json.dumps({"type": "rate_limit_event", "rate_limit_info": "bad"}),
        json.dumps(
            {"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": "bad"}}
        ),
        _claude_line({"five_hour": "bad"}),
        _claude_line({"five_hour": {}}),
        _claude_line({"five_hour": {"resetsAt": False}}),
        _claude_line({"five_hour": {"resetsAt": 0}}),
        _claude_line({"five_hour": {"resetsAt": "not-a-timestamp"}}),
        _claude_line({"five_hour": {"resetsAt": "2026-01-03T05:00:00"}}),
    ]
    assert usage_slices.claude_windows(ignored) == ()
