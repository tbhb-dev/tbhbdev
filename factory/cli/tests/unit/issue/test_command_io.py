"""Regression tests for GitHub issue writes through the command line."""

import json
from typing import TYPE_CHECKING

import pytest

from tbhbdev import cli
from tbhbdev.content import org_fields
from tbhbdev.content.issue import native_status
from tbhbdev.content.issue.close_status import set_closed_done
from tbhbdev.content.issue.journal import IssueJournal
from tbhbdev.content.issue_client import GitHubClient, IssueRef
from tbhbdev.content.issues import Refused, close_issue
from tbhbdev.support.gh_command import GHCommandError
from tbhbdev.testing.fakes.native_status import status_reply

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
    result = json.loads(out)
    assert result.pop("receipt")["status"] == "completed"
    assert result == {"dry_run": False, "issue": updated}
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


def test_update_resumes_after_lost_reply_with_request_id(
    private_issue_scans: list[tuple[str, str]],
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    title = "Readers can retry reports"
    current = {"state": "open", "version": 3, "title": "Old title"}
    updated = current | {"title": title, "version": 4}
    api = mocker.patch("tbhbdev.issue.command.GitHubClient", autospec=True).return_value
    api.rest.side_effect = [
        current,
        {"visibility": "private", "full_name": "example/demo"},
        TimeoutError("lost reply"),
    ]
    mocker.patch("tbhbdev.issue.title.pr_prose.lint", autospec=True, return_value=[])
    audit = mocker.patch("tbhbdev.content.issue_client.audit", autospec=True)

    upd = ["issue", "update", "example/demo#2", "--title", title, "--if-version", "3"]
    argv = [*upd, "--request-id", "upd-1"]
    assert cli.main(argv) == 2
    assert "(request ID upd-1)" in capsys.readouterr().err
    pending = IssueJournal().receipt("upd-1")
    assert pending is not None
    assert pending.pending_steps == ("update_issue",)
    assert private_issue_scans == [(title, "issue title")]

    api.rest.reset_mock(side_effect=True)
    api.rest.return_value = updated
    assert cli.main(argv) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["receipt"]["status"] == "completed"
    assert result["receipt"]["opaque_marker"] == pending.opaque_marker
    assert result["issue"] == updated
    audit.assert_not_called()
    assert all(call.args[0] == "GET" for call in api.rest.call_args_list)


def test_update_releases_receipt_when_app_token_minting_is_refused(
    private_issue_scans: list[tuple[str, str]],
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    title = "Readers can retry reports"
    current = {"state": "open", "version": 3, "title": "Old title"}
    updated = current | {"title": title, "version": 4}
    api = mocker.patch("tbhbdev.issue.command.GitHubClient", autospec=True).return_value
    api.rest.side_effect = [
        current,
        {"visibility": "private", "full_name": "example/demo"},
        Refused("missing app key"),
    ]
    mocker.patch("tbhbdev.issue.title.pr_prose.lint", autospec=True, return_value=[])
    mocker.patch("tbhbdev.content.issue_client.audit", autospec=True)

    argv = ["issue", "update", "example/demo#2", "--title", title, "--if-version", "3"]
    assert cli.main([*argv, "--request-id", "upd-refused"]) == 1
    assert "missing app key" in capsys.readouterr().err
    assert IssueJournal().receipt("upd-refused") is None

    api.rest.reset_mock(side_effect=True)
    api.rest.side_effect = [
        current,
        {"visibility": "private", "full_name": "example/demo"},
        updated,
    ]
    assert cli.main([*argv, "--request-id", "upd-retry"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["receipt"]["status"] == "completed"
    assert result["issue"] == updated
    assert private_issue_scans == [(title, "issue title"), (title, "issue title")]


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
        self.stored_status = "Before"
        self.writes = 0

    def graphql(self, query: str, variables: dict[str, object]) -> dict[str, object]:
        if "planningStatuses(" in query:
            nodes = {"nodes": [{"id": f"PS_{self.status}", "name": self.status}]}
            return {"data": {"organization": {"planningStatuses": nodes}}}
        if "issueFieldValues(" in query:
            nodes = [{"selected": "Ready", "field": {"name": "Readiness"}}]
            issue = {"issueFieldValues": {"nodes": nodes}}
            return {"data": {"repository": {"issue": issue}}}
        if "projectItems(" in query and (
            reply := status_reply(query, self.stored_status)
        ):
            return reply
        if "setIssueStatus(" not in query:
            issue = {"status": {"id": "PS", "name": self.stored_status}}
            return {"data": {"repository": {"issue": issue}}}
        assert variables == {"issue": "I1", "status": f"PS_{self.status}"}
        self.writes += 1
        if self.failure != "stale read-back" or self.writes == 2:
            self.stored_status = self.status
        if self.failure == "lost reply":
            raise TimeoutError(self.failure)
        return {}


@pytest.fixture
def transition_github(
    status: str, failure: str, mocker: MockerFixture
) -> tuple[MockType, TransitionGitHub, list[str]]:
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
    return api, github, rest_methods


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
        ("In review", "stale read-back"),
    ],
)
def test_transition_previews_and_returns_a_durable_receipt(
    status: str,
    failure: str,
    transition_github: tuple[MockType, TransitionGitHub, list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    api, github, rest_methods = transition_github
    assert cli.main([*TRANSITION, "--status", "Done"]) == 64
    capsys.readouterr()
    argv = [*TRANSITION, "--status", status]
    assert cli.main([*argv, "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["dry_run"] is True
    assert IssueJournal().receipt("req") is None
    assert github.stored_status == "Before"
    assert set(rest_methods) == {"GET"}

    if failure:
        assert cli.main(argv) == 2
        assert "request ID req" in capsys.readouterr().err
        pending = IssueJournal().receipt("req")
        assert pending is not None
        assert pending.pending_steps == ("set_work_status", "add_comment")
        assert set(rest_methods) == {"GET"}

    assert cli.main(argv) == 0
    assert github.stored_status == status
    assert github.writes == (2 if failure == "stale read-back" else 1)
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


class CloseGitHub:
    """Fake GitHub whose native status and Work project Status sync on write."""

    def __init__(self, failure: str) -> None:
        self.failure = failure
        self.state = "open"
        self.patches = 0
        self.status_writes = 0
        self.status = "In review"

    def rest(
        self, method: str, path: str, *_payload: object
    ) -> list[object] | dict[str, object]:
        if "/comments?" in path:
            return []
        if method == "PATCH":
            self.patches += 1
            self.state = "closed"
            if self.failure == "lost reply" and self.patches == 1:
                raise TimeoutError(self.failure)
        return {
            "state": self.state,
            "node_id": "I1",
            "visibility": "private",
            "full_name": "example/demo",
            "id": 3,
            "body": "",
        }

    def graphql(self, query: str, variables: dict[str, object]) -> dict[str, object]:
        if (reply := status_reply(query, self.status)) is not None:
            return reply
        assert variables == {"issue": "I1", "status": "PS_Done"}
        if self.failure == "rate limit" and self.status_writes == 0:
            self.failure = ""
            raise GHCommandError(
                1, ["gh", "api"], "", "gh: API rate limit exceeded (HTTP 429)\n"
            )
        self.status_writes += 1
        if self.failure != "stale read-back" or self.status_writes == 2:
            self.status = "Done"
        return {}


@pytest.mark.usefixtures("private_issue_scans")
@pytest.mark.parametrize("failure", ["", "lost reply", "stale read-back"])
def test_close_sets_done_and_reads_back_org_and_project_status(
    failure: str, mocker: MockerFixture
) -> None:
    github = CloseGitHub(failure)
    api = mocker.patch(
        "tbhbdev.content.issues.GitHubClient", autospec=True
    ).return_value
    api.rest.side_effect = github.rest
    api.graphql.side_effect = github.graphql
    journal = IssueJournal()
    steps = ("close_issue", "set_work_status")

    def close() -> None:
        with journal.request("req"):
            close_issue(IssueRef("example", "demo", 2), "not-planned")

    if failure:
        with pytest.raises((TimeoutError, RuntimeError)) as caught:
            close()
        pending = journal.receipt("req")
        assert pending is not None
        assert pending.pending_steps == steps[failure == "stale read-back" :]
        if failure == "stale read-back":
            assert "read-back failed" in str(caught.value)
            assert "retry with request ID req" in str(caught.value)
    close()
    assert (github.status, github.state) == ("Done", "closed")
    assert github.status_writes == (2 if failure == "stale read-back" else 1)
    assert github.patches == (2 if failure == "lost reply" else 1)
    stored = journal.receipt("req")
    assert stored is not None
    assert stored.completed_steps[-2:] == steps
    assert stored.pending_steps == ()
    close()
    assert (github.status_writes, github.patches) == (
        2 if failure == "stale read-back" else 1,
        2 if failure == "lost reply" else 1,
    )


def test_set_closed_done_sets_the_status_of_an_issue_closed_elsewhere(
    mocker: MockerFixture,
) -> None:
    github = CloseGitHub("")
    api = mocker.create_autospec(GitHubClient, instance=True)
    api.rest.side_effect = github.rest
    api.graphql.side_effect = github.graphql
    set_closed_done(api, IssueRef("example", "demo", 2))
    assert (github.status, github.status_writes) == ("Done", 1)


@pytest.mark.usefixtures("private_issue_scans")
@pytest.mark.parametrize("failure", ["", "lost reply", "rate limit"])
def test_update_to_closed_sets_the_work_status_to_done(
    failure: str, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    github = CloseGitHub(failure)
    api = mocker.patch("tbhbdev.issue.command.GitHubClient", autospec=True).return_value
    api.rest.side_effect = github.rest
    api.graphql.side_effect = github.graphql
    argv = ["issue", "update", "example/demo#2", "--state", "closed"]
    argv = [*argv, "--request-id", "c"]
    if failure:
        assert cli.main(argv) == 2
        assert "(request ID c)" in capsys.readouterr().err
        pending = IssueJournal().receipt("c")
        assert pending is not None
        expected = ("update_issue", "set_work_status")[failure == "rate limit" :]
        assert pending.pending_steps == expected
    assert cli.main(argv) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["receipt"]["completed_steps"] == ["update_issue", "set_work_status"]
    assert (github.state, github.status, github.status_writes, github.patches) == (
        "closed",
        "Done",
        1,
        1,
    )
    assert api.configure.call_args_list == [
        mocker.call("example/demo", projects=True)
    ] * (2 if failure else 1)
    assert cli.main(argv) == 0
    assert json.loads(capsys.readouterr().out) == result


@pytest.mark.usefixtures("private_issue_scans")
def test_close_fails_when_the_project_status_has_not_synced(
    mocker: MockerFixture,
) -> None:
    github = CloseGitHub("")
    api = mocker.patch(
        "tbhbdev.content.issues.GitHubClient", autospec=True
    ).return_value
    api.rest.side_effect = github.rest

    def graphql(query: str, variables: dict[str, object]) -> dict[str, object]:
        if "projectItems(" in query:
            return {"data": {"node": {"projectItems": {"nodes": []}}}}
        return github.graphql(query, variables)

    api.graphql.side_effect = graphql
    with (
        IssueJournal().request("req"),
        pytest.raises(RuntimeError, match=r"Work project Status.*request ID req"),
    ):
        close_issue(IssueRef("example", "demo", 2), "completed")
    assert github.status == "Done"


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


@pytest.mark.usefixtures("private_issue_scans")
def test_transitions_and_closure_sync_project_status(
    mocker: MockerFixture,
) -> None:
    github = TransitionGitHub("Backlog", "")
    ref = IssueRef("example", "demo", 2)
    issue: dict[str, object] = {
        "state": "open",
        "node_id": "I1",
        "visibility": "private",
        "full_name": "example/demo",
        "body": "## Outcome\n\nDone.\n\n## Verification\n\n- Passed\n",
        "id": 3,
    }
    api = mocker.patch(
        "tbhbdev.content.issues.GitHubClient", autospec=True
    ).return_value
    cmd_api = mocker.patch(
        "tbhbdev.issue.command.GitHubClient", autospec=True
    ).return_value

    def rest(
        method: str, path: str, *_args: object
    ) -> list[object] | dict[str, object]:
        if "/comments?" in path:
            return []
        if method == "PATCH":
            issue["state"] = "closed"
            github.stored_status = "Done"
        return issue

    api.rest.side_effect = rest
    api.graphql.side_effect = github.graphql
    cmd_api.rest.side_effect = rest
    cmd_api.graphql.side_effect = github.graphql
    for idx, (status, vault_status) in enumerate(
        [
            ("Backlog", "Draft"),
            ("Todo", "Ready"),
            ("In progress", "In progress"),
            ("In review", "In review"),
        ]
    ):
        github.status = status
        argv = [*TRANSITION[:-1], f"req-{idx}", "--status", status]
        assert cli.main(argv) == 0
        assert native_status.read_status(api, ref) == status
        expected_vault = "Draft" if status == "Backlog" else vault_status
        if status != "Backlog":
            vault = org_fields.read_vault_status(ref, github.stored_status, client=api)
            assert vault == expected_vault
    github.status = "Done"
    close_argv = ["issue", "update", "example/demo#2", "--state", "closed"]
    assert cli.main([*close_argv, "--request-id", "close-1"]) == 0
    assert github.stored_status == "Done"
    assert org_fields.read_vault_status(ref, github.stored_status, client=api) == (
        "Closed"
    )
