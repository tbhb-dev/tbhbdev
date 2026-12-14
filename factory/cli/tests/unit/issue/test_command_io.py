"""Regression tests for GitHub issue writes through the command line."""

import json
from typing import TYPE_CHECKING

import pytest

from tbhbdev import cli
from tbhbdev.content.issue.journal import IssueJournal
from tbhbdev.support.gh_command import GHCommandError

if TYPE_CHECKING:
    from pytest_mock import MockerFixture, MockType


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


class TransitionGitHub:
    def __init__(self, status: str, failure: str) -> None:
        self.status = status
        self.failure = failure
        self.stored_status = {"org": "Before", "project": "Before"}
        self.writes: list[str] = []
        self.field = {
            "id": "F1",
            "name": "Work status",
            "options": [{"name": status, "id": status}],
        }

    def graphql(self, query: str, variables: dict[str, object]) -> dict[str, object]:
        if "issueFields(" in query:
            return {"data": {"organization": {"issueFields": {"nodes": [self.field]}}}}
        if "issueFieldValues(" in query:
            nodes = [
                {"selected": "Ready", "field": {"name": "Readiness"}},
                {
                    "selected": self.stored_status["org"],
                    "field": {"name": "Work status"},
                },
            ]
            return {
                "data": {
                    "repository": {"issue": {"issueFieldValues": {"nodes": nodes}}}
                }
            }
        if "projectItems(" in query:
            page = self._project_page(variables["cursor"])
            return {"data": {"node": {"projectItems": page}}}
        if "setIssueFieldValue" in query:
            assert variables == {
                "issue": "I1",
                "fields": [{"fieldId": "F1", "singleSelectOptionId": self.status}],
            }
            self._write("org")
        else:
            assert "updateProjectV2ItemFieldValue" in query
            assert variables == {
                "project": "P1",
                "item": "ITEM",
                "field": "F2",
                "value": {"singleSelectOptionId": self.status},
            }
            self._write("project")
            if self.failure == "lost reply":
                raise TimeoutError(self.failure)
        return {}

    def _project_page(self, cursor: object) -> dict[str, object]:
        if cursor is None:
            return {
                "nodes": [None],
                "pageInfo": {"hasNextPage": True, "endCursor": "next"},
            }
        assert cursor == "next"
        login = "other" if self.failure == "missing project" else "example"
        return {
            "nodes": [
                {
                    "id": "ITEM",
                    "project": {
                        "id": "P1",
                        "title": "Work",
                        "field": {**self.field, "id": "F2"},
                        "owner": {"login": login},
                    },
                    "fieldValueByName": {"name": self.stored_status["project"]},
                }
            ]
        }

    def _write(self, destination: str) -> None:
        self.writes.append(destination)
        stale = self.failure == f"stale {destination} read-back"
        if not stale or self.writes.count(destination) == 2:
            self.stored_status[destination] = self.status


@pytest.fixture
def transition_github(
    status: str, failure: str, mocker: MockerFixture
) -> tuple[MockType, dict[str, str], list[str], list[str]]:
    api = mocker.patch(
        "tbhbdev.content.issues.GitHubClient", autospec=True
    ).return_value
    issue: dict[str, object] = {
        "state": "open",
        "node_id": "I1",
        "visibility": "private",
        "full_name": "example/demo",
        "id": 3,
    }
    rest_methods: list[str] = []

    def rest(
        method: str, path: str, *_payload: object
    ) -> list[object] | dict[str, object]:
        rest_methods.append(method)
        return [] if "/comments?" in path else issue

    github = TransitionGitHub(status, failure)
    api.rest.side_effect = rest
    api.graphql.side_effect = github.graphql
    return api, github.stored_status, github.writes, rest_methods


TRANSITION = [
    "issue",
    "transition",
    "example/demo#2",
    "--reason",
    "Plan later",
    "--request-id",
    "req",
]


@pytest.mark.usefixtures("private_issue_scans")
@pytest.mark.parametrize(
    ("status", "failure"),
    [
        ("Backlog", ""),
        ("Todo", ""),
        ("In progress", ""),
        ("In review", ""),
        ("In review", "lost reply"),
        ("In review", "stale project read-back"),
        ("In review", "stale org read-back"),
    ],
)
def test_transition_previews_and_returns_a_durable_receipt(
    status: str,
    failure: str,
    transition_github: tuple[MockType, dict[str, str], list[str], list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    api, stored_status, writes, rest_methods = transition_github
    assert cli.main([*TRANSITION, "--status", "Done"]) == 64
    capsys.readouterr()
    argv = [*TRANSITION, "--status", status]
    assert cli.main([*argv, "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["dry_run"] is True
    assert IssueJournal().receipt("req") is None
    assert stored_status == {"org": "Before", "project": "Before"}
    assert set(rest_methods) == {"GET"}

    if failure:
        assert cli.main(argv) == 2
        assert "request ID req" in capsys.readouterr().err
        pending = IssueJournal().receipt("req")
        assert pending is not None
        assert pending.pending_steps == ("set_work_status", "add_comment")
        assert set(rest_methods) == {"GET"}

    assert cli.main(argv) == 0
    assert stored_status == {"org": status, "project": status}
    extra_writes = {
        "stale project read-back": ["project"],
        "stale org read-back": ["org"],
    }
    assert writes == ["org", "project", *extra_writes.get(failure, [])]
    result = json.loads(capsys.readouterr().out)
    receipt = result["receipt"]
    stored = IssueJournal().receipt("req")
    assert stored is not None
    assert (receipt["opaque_marker"], stored.completed_steps) == (
        stored.opaque_marker,
        ("set_work_status", "add_comment"),
    )
    assert receipt["data"]["comment_id"] == 3
    rest_methods.clear()
    api.graphql.reset_mock()
    assert cli.main(argv) == 0
    assert json.loads(capsys.readouterr().out) == result
    api.graphql.assert_not_called()
    assert rest_methods == (["GET"] if status == "In progress" else [])


@pytest.mark.usefixtures("private_issue_scans")
@pytest.mark.parametrize(("status", "failure"), [("In review", "missing project")])
def test_transition_requires_membership_in_the_owners_project(
    status: str,
    transition_github: tuple[MockType, dict[str, str], list[str], list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    _, _, writes, rest_methods = transition_github
    assert cli.main([*TRANSITION, "--status", status]) == 1
    assert "is not on its organization's Work project" in capsys.readouterr().err
    assert not writes
    assert set(rest_methods) == {"GET"}
    assert IssueJournal().receipt("req") is None


@pytest.mark.usefixtures("private_issue_scans")
def test_transition_names_the_error_when_github_is_unreachable_and_writes_nothing(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    api = mocker.patch(
        "tbhbdev.content.issues.GitHubClient", autospec=True
    ).return_value
    api.rest.side_effect = GHCommandError(
        1, ["gh", "api"], "", "error connecting to api.github.com\n"
    )
    argv = ["issue", "transition", "example/demo#2", "--status", "Backlog"]
    assert cli.main([*argv, "--reason", "Plan later", "--request-id", "req"]) == 2
    err = capsys.readouterr().err
    assert "GitHub is unreachable" in err
    assert "error connecting to api.github.com" in err
    assert "(request ID req)" in err
    assert [call.args[0] for call in api.rest.call_args_list] == ["GET"]
    api.graphql.assert_not_called()
    assert IssueJournal().receipt("req") is None
