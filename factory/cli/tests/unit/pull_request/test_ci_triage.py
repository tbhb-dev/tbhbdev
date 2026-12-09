# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Triage the current head using check runs and one job log."""

import json
from subprocess import CompletedProcess
from typing import TYPE_CHECKING

import pytest

from tbhbdev.pull_request import tools as pr_tools
from tbhbdev.pull_request.command import main

if TYPE_CHECKING:
    from pytest_mock import MockerFixture, MockType

HEAD = "a" * 40
PR = ("gh", "pr", "view", "45", "--json", "headRefOid")
CHECKS = (
    "gh",
    "api",
    f"repos/{{owner}}/{{repo}}/commits/{HEAD}/check-runs?per_page=100",
    "--paginate",
    "--slurp",
)
LOG = ("gh", "run", "view", "--job", "42", "--log")
FAILED = {"id": 42, "name": "formatter", "head_sha": HEAD, "conclusion": "failure"}
OTHER_HEAD = FAILED | {"id": 29, "head_sha": "b" * 40, "name": "build"}
LATER_JOB = FAILED | {"id": 91, "name": "lint"}
SETUP_LOG = "formatter\tSet up ruff\t2026-11-30T18:43:11Z HTTP 500\n"
type GhCases = dict[tuple[str, ...], CompletedProcess[str]]


@pytest.fixture
def gh_cases() -> GhCases:
    return {
        PR: CompletedProcess(PR, 0, json.dumps({"headRefOid": HEAD}), ""),
        CHECKS: CompletedProcess(
            CHECKS,
            0,
            json.dumps(
                [{"check_runs": [OTHER_HEAD, LATER_JOB]}, {"check_runs": [FAILED]}]
            ),
            "",
        ),
        LOG: CompletedProcess(LOG, 0, SETUP_LOG, ""),
    }


@pytest.fixture
def fake_gh(mocker: MockerFixture, gh_cases: GhCases) -> MockType:
    def reply(argv: list[str]) -> CompletedProcess[str]:
        return gh_cases[tuple(argv)]

    mocker.patch.object(pr_tools, "find_tool", autospec=True, return_value="gh")
    return mocker.patch.object(pr_tools, "run", autospec=True, side_effect=reply)


@pytest.mark.parametrize(
    ("reruns", "action"), [(0, "rerun"), (1, "rerun"), (2, "escalate")]
)
def test_triage_setup_fault(
    fake_gh: MockType,
    capsys: pytest.CaptureFixture[str],
    reruns: int,
    action: str,
) -> None:
    assert main(["triage", "45", "--reruns", str(reruns)]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert len(captured.out.splitlines()) == 1
    assert json.loads(captured.out) == {
        "head": HEAD[:8],
        "action": action,
        "text": "check run 42, job formatter: HTTP 500",
    }
    assert [tuple(call.args[0]) for call in fake_gh.call_args_list] == [PR, CHECKS, LOG]


@pytest.mark.usefixtures("fake_gh")
def test_triage_other_failure(
    capsys: pytest.CaptureFixture[str],
    gh_cases: GhCases,
) -> None:
    gh_cases[LOG].stdout = "formatter\tCheck formatting\tERROR: unformatted file\n"
    assert main(["triage", "45"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "head": HEAD[:8],
        "action": "fix",
        "text": "check run 42, job formatter: ERROR: unformatted file",
    }


def test_triage_no_failed_job_at_head(
    fake_gh: MockType,
    capsys: pytest.CaptureFixture[str],
    gh_cases: GhCases,
) -> None:
    gh_cases[CHECKS].stdout = json.dumps(
        [{"check_runs": [OTHER_HEAD, FAILED | {"conclusion": "success"}]}]
    )
    assert main(["triage", "45"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "head": HEAD[:8],
        "action": None,
        "text": "",
    }
    assert [tuple(call.args[0]) for call in fake_gh.call_args_list] == [PR, CHECKS]


@pytest.mark.parametrize("command", [CHECKS, LOG])
@pytest.mark.usefixtures("fake_gh")
def test_triage_fails_on_unreadable_data(
    capsys: pytest.CaptureFixture[str],
    gh_cases: GhCases,
    command: tuple[str, ...],
) -> None:
    gh_cases[command] = CompletedProcess(command, 1, "", "access denied\n")
    with pytest.raises(SystemExit, match="access denied"):
        main(["triage", "45"])
    assert capsys.readouterr().out == ""
