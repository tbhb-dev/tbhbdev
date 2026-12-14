"""Regression tests for GitHub issue writes through the command line."""

import json
from typing import TYPE_CHECKING

import pytest

from tbhbdev import cli
from tbhbdev.content.issue.journal import IssueJournal

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

    from tbhbdev.content.issue_client import IssueRef
    from tbhbdev.content.issues import WorkNote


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


def test_reopen_resumes_after_github_applies_the_patch(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    api = mocker.patch("tbhbdev.issue.command.GitHubClient", autospec=True).return_value
    api.rest.side_effect = [
        {"state": "closed", "version": 1},
        TimeoutError("lost reply"),
    ]
    argv = [
        "issue",
        "reopen",
        "example/demo#2",
        "--request-id",
        "retry",
        "--if-version",
        "1",
    ]
    assert cli.main(argv) == 2
    assert "request ID retry" in capsys.readouterr().err
    pending = IssueJournal().receipt("retry")
    assert pending is not None
    assert pending.pending_steps == ("reopen_issue",)

    updated = {"state": "open", "version": 2}
    api.rest.reset_mock(side_effect=True)
    api.rest.return_value = updated
    assert cli.main(argv) == 0
    result = json.loads(capsys.readouterr().out)
    receipt = result["receipt"]
    assert (receipt["completed_steps"], receipt["pending_steps"]) == (
        ["reopen_issue"],
        [],
    )
    assert (result["issue"], receipt["opaque_marker"]) == (
        updated,
        pending.opaque_marker,
    )
    assert cli.main(argv) == 0
    assert json.loads(capsys.readouterr().out) == result
    assert all(call.args[0] == "GET" for call in api.rest.call_args_list)


@pytest.mark.usefixtures("private_issue_scans")
def test_transition_previews_and_returns_a_durable_receipt(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    api = mocker.patch(
        "tbhbdev.content.issues.GitHubClient", autospec=True
    ).return_value
    api.rest.return_value = {
        "state": "open",
        "node_id": "I1",
        "visibility": "private",
        "full_name": "example/demo",
        "id": 3,
    }
    field = {
        "id": "F1",
        "name": "Work status",
        "options": [{"name": "Backlog", "id": "B"}],
    }
    api.graphql.return_value = {
        "data": {"organization": {"issueFields": {"nodes": [field]}}}
    }
    argv = [
        "issue",
        "transition",
        "example/demo#2",
        "--reason",
        "Plan later",
        "--request-id",
        "req",
    ]
    assert cli.main([*argv, "--status", "Done"]) == 64
    capsys.readouterr()
    argv += ["--status", "Backlog"]
    assert cli.main([*argv, "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["dry_run"] is True
    assert IssueJournal().receipt("req") is None
    assert all(call.args[0] == "GET" for call in api.rest.call_args_list)

    assert cli.main(argv) == 0
    result = json.loads(capsys.readouterr().out)
    receipt = result["receipt"]
    stored = IssueJournal().receipt("req")
    assert stored is not None
    assert (receipt["opaque_marker"], stored.completed_steps) == (
        stored.opaque_marker,
        ("set_work_status", "add_comment"),
    )
    assert receipt["data"]["comment_id"] == 3
    api.rest.reset_mock()
    api.graphql.reset_mock()
    assert cli.main(argv) == 0
    assert json.loads(capsys.readouterr().out) == result
    api.graphql.assert_not_called()
    assert all(call.args[0] == "GET" for call in api.rest.call_args_list)


def test_work_note_returns_its_durable_receipt(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    def write(ref: IssueRef, note: WorkNote, *, dry_run: bool) -> dict[str, int]:
        assert not dry_run
        ledger = IssueJournal()
        with ledger.request(note.request[0]):
            receipt = ledger.reserve("digest", ("add_comment",), ref.issue_id)
        ledger.advance(receipt, "add_comment", ref.issue_id, data={"comment_id": 5})
        return {"id": 5}

    mocker.patch(
        "tbhbdev.issue.command.content.add_comment", autospec=True, side_effect=write
    )
    argv = ["issue", "comment", "example/repo#7", "--body", "Note"]
    assert cli.main([*argv, "--request-id", "note"]) == 0
    result = json.loads(capsys.readouterr().out)
    stored = IssueJournal().receipt("note")
    assert stored is not None
    assert result["id"] == 5
    assert result["receipt"]["opaque_marker"] == stored.opaque_marker
    assert result["receipt"]["completed_steps"] == ["add_comment"]
