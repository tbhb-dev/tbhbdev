"""Regression tests for GitHub issue writes through the command line."""

import fcntl
import json
import os
import shlex
from typing import TYPE_CHECKING
lazy from pathlib import Path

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


def _busy(path: Path) -> bool:
    with path.open("r+b") as fh:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


@pytest.mark.parametrize("error", [TimeoutError("lost"), Refused("missing key")])
def test_update_retry_and_refusal_recovery(
    error: Exception,
    private_issue_scans: list[tuple[str, str]],
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    title = "Readers can retry reports"
    cur = {"state": "open", "version": 3, "title": "Old title"}
    upd = cur | {"title": title, "version": 4}
    priv = {"visibility": "private", "full_name": "example/demo"}
    p = mocker.patch
    api = p("tbhbdev.issue.command.GitHubClient", autospec=True).return_value
    replies: list[object] = [cur, priv, error]

    def rest(method: str, path: str, *_payload: object) -> object:
        if method == "GET" and path.endswith("/issues/2"):
            assert sum(_busy(x) for x in IssueJournal().root.glob("lock-*.lock")) == 2
        if isinstance(reply := replies.pop(0), Exception):
            raise reply
        return reply

    api.rest.side_effect = rest
    p("tbhbdev.issue.title.pr_prose.lint", autospec=True, return_value=[])
    audit = p("tbhbdev.content.issue_client.audit", autospec=True)
    argv = ["issue", "update", "example/demo#2", "--title", title, "--if-version", "3"]
    refused = isinstance(error, Refused)
    assert cli.main([*argv, "--request-id", "u1"]) == 1 + (not refused)
    assert ("missing key" if refused else "(request ID u1)") in capsys.readouterr().err
    pending = IssueJournal().receipt("u1")
    assert (pending is None) is refused
    api.rest.reset_mock()
    replies[:] = [cur, priv, upd] if refused else [upd]
    assert cli.main([*argv, "--request-id", "u2" if refused else "u1"]) == 0
    res = json.loads(capsys.readouterr().out)
    r = res["receipt"]
    assert (r["status"], res["issue"]) == ("completed", upd)
    if refused:
        assert private_issue_scans == [(title, "issue title")] * 2
        return
    assert pending is not None
    assert pending.pending_steps == ("update_issue",)
    assert r["opaque_marker"] == pending.opaque_marker
    audit.assert_not_called()
    assert all(call.args[0] == "GET" for call in api.rest.call_args_list)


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
    assert pending.pending_steps == ("reopen_issue", "set_work_status")

    updated = {"state": "open", "version": 2, "node_id": "I1"}
    github = TransitionGitHub("Backlog", "")
    api.graphql.side_effect = github.graphql
    api.rest.reset_mock(side_effect=True)
    api.rest.return_value = updated
    assert cli.main(argv) == 0
    result = json.loads(capsys.readouterr().out)
    receipt = result["receipt"]
    assert (receipt["completed_steps"], receipt["pending_steps"]) == (
        ["reopen_issue", "set_work_status"],
        [],
    )
    assert (result["issue"], receipt["opaque_marker"]) == (
        updated,
        pending.opaque_marker,
    )
    assert cli.main(argv) == 0
    assert json.loads(capsys.readouterr().out) == result
    assert all(call.args[0] == "GET" for call in api.rest.call_args_list)
    assert (github.stored_status, github.project_status) == ("Backlog", "Backlog")


def _project_reply(current: str, target: str) -> dict[str, object]:
    work = {
        "id": "I-work",
        "project": {
            "id": "P-work",
            "title": "Work",
            "field": {
                "id": "F-status",
                "options": [{"id": f"opt-{target}", "name": target}],
            },
        },
        "fieldValueByName": {"name": current},
    }
    return {"data": {"node": {"projectItems": {"nodes": [work]}}}}


class TransitionGitHub:
    def __init__(self, status: str, failure: str) -> None:
        self.status = status
        self.failure = failure
        self.stored_status = "Before"
        self.project_status = "Before"
        self.writes = 0
        self.project_writes = 0

    def graphql(self, query: str, variables: dict[str, object]) -> dict[str, object]:
        if "planningStatuses(" in query:
            nodes = {"nodes": [{"id": f"PS_{self.status}", "name": self.status}]}
            return {"data": {"organization": {"planningStatuses": nodes}}}
        if "issueFieldValues(" in query:
            nodes = [{"selected": "Ready", "field": {"name": "Readiness"}}]
            issue = {"issueFieldValues": {"nodes": nodes}}
            return {"data": {"repository": {"issue": issue}}}
        if "projectItems(" in query:
            return _project_reply(self.project_status, self.status)
        if "updateProjectV2ItemFieldValue(" in query:
            assert variables == {
                "project": "P-work",
                "item": "I-work",
                "field": "F-status",
                "value": {"singleSelectOptionId": f"opt-{self.status}"},
            }
            self.project_status = self.status
            self.project_writes += 1
            if self.failure == "lost project reply":
                raise TimeoutError(self.failure)
            return {}
        if (reply := status_reply(query, self.stored_status)) is not None:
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
        ("In review", "lost project reply"),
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
    assert github.project_writes == 1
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
    ref = IssueRef("example", "demo", 2)
    assert native_status.read_status(api, ref) == status
    project_status = native_status.read_project_status(api, "I1")
    assert project_status == status
    exp, vault = {"Todo": "Ready"}.get(status, status), org_fields.read_vault_status
    if exp != "Backlog":
        assert vault(ref, project_status, client=api) == exp


_CLOSE_REASON_TO_STATUS = {
    "completed": ("Done", "COMPLETED"),
    "not_planned": ("Not planned", "NOT_PLANNED"),
    "duplicate": ("Duplicate", "DUPLICATE"),
}
_STATUS_TO_REASON = dict(_CLOSE_REASON_TO_STATUS.values())


class CloseGitHub:
    """Fake GitHub whose native status, stateReason, and Work Status sync on write."""

    def __init__(self, failure: str, *, auto_status: bool = False) -> None:
        self.failure = failure
        self.auto_status = auto_status
        self.state = "open"
        self.state_reason: str | None = None
        self.patches = 0
        self.status_writes = 0
        self.status = "In review"
        self.project_status = self.status

    def rest(
        self, method: str, path: str, payload: dict[str, object] | None = None
    ) -> list[object] | dict[str, object]:
        if "/comments?" in path:
            return []
        if method == "PATCH":
            self.patches += 1
            self.state = "closed"
            reason = str((payload or {}).get("state_reason", "completed"))
            status, gql_reason = _CLOSE_REASON_TO_STATUS[reason]
            self.state_reason = gql_reason
            if self.auto_status:
                self.status = status
                self.project_status = status
            if self.failure == "lost reply" and self.patches == 1:
                raise TimeoutError(self.failure)
        return {
            "state": self.state,
            "state_reason": (self.state_reason or "").lower() or None,
            "node_id": "I1",
            "visibility": "private",
            "full_name": "example/demo",
            "id": 3,
            "body": "",
        }

    def graphql(self, query: str, variables: dict[str, object]) -> dict[str, object]:
        if "projectItems(" in query:
            return _project_reply(self.project_status, self.status)
        if "updateProjectV2ItemFieldValue(" in query:
            self.project_status = self.status
            return {}
        reason = (
            "COMPLETED"
            if self.failure == "wrong state_reason"
            or (self.failure == "stale state_reason" and self.status_writes > 0)
            else self.state_reason
        )
        if (reply := status_reply(query, self.status, reason)) is not None:
            return reply
        target = str(variables["status"]).removeprefix("PS_")
        assert variables == {"issue": "I1", "status": f"PS_{target}"}
        if self.failure == "rate limit" and self.status_writes == 0:
            self.failure = ""
            raise GHCommandError(1, ["gh"], "", "gh: rate limit (HTTP 429)\n")
        self.status_writes += 1
        if self.failure != "stale read-back" or self.status_writes == 2:
            self.status = target
            self.state_reason = _STATUS_TO_REASON[target]
            if self.failure != "stale project":
                self.project_status = target
        return {}


@pytest.mark.usefixtures("private_issue_scans")
@pytest.mark.parametrize(
    "failure", ["", "lost reply", "stale read-back", "stale project"]
)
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

    if failure in {"lost reply", "stale read-back"}:
        with pytest.raises((TimeoutError, RuntimeError)) as caught:
            close()
        pending = journal.receipt("req")
        assert pending is not None
        assert pending.pending_steps == steps[failure == "stale read-back" :]
        if failure == "stale read-back":
            assert "read-back failed" in str(caught.value)
            assert "retry with request ID req" in str(caught.value)
    close()
    assert (github.status, github.state, github.state_reason) == (
        "Not planned",
        "closed",
        "NOT_PLANNED",
    )
    assert github.status_writes == (2 if failure == "stale read-back" else 1)
    assert native_status.read_project_status(api, "I1") == "Not planned"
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


@pytest.mark.usefixtures("private_issue_scans")
@pytest.mark.parametrize(
    ("reason", "expected_status", "expected_reason"),
    [
        ("completed", "Done", "COMPLETED"),
        ("not-planned", "Not planned", "NOT_PLANNED"),
        ("duplicate", "Duplicate", "DUPLICATE"),
    ],
)
def test_close_preserves_state_reason_and_sets_matching_native_status(
    reason: str,
    expected_status: str,
    expected_reason: str,
    mocker: MockerFixture,
) -> None:
    github = CloseGitHub("")
    api = mocker.patch(
        "tbhbdev.content.issues.GitHubClient", autospec=True
    ).return_value
    api.rest.side_effect = github.rest
    api.graphql.side_effect = github.graphql
    close_issue(IssueRef("example", "demo", 2), reason)
    assert (github.state, github.status, github.state_reason) == (
        "closed",
        expected_status,
        expected_reason,
    )
    assert github.status_writes == 1


@pytest.mark.usefixtures("private_issue_scans")
@pytest.mark.parametrize(
    ("failure", "error_type"),
    [("wrong state_reason", Refused), ("stale state_reason", RuntimeError)],
)
def test_close_fails_when_state_reason_mismatches_on_read_back(
    failure: str, error_type: type[RuntimeError], mocker: MockerFixture
) -> None:
    github = CloseGitHub(failure)
    api = mocker.patch(
        "tbhbdev.content.issues.GitHubClient", autospec=True
    ).return_value
    api.rest.side_effect = github.rest
    api.graphql.side_effect = github.graphql
    with (
        IssueJournal().request("req"),
        pytest.raises(
            error_type, match=r"state_reason.*NOT_PLANNED.*COMPLETED.*request ID req"
        ),
    ):
        close_issue(IssueRef("example", "demo", 2), "not-planned")


@pytest.mark.usefixtures("private_issue_scans")
def test_close_skips_status_write_when_close_already_synced_native_status(
    mocker: MockerFixture,
) -> None:
    github = CloseGitHub("", auto_status=True)
    api = mocker.patch(
        "tbhbdev.content.issues.GitHubClient", autospec=True
    ).return_value
    api.rest.side_effect = github.rest
    api.graphql.side_effect = github.graphql
    close_issue(IssueRef("example", "demo", 2), "duplicate")
    assert (github.state, github.status, github.state_reason) == (
        "closed",
        "Duplicate",
        "DUPLICATE",
    )
    assert github.status_writes == 0


@pytest.mark.usefixtures("private_issue_scans")
@pytest.mark.parametrize(
    ("new_status", "new_reason", "match"),
    [
        ("Duplicate", "DUPLICATE", r"state_reason.*NOT_PLANNED.*DUPLICATE"),
        ("In review", None, r"state_reason.*NOT_PLANNED.*None"),
    ],
)
def test_resume_not_planned_receipt_refuses_reclassified_or_missing_reason(
    new_status: str,
    new_reason: str | None,
    match: str,
    mocker: MockerFixture,
) -> None:
    github = CloseGitHub("rate limit")
    api = mocker.patch(
        "tbhbdev.content.issues.GitHubClient", autospec=True
    ).return_value
    api.rest.side_effect = github.rest
    api.graphql.side_effect = github.graphql
    journal = IssueJournal()

    def close() -> None:
        with journal.request("req"):
            close_issue(IssueRef("example", "demo", 2), "not-planned")

    with pytest.raises(GHCommandError):
        close()
    pending = journal.receipt("req")
    assert pending is not None
    assert pending.pending_steps == ("set_work_status",)
    assert (github.patches, github.status_writes) == (1, 0)

    github.status = new_status
    github.state_reason = new_reason
    with pytest.raises(Refused, match=match):
        close()
    assert (github.patches, github.status_writes) == (1, 0)
    assert (github.state, github.status, github.state_reason) == (
        "closed",
        new_status,
        new_reason,
    )
    preserved = journal.receipt("req")
    assert preserved is not None
    assert preserved.pending_steps == ("set_work_status",)


def test_set_closed_done_sets_the_status_of_an_issue_closed_elsewhere(
    mocker: MockerFixture,
) -> None:
    github = CloseGitHub("")
    github.state = "closed"
    github.state_reason = "COMPLETED"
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
    upd = ["issue", "update", "example/demo#2", "--state", "closed"]
    argv = [*upd, "--request-id", "c"]
    steps = ("update_issue", "set_work_status")
    if failure:
        assert cli.main(argv) == 2
        assert "(request ID c)" in capsys.readouterr().err
        pending = IssueJournal().receipt("c")
        assert pending is not None
        assert pending.pending_steps == steps[failure == "rate limit" :]
    assert cli.main(argv) == 0
    res = json.loads(capsys.readouterr().out)
    assert res["receipt"]["completed_steps"] == list(steps)
    assert (github.state, github.status) == ("closed", "Done")
    assert (github.status_writes, github.patches) == (1, 1)
    cfg = mocker.call("example/demo", projects=True)
    assert api.configure.call_args_list == [cfg] * (1 + bool(failure))
    assert cli.main(argv) == 0
    assert json.loads(capsys.readouterr().out) == res
    ref = IssueRef("example", "demo", 2)
    assert org_fields.read_vault_status(ref, github.status, client=api) == "Closed"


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


_POSTING = (
    "LLM harness=claude-code:2.1.0;model=anthropic:m1;"
    "session=sha-256-64:aaaaaaaaaaaaaaaa"
)
_UNREACHABLE_REQUEST_ID = "0194b1e8-1234-7234-8234-123456789abc"


@pytest.fixture
def unreachable_gh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> tuple[Path, Path, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh_log = tmp_path / "gh.log"
    gh_stub = bin_dir / "gh"
    gh_stub.write_text(
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$*\" >> {shlex.quote(str(gh_log))}\n"
        "printf '%s\\n' 'error connecting to api.github.com: dial tcp "
        "127.0.0.1:443: connect: connection refused' >&2\n"
        "exit 1\n",
        encoding="utf-8",
    )
    gh_stub.chmod(0o700)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GH_CONFIG_DIR"):
        monkeypatch.delenv(key, raising=False)
    journal_dir = tmp_path / "journal"
    audit_log = tmp_path / "audit.jsonl"
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(journal_dir))
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(audit_log))
    mocker.patch(
        "tbhbdev.pull_request.attribution.posting_value",
        autospec=True,
        return_value=_POSTING,
    )
    return journal_dir, audit_log, gh_log


