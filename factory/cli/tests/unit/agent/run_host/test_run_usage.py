"""Usage is parsed from run text, and an absent figure is never a zero."""

# gazelle:include_pytest_conftest false

import json
from typing import cast

import pytest

from tbhbdev.agent.model import Harness
from tbhbdev.agent.run_host import run_usage

NOT_REPORTED = "not reported"
NOTHING = dict.fromkeys(
    ("input_tokens", "output_tokens", "total_tokens", "cost_usd", "source"),
    NOT_REPORTED,
)
# The end of a real codex run log: the harness's last lines, then the launcher's.
CODEX_TAIL = (
    "The SHA-256 pin matches. `bazelisk run //:bazel_env` passed.\n"
    "tokens used\n"
    "54,534\n"
    "bazel shutdown: '/cache/_bazel_agent/19ccccc72632a8222a62005c6113d693' (rc=0)\n"
)
CLAUDE_RESULT = {
    "type": "result",
    "subtype": "success",
    "total_cost_usd": 0.0421,
    "usage": {
        "input_tokens": 120,
        "cache_read_input_tokens": 9000,
        "output_tokens": 45,
    },
}


def test_codex_total_is_read_and_the_rest_is_not_reported() -> None:
    assert run_usage.parse(Harness.CODEX, CODEX_TAIL, "") == NOTHING | {
        "total_tokens": 54534,
        "source": "codex log",
    }


@pytest.mark.parametrize(
    "tail", ["", "no count here\n", 'quoted "3 tokens used",\n', "tokens used\nmany\n"]
)
def test_codex_without_a_count_reports_nothing(tail: str) -> None:
    assert run_usage.parse(Harness.CODEX, tail, "") == NOTHING


def test_claude_result_gives_input_output_and_cost() -> None:
    assert run_usage.parse(Harness.CLAUDE, "", json.dumps(CLAUDE_RESULT)) == {
        "input_tokens": 120,
        "output_tokens": 45,
        "total_tokens": 9165,
        "cost_usd": 0.0421,
        "source": "claude result",
    }


def test_claude_total_counts_the_cache_tokens() -> None:
    usage = {
        "input_tokens": 120,
        "cache_read_input_tokens": 9000,
        "cache_creation_input_tokens": 300,
        "output_tokens": 45,
    }
    text = json.dumps({"type": "result", "usage": usage})
    parsed = run_usage.parse(Harness.CLAUDE, "", text)
    assert (parsed["input_tokens"], parsed["total_tokens"]) == (120, 9465)


def test_claude_total_skips_a_cache_count_that_is_not_a_number() -> None:
    usage = CLAUDE_RESULT["usage"] | {"cache_creation_input_tokens": -5}
    text = json.dumps({"usage": usage})
    assert run_usage.parse(Harness.CLAUDE, "", text)["total_tokens"] == 9165


def test_claude_result_without_cache_tokens_keeps_input_plus_output() -> None:
    usage = {"input_tokens": 120, "output_tokens": 45}
    text = json.dumps({"usage": usage})
    assert run_usage.parse(Harness.CLAUDE, "", text)["total_tokens"] == 165


def test_agy_reports_nothing_even_for_a_result_object() -> None:
    text = json.dumps(CLAUDE_RESULT)
    assert run_usage.parse(Harness.AGY, "", text) == NOTHING


@pytest.mark.parametrize("harness", list(Harness))
@pytest.mark.parametrize(
    "text",
    [
        "",
        "plain answer\n\nVERDICT: GO\n",
        "{not json",
        "[]",
        json.dumps([CLAUDE_RESULT]),
        json.dumps({"event": "step_update"}) + "\n" + json.dumps(CLAUDE_RESULT),
        '{"usage": "x"}',
        '{"type": "result", "usage": {"input_tokens": true, "output_tokens": -1}}',
    ],
)
def test_garbage_reports_nothing_and_never_raises(harness: Harness, text: str) -> None:
    assert run_usage.parse(harness, text, text) == NOTHING


