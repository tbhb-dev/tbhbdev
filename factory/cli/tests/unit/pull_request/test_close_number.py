# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for the issue number argument of tbhbdev issue close."""

from typing import TYPE_CHECKING

import pytest
from unit.pull_request.test_close import ENV
from unit.pull_request.test_close import gh as close_gh

from tbhbdev.pull_request import close

if TYPE_CHECKING:
    from unit.pull_request.test_close import Gh

gh = close_gh


def test_close_issue_accepts_a_hash_number_for_the_named_repo(gh: Gh) -> None:
    gh.view = {"state": "OPEN", "url": "x"}
    argv = ["issue", "close", "#3", "--repo", "example/other", "--reason", "completed"]
    assert close.main(argv, env=ENV) == 0
    pin = ["3", "--repo", "github.com/example/other"]
    assert gh.calls[-1][:5] == ["issue", "close", *pin]


@pytest.mark.parametrize("number", ["0", "#0", "#", "", "#x", "1.5", "-1", "##3"])
def test_close_issue_rejects_a_bad_number(
    number: str, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["issue", "close", number, "--repo", "example/other"]
    with pytest.raises(SystemExit) as exc:
        close.main(argv, env=ENV)
    assert exc.value.code == 2
    assert "expected N or #N" in capsys.readouterr().err
