# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Check close comments with the pinned secret scanner."""

import shutil
from typing import TYPE_CHECKING

import pytest

from tbhbdev.pull_request import close

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture, MockType

REPO = "example/demo"
TRAILER = "Closed-by: worker/example"


@pytest.fixture
def destination(tmp_path: Path, mocker: MockerFixture) -> MockType:
    tool = shutil.which("gitleaks")
    assert tool is not None
    (tmp_path / ".gitleaks.toml").write_text("[extend]\nuseDefault = true\n")
    config = tmp_path / "private.toml"
    config.write_text(
        '[extend]\npath = ".gitleaks.toml"\n'
        '[[rules]]\nid = "tbhb-private-canary"\nregex = "test-canary"\n'
        '[[rules]]\nid = "tailnet-host"\nregex = "test-release-note-only"\n'
    )
    mocker.patch.object(
        close.content.secret_scan, "private_config", autospec=True, return_value=config
    )
    mocker.patch.object(
        close.pr_publish.pr_tools, "root", autospec=True, return_value=tmp_path
    )
    mocker.patch.object(
        close.pr_publish.pr_tools, "find_tool", autospec=True, return_value=tool
    )
    mocker.patch.object(
        close.content, "git", autospec=True, return_value=(0, str(tmp_path))
    )
    mocker.patch.object(close.content, "resolve", autospec=True, return_value=tool)
    client = mocker.create_autospec(close.content.Client, instance=True)
    client.rest.return_value = {"full_name": REPO, "visibility": "public"}
    mocker.patch.object(
        close.content, "resolve_client", autospec=True, return_value=client
    )
    return client


def test_close_comment_refuses_a_secret_before_any_request(
    destination: MockType, mocker: MockerFixture
) -> None:
    token = "ghp_" + "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5"
    lint = mocker.patch.object(close.pr_prose, "lint", autospec=True)

    with pytest.raises(SystemExit, match="rule github-pat on line 1") as error:
        close.close_comment(token, "", TRAILER, REPO)

    assert token not in str(error.value)
    lint.assert_not_called()
    assert destination.mock_calls == []


def test_close_comment_refuses_a_vale_error_before_any_request(
    destination: MockType, mocker: MockerFixture
) -> None:
    lint = mocker.patch.object(
        close.pr_prose,
        "lint",
        autospec=True,
        return_value=[(1, "vale ai-tells.Phrase: avoid this")],
    )

    with pytest.raises(SystemExit, match=r"line 1: vale ai-tells\.Phrase"):
        close.close_comment("Done.", "", TRAILER, REPO)

    assert lint.call_args.kwargs["vale_only"] is True
    assert destination.mock_calls == []


def test_close_comment_applies_public_scan_rules_after_lookup(
    destination: MockType, mocker: MockerFixture
) -> None:
    problems: list[tuple[int, str]] = []
    lint = mocker.patch.object(
        close.pr_prose, "lint", autospec=True, return_value=problems
    )

    with pytest.raises(SystemExit, match="rule tailnet-host on line 1"):
        close.close_comment("test-release-note-only", "", TRAILER, REPO)

    lint.assert_called_once()
    assert [(call[0], call.args) for call in destination.mock_calls] == [
        ("rest", ("GET", f"/repos/{REPO}"))
    ]