LIMIT_LINE = "You've hit your weekly limit \xb7 resets 3am (UTC)"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (LIMIT_LINE, {"limit": "weekly", "resets": "3am (UTC)"}),
        (f"{LIMIT_LINE}\n", {"limit": "weekly", "resets": "3am (UTC)"}),
        ("You've hit your weekly limit\n", {"limit": "weekly", "resets": None}),
        (
            "You've hit your daily limit \xb7 resets 5pm (UTC)",
            {"limit": "daily", "resets": "5pm (UTC)"},
        ),
    ],
)
def test_limit_notice_reads_kind_and_reset_text(
    text: str, expected: dict[str, str | None]
) -> None:
    assert run_usage.limit_notice(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        "plain answer\n\nVERDICT: GO\n",
        json.dumps({"type": "result", "result": LIMIT_LINE}),
        f"Note:\n{LIMIT_LINE}\n",
        "You've hit your weekly limit \xb7 resets ",
    ],
)
def test_non_notice_output_gives_no_limit_notice(text: str) -> None:
    assert run_usage.limit_notice(text) is None


AGY_QUOTA_LOG = (
    "error: Individual quota reached, Resets in 15m\n"
    'AGY_ERROR RESOURCE_EXHAUSTED (code 429) {"retryable":true}\n'
    "harness exited 3\n"
    "fault publication: nothing to publish\n"
)


def test_limit_notice_reads_reset_from_agy_quota_log() -> None:
    assert run_usage.limit_notice(AGY_QUOTA_LOG) == {
        "limit": "individual",
        "resets": "in 15m",
    }
    assert run_usage.limit_notice("error: Individual quota reached\n") == {
        "limit": "individual",
        "resets": None,
    }


def _win(start: float, end: float, allowance: float) -> dict[str, object]:
    return {"reset_start": start, "reset_end": end, "allowance": allowance}


def _bin(
    start: object,
    end: object,
    units: object,
    windows: object,
    source: str = "provider",
) -> dict[str, object]:
    return {
        "source": source,
        "started_at": start,
        "ended_at": end,
        "charged_units": units,
        "windows": windows,
    }


def _payload(*bins: dict[str, object]) -> str:
    return json.dumps({"bins": list(bins)})


def _unmeasured() -> dict[str, object]:
    return {
        "run_id": "run-1",
        "account": "acct-a",
        "status": "unmeasured",
        "measured": False,
        "measured_units": None,
        "allowance_share": None,
        "slices": [],
    }


def test_single_provider_slice_records_account_allowance_and_bounds() -> None:
    payload = _payload(_bin(100.0, 200.0, 30.0, [_win(0.0, 300.0, 150.0)]))
    assert run_usage.collect_account_slices("run-1", "acct-a", payload) == {
        "run_id": "run-1",
        "account": "acct-a",
        "status": "measured",
        "measured": True,
        "measured_units": 30.0,
        "allowance_share": 0.2,
        "slices": [
            {
                "run_id": "run-1",
                "account": "acct-a",
                "charged_units": 30.0,
                "allowance": 150.0,
                "reset_start": 0.0,
                "reset_end": 300.0,
                "measured": True,
                "source": "provider",
            }
        ],
    }


def test_crossing_run_splits_at_reset_and_reconciles_totals() -> None:
    windows = [
        _win(100.0, 200.0, 400.0),
        _win(0.0, 100.0, 100.0),
        _win(200.0, 300.0, 500.0),
    ]
    exported = run_usage.collect_account_slices(
        "run-2", "acct-b", _payload(_bin(80.0, 140.0, 60.0, windows))
    )
    slices = cast("list[dict[str, object]]", exported["slices"])
    assert (exported["status"], exported["measured"], exported["measured_units"]) == (
        "measured",
        True,
        60.0,
    )
    assert exported["allowance_share"] == pytest.approx(0.3)
    got = [
        (s["charged_units"], s["allowance"], s["reset_start"], s["reset_end"])
        for s in slices
    ]
    assert got == [(20.0, 100.0, 0.0, 100.0), (40.0, 400.0, 100.0, 200.0)]