@pytest.mark.parametrize("as_json", [False, True])
def test_create_fails_with_named_error_and_no_journal_when_github_is_unreachable(
    unreachable_gh: tuple[Path, Path, Path],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    as_json: bool,
) -> None:
    journal_dir, audit_log, gh_log = unreachable_gh
    body = tmp_path / "body.md"
    body.write_text("criteria:\n- Reports reach every team\n", encoding="utf-8")
    argv = [
        "issue",
        "create",
        "--repo",
        "tbhb-dev/work-private",
        "--type",
        "Chore",
        "--title",
        "Deliver weekly reports",
        "--body-file",
        str(body),
        "--request-id",
        _UNREACHABLE_REQUEST_ID,
        *(["--json"] if as_json else []),
    ]
    assert cli.main(argv) == 1
    captured = capsys.readouterr()
    assert "GitHub is unreachable" in captured.err
    assert "gh failed (exit 1)" in captured.err
    assert "connection refused" in captured.err
    assert not journal_dir.exists()
    assert not audit_log.exists()
    if as_json:
        receipt = json.loads(captured.out)
        assert receipt["issue_id"] is None
        assert receipt["completed_steps"] == []
    else:
        assert captured.out == ""
    assert IssueJournal().receipt(_UNREACHABLE_REQUEST_ID) is None
    assert gh_log.read_text(encoding="utf-8").splitlines() == [
        "api --method GET /repos/tbhb-dev/work-private"
    ]


