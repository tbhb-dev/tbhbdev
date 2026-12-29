"""Provider usage receipts in the completed run export."""

import json
import time
from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime
from typing import TYPE_CHECKING, cast

import pytest

from tbhbdev.agent import runfiles
from tbhbdev.agent.run_host import completion, execution, harness
from tbhbdev.testing.builders.agent import AFAKT
from tbhbdev.testing.builders.agent_host_example import make_run, preparation

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture

__all__ = ["pytestmark"]
pytestmark = pytest.mark.usefixtures("host_run")

RESET = 1_800_000_000
WINDOWS = [
    {"reset_start": RESET - 18000, "reset_end": RESET, "allowance": 1000},
    {"reset_start": RESET, "reset_end": RESET + 18000, "allowance": 1500},
]


def _finish(tmp_path: Path, **evidence: object) -> dict[str, object]:
    run = make_run(tmp_path)
    run.files.write("log", "tokens used\n54,534\n")
    receipt = {
        "run_id": run.files.name,
        "account": run.request.account,
        "started_at": RESET - 300,
        "ended_at": RESET - 100,
        "charged_units": 101,
        "windows": WINDOWS,
    } | evidence
    run.files.write("provider-usage.json", json.dumps(receipt))
    assert completion.finish(run, None, None, 0) == 0
    return runfiles.latest(run.files.root)[run.files.name]


def test_the_index_marks_a_run_whose_host_is_for_afakt(tmp_path: Path) -> None:
    run = make_run(tmp_path)
    run.host = replace(run.host, afakt=AFAKT)
    assert completion.finish(run, None, None, 0) == 0
    assert runfiles.latest(run.files.root)[run.files.name]["afakt"] is True


def test_provider_receipt_exports_the_charge_and_its_account_allowance(
    tmp_path: Path,
) -> None:
    row = _finish(tmp_path)
    (sl,) = cast("list[dict[str, object]]", row["usage_slices"])
    assert sl == {
        "run_id": row["run"],
        "account": row["account"],
        "units": 101,
        "allowance": 1000,
        "reset_start": RESET - 18000,
        "reset_end": RESET,
        "basis": "measured",
    }


def test_crossing_provider_receipt_exports_reconciled_modeled_bins(
    tmp_path: Path,
) -> None:
    row = _finish(tmp_path, ended_at=RESET + 100)
    before, after = cast("list[dict[str, object]]", row["usage_slices"])
    assert (before["reset_end"], after["reset_start"]) == (RESET, RESET)
    assert (before["allowance"], after["allowance"]) == (1000, 1500)
    assert (before["units"], after["units"]) == (76, 25)
    assert cast("int", before["units"]) + cast("int", after["units"]) == 101
    assert (before["basis"], after["basis"]) == ("modeled", "modeled")


@pytest.mark.parametrize(
    "evidence",
    [
        {"run_id": "some-other-run"},
        {"account": "some-other-account"},
        {"charged_units": None},
        {"started_at": float("inf")},
        {"windows": [{**WINDOWS[0], "allowance": None}]},
        {"ended_at": RESET + 100, "windows": WINDOWS[:1]},
    ],
    ids=[
        "wrong_run",
        "wrong_account",
        "missing_charge",
        "invalid_timestamp",
        "missing_allowance",
        "incomplete_coverage",
    ],
)
def test_incomplete_provider_receipt_is_unmeasured(
    tmp_path: Path, evidence: dict[str, object]
) -> None:
    row = _finish(tmp_path, **evidence)
    (sl,) = cast("list[dict[str, object]]", row["usage_slices"])
    assert sl == {
        "run_id": row["run"],
        "account": row["account"],
        "units": None,
        "allowance": None,
        "reset_start": None,
        "reset_end": None,
        "basis": "unmeasured",
    }


def test_codex_log_and_rollout_without_an_allowance_are_unmeasured(
    tmp_path: Path,
) -> None:
    run = make_run(tmp_path)
    run.started = time.time() - 100
    run.files.write("log", "tokens used\n54,534\n")
    kept = (
        runfiles.state_home(run.home)
        / "tbhbdev/sessions/kept"
        / run.files.name
        / "codex"
    )
    kept.mkdir(parents=True)
    (kept / "rollout-test.jsonl").write_text(
        json.dumps(
            {
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "rate_limits": {
                        "primary": {
                            "window_minutes": 300,
                            "resets_at": int(time.time()) + 100,
                            "used_percent": 20,
                        },
                    },
                },
            }
        )
        + "\n"
    )
    assert completion.finish(run, None, None, 0) == 0
    row = runfiles.latest(run.files.root)[run.files.name]
    (sl,) = cast("list[dict[str, object]]", row["usage_slices"])
    assert (sl["basis"], sl["units"], sl["allowance"]) == ("unmeasured", None, None)


