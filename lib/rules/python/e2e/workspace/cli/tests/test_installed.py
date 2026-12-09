# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import io
import subprocess
import sys
from importlib import metadata

from clipkg import layout
lazy import pytest
lazy from pytest_mock import MockerFixture


def test_the_member_is_installed() -> None:
    assert metadata.version("clipkg") == "0.1.0"


def test_its_console_script_runs() -> None:
    done = subprocess.run(
        ["clipkg-layout"], input="b\n\na\n", capture_output=True, text=True, check=True
    )
    assert done.stdout == "2\n"


def test_main(capsys: pytest.CaptureFixture[str], mocker: MockerFixture) -> None:
    mocker.patch.dict(vars(sys), stdin=io.StringIO("x\n\ny\nz\n"))
    layout.main()
    assert capsys.readouterr().out == "3\n"