def test_issue_close_fails_with_named_error_when_github_is_unreachable(
    unreachable_gh: tuple[Path, Path, Path],
) -> None:
    journal_dir, audit_log, gh_log = unreachable_gh
    with pytest.raises(SystemExit) as caught:
        cli.main(
            [
                "issue",
                "close",
                "2",
                "--repo",
                "tbhb-dev/work-private",
                "--reason",
                "completed",
            ]
        )
    message = str(caught.value.code)
    assert "cannot read issue 2" in message
    assert "connection refused" in message
    assert not journal_dir.exists()
    assert not audit_log.exists()
    calls = gh_log.read_text(encoding="utf-8").splitlines()
    assert len(calls) == 1
    assert calls[0].startswith("issue view 2 ")


def test_issue_update_closed_fails_when_github_is_unreachable(
    unreachable_gh: tuple[Path, Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    journal_dir, audit_log, gh_log = unreachable_gh
    assert (
        cli.main(["issue", "update", "tbhb-dev/work-private#2", "--state", "closed"])
        == 2
    )
    captured = capsys.readouterr()
    assert "GitHub is unreachable" in captured.err
    assert "gh failed (exit 1)" in captured.err
    assert "connection refused" in captured.err
    assert list(journal_dir.glob("*.json")) == []
    assert not audit_log.exists()
    assert gh_log.read_text(encoding="utf-8").splitlines() == [
        "api --method GET /repos/tbhb-dev/work-private/issues/2"
    ]


def test_journaled_close_issue_fails_when_github_is_unreachable(
    unreachable_gh: tuple[Path, Path, Path],
) -> None:
    journal_dir, audit_log, gh_log = unreachable_gh
    with (
        IssueJournal().request("close-unreachable"),
        pytest.raises(GHCommandError) as caught,
    ):
        close_issue(IssueRef("tbhb-dev", "work-private", 2), "not-planned")
    assert caught.value.returncode == 1
    assert "connection refused" in caught.value.stderr
    assert IssueJournal().receipt("close-unreachable") is None
    assert list(journal_dir.glob("*.json")) == []
    assert not audit_log.exists()
    assert gh_log.read_text(encoding="utf-8").splitlines() == [
        "api --method POST graphql --input -"
    ]
