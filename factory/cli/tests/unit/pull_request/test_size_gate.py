# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for the size counter's command line and result parsing."""

import json
import sys

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev.pull_request import size_gate as sg


def done(returncode: int, stdout: str = "", stderr: str = "") -> object:
    outcome = sg.process.Outcome.OK if returncode == 0 else sg.process.Outcome.FAILED
    return sg.process.Result(outcome, returncode, stdout.encode(), stderr.encode())


GOOD = {
    "code_lines": 400,
    "code_limit": 400,
    "raw_lines": 1500,
    "raw_limit": 1500,
    "imported_lines": None,
    "failed": None,
    "branch_exempt": False,
}


@pytest.mark.parametrize("failed", [None, "code", "raw"])
@pytest.mark.parametrize("tools", [{}, {"scc": "/tools/scc", "git": "/tools/git"}])
@pytest.mark.parametrize("default_ref", [None, "origin/trunk"])
def test_counts(
    mocker: MockerFixture,
    failed: str | None,
    tools: dict[str, str],
    default_ref: str | None,
) -> None:
    runner = mocker.patch.object(
        sg.process,
        "run",
        autospec=True,
        return_value=done(0, json.dumps({**GOOD, "failed": failed})),
    )
    scc, git = tools.get("scc", "scc"), tools.get("git", "git")
    assert sg.size_counts(
        "origin/main", "HEAD", default_ref=default_ref, scc=scc, git=git
    ) == sg.SizeCounts(400, 400, 1500, 1500, failed)
    assert runner.call_count == 1
    assert runner.call_args.args == (
        [
            "bash",
            str(sg.DATA / "pr-size.sh"),
            "origin/main",
            "HEAD",
            tools.get("scc", "scc"),
            tools.get("git", "git"),
            str(sg.DATA / "pr-size-exempt.txt"),
            default_ref or "",
            sys.executable,
            "",
        ],
    )
    assert runner.call_args.kwargs == {
        "timeout": sg.COUNTER_TIMEOUT,
        "options": None,
    }


def test_counter_runs_in_the_given_environment(
    mocker: MockerFixture,
) -> None:
    runner = mocker.patch.object(
        sg.process, "run", autospec=True, return_value=done(0, json.dumps(GOOD))
    )
    sg.size_counts("base", "head", env={"A": "1"})
    assert runner.call_args.kwargs["options"] == sg.process.Options(env={"A": "1"})


@pytest.mark.parametrize("error", [OSError("no bash"), None])
@pytest.mark.parametrize("stderr", ["missing target\n", ""])
def test_counter_errors(
    mocker: MockerFixture, error: OSError | None, stderr: str
) -> None:
    mocker.patch.object(
        sg.process,
        "run",
        autospec=True,
        side_effect=error,
        return_value=done(2, "", stderr),
    )
    reason = "no bash" if error else (stderr.strip() or "counter exited 2")
    with pytest.raises(sg.SizeCountError, match=reason):
        sg.size_counts("base", "head")


@pytest.mark.parametrize(
    ("outcome", "reason"),
    [
        (sg.process.Outcome.TIMED_OUT, "did not finish within 60 seconds"),
        (sg.process.Outcome.MISSING, "needs bash"),
    ],
)
def test_counter_that_never_finishes_or_starts(
    mocker: MockerFixture, outcome: sg.process.Outcome, reason: str
) -> None:
    result = sg.process.Result(outcome, None, b"", b"")
    mocker.patch.object(sg.process, "run", autospec=True, return_value=result)
    with pytest.raises(sg.SizeCountError, match=reason):
        sg.size_counts("base", "head")


@pytest.mark.parametrize("stdout", ["", "{}\n{}", "not JSON"])
def test_bad_json(mocker: MockerFixture, stdout: str) -> None:
    mocker.patch.object(sg.process, "run", autospec=True, return_value=done(0, stdout))
    with pytest.raises(sg.SizeCountError, match=r"^counter returned invalid JSON$"):
        sg.size_counts("base", "head")


@pytest.mark.parametrize(
    "data",
    [
        None,
        [],
        {},
        *[
            {key: value for key, value in GOOD.items() if key != missing}
            for missing in GOOD
        ],
        *[
            {**GOOD, key: value}
            for key in sg.COUNT_KEYS
            for value in (True, None, "1", 1.0, [0])
        ],
        *[{**GOOD, "failed": value} for value in (True, 0, [0], {"x": 0}, "other")],
    ],
)
def test_bad_counts(mocker: MockerFixture, data: object) -> None:
    mocker.patch.object(
        sg.process, "run", autospec=True, return_value=done(0, json.dumps(data))
    )
    with pytest.raises(
        sg.SizeCountError, match=r"^counter returned invalid size counts$"
    ):
        sg.size_counts("base", "head")
