"""Provider usage receipts in the completed run export."""

import json
import time
from datetime import datetime
from typing import TYPE_CHECKING, cast

import pytest

from tbhbdev.agent import runfiles
from tbhbdev.agent.run_host import completion
from tbhbdev.testing.builders.agent_host_example import make_run

if TYPE_CHECKING:
    from pathlib import Path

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
