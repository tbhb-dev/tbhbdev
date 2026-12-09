# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import os
import subprocess
import sys

import pytest
lazy from pytest_mock import MockerFixture

from lint.private.review_policy import check_review_policy as checker


@pytest.mark.parametrize("status", [0, 1, 2])
def test_verdict(
    monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture, status: int
) -> None:
    calls: list[tuple[list[str], dict[str, str], bool]] = []

    def run(
        command: list[str], *, check: bool, env: dict[str, str]
    ) -> subprocess.CompletedProcess[str]:
        calls.append((command, env, check))
        return subprocess.CompletedProcess(command, status)

    monkeypatch.setenv("PYTHONPATH", "boot")
    mocker.patch.object(subprocess, "run", autospec=True, side_effect=run)

    assert checker.main(["src", "tree"]) == status
    assert calls[0][0] == [
        sys.executable,
        "-m",
        "tbhbdev",
        "review",
        "policy",
        "check",
        "tree",
    ]
    assert calls[0][1]["PYTHONPATH"].split(os.pathsep) == ["src", "boot"]
    assert calls[0][2] is False


def test_python_path_without_inherited_one(
    monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    seen: list[str] = []
    checks: list[bool] = []

    def run(
        command: list[str], *, check: bool, env: dict[str, str]
    ) -> subprocess.CompletedProcess[str]:
        seen.append(env["PYTHONPATH"])
        checks.append(check)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.delenv("PYTHONPATH", raising=False)
    mocker.patch.object(subprocess, "run", autospec=True, side_effect=run)

    assert checker.main(["src", "tree"]) == 0
    assert seen == ["src"]
    assert checks == [False]