def test_read_tail_bounds_output_and_survives_oserror(tmp_path: Path) -> None:
    sample = tmp_path / "plan.out"
    sample.write_text("x")
    sample.chmod(0o000)
    try:
        assert completion.read_tail(sample, 64) == ""
    finally:
        sample.chmod(0o600)
    sample.write_bytes(b"A" * 100 + b"tail")
    assert completion.read_tail(sample, 10) == "AAAAAAtail"


def test_write_terminal_normalizes_blank_and_long_causes(tmp_path: Path) -> None:
    run = make_run(tmp_path)
    completion.write_terminal(run.files, 7, "   ")
    blank = json.loads(run.files.path("terminal.json").read_text())
    assert datetime.fromisoformat(blank.pop("ended_at")).tzinfo is not None
    assert blank == {"outcome": "failure", "cause": "exit 7", "exit_code": 7}

    completion.write_terminal(run.files, 1, "x" * 5000)
    raw = run.files.path("terminal.json").read_bytes()
    assert len(raw) < 4096
    bounded = json.loads(raw)
    assert bounded["outcome"] == "failure"
    assert bounded["cause"] == "x" * 300
    assert bounded["exit_code"] == 1


def test_split_sub_runs_combine_into_top_level_usage(tmp_path: Path) -> None:
    plan_usage = {
        "input_tokens": 10,
        "output_tokens": 5,
        "total_tokens": 15,
        "cost_usd": 0.5,
        "source": "claude result",
    }
    build_usage = {
        "input_tokens": 20,
        "output_tokens": 10,
        "total_tokens": 30,
        "cost_usd": 0.25,
        "source": "claude result",
    }
    missing = dict.fromkeys(
        ("input_tokens", "output_tokens", "total_tokens", "cost_usd", "source"),
        "not reported",
    )

    def finish_with(sub_runs: list[dict[str, object]]) -> dict[str, object]:
        run = make_run(tmp_path, harness="claude", claude_profile="primary", reason="s")
        run.sub_runs.extend(sub_runs)
        assert completion.finish(run, None, None, 0) == 0
        return runfiles.latest(run.files.root)[run.files.name]

    both = finish_with(
        [
            {"phase": "plan", "model": "opus", "exit_code": 0, "usage": plan_usage},
            {"phase": "build", "model": "sonnet", "exit_code": 0, "usage": build_usage},
        ]
    )
    assert both["usage"] == {
        "input_tokens": 30,
        "output_tokens": 15,
        "total_tokens": 45,
        "cost_usd": 0.75,
        "source": "claude result",
    }
    assert both["runs"] == [
        {"phase": "plan", "model": "opus", "exit_code": 0, "usage": plan_usage},
        {"phase": "build", "model": "sonnet", "exit_code": 0, "usage": build_usage},
    ]

    partial = finish_with(
        [
            {"phase": "plan", "model": "opus", "exit_code": 0, "usage": plan_usage},
            {"phase": "build", "model": "sonnet", "exit_code": 1, "usage": missing},
        ]
    )
    assert partial["usage"] == missing
    partial_runs = cast("list[dict[str, object]]", partial["runs"])
    assert partial_runs[0]["usage"] == plan_usage

    plan_only = finish_with(
        [{"phase": "plan", "model": "opus", "exit_code": 1, "usage": plan_usage}]
    )
    assert plan_only["usage"] == plan_usage


@pytest.mark.parametrize("event_type", [None, "item.started", "item.completed"])
def test_tool_free_codex_checks_output_and_reports_usage(
    tmp_path: Path, mocker: MockerFixture, event_type: str | None
) -> None:
    run = make_run(tmp_path, profile="scratch", repo="", no_tools=True)
    events: list[dict[str, object]] = [
        {"type": "item.completed", "item": {"type": kind}}
        for kind in ("agent_message", "reasoning", "error")
    ]
    if event_type:
        events.append({"type": event_type, "item": {"type": "command_execution"}})
    events.extend(
        {
            "type": "turn.completed",
            "usage": {"input_tokens": n, "cached_input_tokens": 3, "output_tokens": 5},
        }
        for n in (9, 10)
    )
    run.files.write("out", "\n".join(map(json.dumps, events)) + "\n")
    mocker.patch.object(harness, "run_harness", autospec=True, return_value=0)
    rc = execution.run_and_check(run, preparation(run), ExitStack())
    assert rc == int(event_type is not None)
    if event_type:
        assert run.end_reason == (1, "the run used a tool")
        assert run.files.path("log").read_text() == "the run used a tool\n"
    assert completion.run_outcome(run, rc)["usage"] == {
        "input_tokens": 10,
        "output_tokens": 5,
        "total_tokens": 15,
        "source": "codex json",
        "cost_usd": "not reported",
    }


def test_tool_free_claude_accepts_plain_output(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    run = make_run(
        tmp_path,
        profile="scratch",
        repo="",
        no_tools=True,
        harness="claude",
        claude_profile="primary",
        reason="example",
    )
    run.files.write("out", "A plain answer.\n")
    mocker.patch.object(harness, "run_harness", autospec=True, return_value=0)
    assert execution.run_and_check(run, preparation(run), ExitStack()) == 0
