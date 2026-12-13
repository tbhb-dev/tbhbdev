"""Regression tests for GitHub issue writes through the command line."""

import json
from typing import TYPE_CHECKING

import pytest

from tbhbdev import cli

if TYPE_CHECKING:
    from pytest_mock import MockerFixture


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (
            ["update", "example/demo#2", "--state", "closed", "--if-version", "2"],
            "version mismatch: expected 2, got 3",
        ),
        (["reopen", "example/demo#2"], "issue example/demo#2 is already open"),
    ],
)
def test_github_write_refusals_do_not_patch_or_audit(
    argv: list[str],
    message: str,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    api = mocker.patch("tbhbdev.issue.command.GitHubClient", autospec=True).return_value
    api.rest.return_value = {"state": "open", "version": 3}
    audit = mocker.patch("tbhbdev.content.issue_client.audit", autospec=True)

    assert cli.main(["issue", *argv]) == 1
    assert capsys.readouterr() == ("", f"tbhbdev issue: {message}\n")
    api.rest.assert_called_once_with("GET", "/repos/example/demo/issues/2")
    audit.assert_not_called()


def test_github_title_update_lints_scans_and_patches(
    private_issue_scans: list[tuple[str, str]],
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    title = "Readers can retry reports"
    path = "/repos/example/demo/issues/2"
    current = {"state": "open", "version": 3, "title": "Old title"}
    updated = current | {"title": title}
    api = mocker.patch("tbhbdev.issue.command.GitHubClient", autospec=True).return_value
    api.rest.side_effect = [
        current,
        {"visibility": "private", "full_name": "example/demo"},
        updated,
    ]
    lint = mocker.patch(
        "tbhbdev.issue.title.pr_prose.lint", autospec=True, return_value=[]
    )
    audit = mocker.patch("tbhbdev.content.issue_client.audit", autospec=True)

    argv = ["issue", "update", "example/demo#2", "--title", title, "--if-version", "3"]
    assert cli.main(argv) == 0
    out, err = capsys.readouterr()
    assert err == ""
    assert json.loads(out) == {"dry_run": False, "issue": updated}
    lint.assert_called_once_with([title], 1, vale_only=True)
    assert private_issue_scans == [(title, "issue title")]
    assert api.rest.call_args_list == [
        mocker.call("GET", path),
        mocker.call("GET", "/repos/example/demo"),
        mocker.call("PATCH", path, {"title": title}),
    ]
    audit.assert_called_once()
    ref, verb, result = audit.call_args.args
    assert (ref.path, verb, result) == (path, "update", "pass")