def test_non_terminating_three_way_split_reconciles_to_exact_total() -> None:
    windows = [_win(0.0, 1.0, 1000.0), _win(1.0, 2.0, 1000.0), _win(2.0, 3.0, 1000.0)]
    exported = run_usage.collect_account_slices(
        "run-3", "acct-c", _payload(_bin(0.0, 3.0, 100.0, windows))
    )
    slices = cast("list[dict[str, float]]", exported["slices"])
    units = [s["charged_units"] for s in slices]
    assert all(u >= 0 for u in units)
    assert units == [33.333333, 33.333334, 33.333333]
    assert sum(units) == pytest.approx(100.0, abs=1e-12)


def test_zero_duration_zero_charge_and_multiple_provider_bins() -> None:
    payload = _payload(
        _bin(100.0, 100.0, 0.0, [_win(0.0, 100.0, 50.0), _win(100.0, 200.0, 100.0)]),
        _bin(100.0, 150.0, 25.0, [_win(100.0, 200.0, 100.0)]),
    )
    exported = run_usage.collect_account_slices("run-4", "acct-d", payload)
    slices = cast("list[dict[str, object]]", exported["slices"])
    assert exported["measured_units"] == 25.0
    assert exported["allowance_share"] == pytest.approx(0.25)
    assert len(slices) == 2
    assert slices[0]["reset_start"] == 100.0


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "",
        "{not json",
        "[]",
        "{}",
        json.dumps({"bins": "bad"}),
        json.dumps({"bins": []}),
        json.dumps({"bins": ["bad"]}),
        _payload({"source": "unknown"}),
        _payload(_bin(10.0, 5.0, 1.0, [_win(0.0, 20.0, 10.0)])),
        _payload(
            _bin(start=True, end=10.0, units=1.0, windows=[_win(0.0, 20.0, 10.0)])
        ),
        _payload(_bin(float("nan"), 10.0, 1.0, [_win(0.0, 20.0, 10.0)])),
        _payload(_bin(0.0, 10.0, -1.0, [_win(0.0, 20.0, 10.0)])),
        _payload(_bin(0.0, 10.0, 1.0, [])),
        _payload(_bin(0.0, 10.0, 1.0, ["bad"])),
        _payload(_bin(0.0, 10.0, 1.0, [_win(10.0, 10.0, 10.0)])),
        _payload(_bin(0.0, 10.0, 1.0, [_win(0.0, 10.0, 0.0)])),
        _payload(_bin(0.0, 20.0, 1.0, [_win(0.0, 12.0, 10.0), _win(10.0, 20.0, 10.0)])),
        _payload(_bin(0.0, 20.0, 1.0, [_win(0.0, 8.0, 10.0), _win(12.0, 20.0, 10.0)])),
        _payload(_bin(0.0, 25.0, 1.0, [_win(0.0, 20.0, 10.0)])),
        _payload(_bin(20.0, 20.0, 0.0, [_win(0.0, 20.0, 10.0)])),
        _payload(
            _bin(0.0, 10.0, 5.0, [_win(0.0, 20.0, 10.0)]),
            _bin(0.0, 10.0, -5.0, [_win(0.0, 20.0, 10.0)]),
        ),
    ],
)
def test_unavailable_or_invalid_provider_evidence_is_unmeasured(
    raw: str | None,
) -> None:
    assert run_usage.collect_account_slices("run-1", "acct-a", raw) == _unmeasured()


def test_modeled_bins_never_count_as_measured() -> None:
    modeled = _bin(0.0, 100.0, 99.0, [_win(0.0, 200.0, 100.0)], source="modeled") | {
        "measured": True
    }
    assert (
        run_usage.collect_account_slices("run-1", "acct-a", _payload(modeled))
        == _unmeasured()
    )
    provider = _bin(0.0, 100.0, 10.0, [_win(0.0, 200.0, 100.0)])
    exported = run_usage.collect_account_slices(
        "run-1", "acct-a", _payload(modeled, provider)
    )
    slices = cast("list[dict[str, object]]", exported["slices"])
    summary = (
        exported["measured"],
        exported["measured_units"],
        exported["allowance_share"],
    )
    assert summary == (True, 10.0, 0.1)
    assert len(slices) == 1
