# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import subprocess
import sys
from runpy import run_path

import pytest
lazy from pytest_mock import MockerFixture

from lint import cspell_advisory

UNKNOWN = b"file.md:1:1 - Unknown word (adrs)\n"
FORBIDDEN = b"file.md:1:6 - Forbidden word (example)\n"
OTHER = b"file.md:1:6 - Any other issue\n"
CHECKED = b"CSpell: Files checked: 1, Issues found: 0\n"
ZERO_FILES = b"CSpell: Files checked: 0, Issues found: 0\n"
WARNING = b"cspell: warning: 1 unknown word found; advisory, not failing\n"
MULTIPLE_WARNING = b"cspell: warning: 2 unknown words found; advisory, not failing\n"


@pytest.mark.parametrize(
    ("status", "output", "expected"),
    [
        (1, (UNKNOWN, CHECKED), (0, WARNING)),
        (1, (UNKNOWN, UNKNOWN), (0, MULTIPLE_WARNING)),
        (1, (FORBIDDEN, CHECKED), (1, b"")),
        (1, (UNKNOWN, FORBIDDEN), (1, b"")),
        (1, (UNKNOWN + OTHER, CHECKED), (1, b"")),
        (1, (b"", CHECKED), (1, b"")),
        (0, (b"", CHECKED), (0, b"")),
        (0, (b"", ZERO_FILES), (1, b"")),
        (1, (UNKNOWN, ZERO_FILES), (1, b"")),
        (2, (UNKNOWN, CHECKED), (2, b"")),
    ],
)
def test_cspell_result(
    status: int,
    output: tuple[bytes, bytes],
    expected: tuple[int, bytes],
    mocker: MockerFixture,
    capsysbinary: pytest.CaptureFixture[bytes],
) -> None:
    stdout, stderr = output
    expected_status, warning = expected
    args = ["--no-progress", "--", "path with spaces.md"]
    command = ["cspell", *args]
    run = mocker.patch.object(
        subprocess,
        "run",
        autospec=True,
        return_value=subprocess.CompletedProcess(command, status, stdout, stderr),
    )
    mocker.patch.object(sys, "argv", new=["cspell_advisory.py", *args])

    with pytest.raises(SystemExit) as exited:
        run_path(cspell_advisory.__file__, run_name="__main__")

    assert exited.value.code == expected_status

    run.assert_called_once_with(command, capture_output=True, check=False)
    captured = capsysbinary.readouterr()
    assert captured.out == stdout
    assert captured.err == stderr + warning
