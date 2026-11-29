# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for the size counter's command line and result parsing."""

import json
import subprocess
import sys
from unittest.mock import Mock

import pytest

from tbhbdev.pull_request import size_gate as sg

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
    monkeypatch: pytest.MonkeyPatch,
    failed: str | None,
    tools: dict[str, str],
    default_ref: str | None,
) -> None:
    runner = Mock(
        return_value=subprocess.CompletedProcess(
            [], 0, json.dumps({**GOOD, "failed": failed}), ""
        )
    )
    monkeypatch.setattr(sg.subprocess, "run", runner)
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
        "capture_output": True,
        "text": True,
        "check": False,
    }


@pytest.mark.parametrize("error", [OSError("no bash"), None])
@pytest.mark.parametrize("stderr", ["missing target\n", ""])
def test_counter_errors(
    monkeypatch: pytest.MonkeyPatch, error: OSError | None, stderr: str
) -> None:
    runner = Mock(
        side_effect=error, return_value=subprocess.CompletedProcess([], 2, "", stderr)
    )
    monkeypatch.setattr(sg.subprocess, "run", runner)
    reason = "no bash" if error else (stderr.strip() or "counter exited 2")
    with pytest.raises(sg.SizeCountError, match=reason):
        sg.size_counts("base", "head")


@pytest.mark.parametrize("stdout", ["", "{}\n{}", "not JSON"])
def test_bad_json(monkeypatch: pytest.MonkeyPatch, stdout: str) -> None:
    monkeypatch.setattr(
        sg.subprocess,
        "run",
        Mock(return_value=subprocess.CompletedProcess([], 0, stdout, "")),
    )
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
def test_bad_counts(monkeypatch: pytest.MonkeyPatch, data: object) -> None:
    monkeypatch.setattr(
        sg.subprocess,
        "run",
        Mock(return_value=subprocess.CompletedProcess([], 0, json.dumps(data), "")),
    )
    with pytest.raises(
        sg.SizeCountError, match=r"^counter returned invalid size counts$"
    ):
        sg.size_counts("base", "head")
