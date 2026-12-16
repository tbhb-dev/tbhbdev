# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import json
import re
import subprocess  # nosec B404
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, cast

import pytest

from tbhbdev import issue_check
from tbhbdev.content import issues, org_fields, vet
from tbhbdev.content.issue import verify
from tbhbdev.content.issue.journal import IssueJournal
from tbhbdev.content.issue_client import IssueRef
from tbhbdev.content.model import Refused
from tbhbdev.issue import command as issue
from tbhbdev.support.gh_command import GHCommandError
from tbhbdev.testing.fakes.native_status import status_reply
lazy from tbhbdev.support.json import Json

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

    from tbhbdev.content.issue_client import Client


SKIP_WRITES = ["check", "o/r#1", "--skip-other-types", "--set-readiness", "--comment"]


@pytest.mark.parametrize("plan_events", [False, True], ids=["idle", "enabled"])
def test_automated_plan_check(
    plan_events: bool,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mocker: MockerFixture,
) -> None:
    if plan_events:
        monkeypatch.setenv("TBHBDEV_PLAN_ISSUE_CHECK_EVENTS", "1")
    else:
        monkeypatch.delenv("TBHBDEV_PLAN_ISSUE_CHECK_EVENTS", raising=False)
    payload = {
        "title": "Send reports to readers",
        "type": {"name": "Plan"},
        "labels": [{"name": "area:factory"}],
    }
    client = mocker.patch.object(
        issue_check, "GitHubClient", autospec=True
    ).return_value
    client.rest.return_value = payload
    lint = mocker.patch.object(
        issue_check, "lint_draft", autospec=True, return_value=vet.CheckResult()
    )
    readiness = mocker.patch.object(
        issue_check, "_plan_readiness", autospec=True, return_value=([], None)
    )
    comment = mocker.patch.object(
        issue_check, "_prepare_comment", autospec=True, return_value=None
    )

    argv = ["check", "o/r#1", "--skip-other-types", "--set-readiness", "--comment"]
    assert issue.main(argv, "tbhbdev") == 0
    expected_calls = int(plan_events)
    assert client.rest.call_count == 1 + expected_calls
    assert lint.call_count == expected_calls
    assert readiness.call_count == expected_calls
    assert comment.call_count == expected_calls
    assert ("outcome: pass" if plan_events else "skipped") in capsys.readouterr().out


@pytest.mark.parametrize(
    "kind", ["Incident", "Problem", "Request", "Decision", "Change", None]
)
def test_skip_other_types_leaves_other_issue_types_alone(
    kind: str | None,
    capsys: pytest.CaptureFixture[str],
    mocker: MockerFixture,
) -> None:
    client = mocker.patch.object(
        issue_check, "GitHubClient", autospec=True
    ).return_value
    client.rest.return_value = {"type": {"name": kind} if kind else None}
    check = mocker.patch.object(issue_check, "run", autospec=True)

    assert issue.main(SKIP_WRITES, "tbhbdev") == 0
    client.rest.assert_called_once_with("GET", "/repos/o/r/issues/1")
    check.assert_not_called()
    assert "skipped" in capsys.readouterr().out


def test_skip_other_types_checks_the_issues_app_types(mocker: MockerFixture) -> None:
    client = mocker.patch.object(
        issue_check, "GitHubClient", autospec=True
    ).return_value
    client.rest.return_value = {"type": {"name": "Feature"}}
    check = mocker.patch.object(issue_check, "run", autospec=True, return_value=0)

    assert issue.main(SKIP_WRITES, "tbhbdev") == 0
    check.assert_called_once_with(
        "o/r#1",
        json_output=False,
        schemas=vet.SCHEMAS,
        set_readiness=True,
        comment=True,
    )


@pytest.mark.parametrize(
    "failure",
    [
        subprocess.CalledProcessError(1, "read issue"),
        OSError("no gh"),
        ValueError("bad json"),
    ],
)
def test_skip_other_types_fails_when_the_type_read_fails(
    failure: Exception,
    capsys: pytest.CaptureFixture[str],
    mocker: MockerFixture,
) -> None:
    client = mocker.patch.object(
        issue_check, "GitHubClient", autospec=True
    ).return_value
    client.rest.side_effect = failure
    check = mocker.patch.object(issue_check, "run", autospec=True)

    assert issue.main(["check", "o/r#1", "--skip-other-types"], "tbhbdev") == 2
    check.assert_not_called()
    assert "cannot read the issue type" in capsys.readouterr().err


def test_skip_other_types_needs_a_reference(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert issue.main(["check", "nope", "--skip-other-types"], "tbhbdev") == 2
    assert "owner/repo#N" in capsys.readouterr().err


_REF = IssueRef("example", "demo", 7)
_READY_FIELD: Json = {
    "id": "F_R",
    "name": "Readiness",
    "dataType": "TEXT",
    "visibility": "ALL",
}
_VER_FIELD: Json = {
    "id": "F_V",
    "name": "Verification",
    "dataType": "SINGLE_SELECT",
    "visibility": "ALL",
    "options": [{"id": "O_U", "name": "Unverified"}, {"id": "O_V", "name": "Verified"}],
}


@dataclass
class DefectClient:
    """In-memory fake for Defect verification and Todo transitions."""

    issue_type: str | None = "Defect"
    state: str = "open"
    verification: str | None = "Unverified"
    status: str = "Backlog"
    declared: list[Json] = field(default_factory=lambda: [_READY_FIELD, _VER_FIELD])
    comments: list[Json] = field(default_factory=list)
    rest_calls: list[str] = field(default_factory=list)
    gql_calls: list[str] = field(default_factory=list)
    comment_reply: Json | None = None
    lose_comment: bool = False
    fail_field: bool = False
    stale: bool = False
    reject: bool = False

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        self.rest_calls.append(method)
        if path == "/repos/example/demo":
            return {"full_name": "example/demo", "visibility": "private"}
        if path.startswith(f"{_REF.path}/comments?"):
            return cast("Json", cast("object", list(self.comments)))
        if method == "POST":
            if self.reject:
                raise GHCommandError(1, ["gh"], "", "gh: Invalid (HTTP 422)\n")
            entry: Json = {"id": 101 + len(self.comments), **(payload or {})}
            self.comments.append(entry)
            if self.lose_comment:
                self.lose_comment = False
                msg = "lost reply"
                raise TimeoutError(msg)
            return entry if self.comment_reply is None else self.comment_reply
        data: Json = {
            "id": 7,
            "node_id": "I_7",
            "state": self.state,
            "visibility": "private",
            "full_name": "example/demo",
        }
        return data | ({"type": {"name": self.issue_type}} if self.issue_type else {})

    def graphql(self, query: str, variables: Json) -> Json:
        self.gql_calls.append(query)
        if query == org_fields.ORG_FIELDS:
            return {"data": {"organization": {"issueFields": {"nodes": self.declared}}}}
        if "issueFieldValues(" in query:
            nodes = [{"selected": "Ready", "field": {"name": "Readiness"}}]
            if self.verification:
                nodes.append(
                    {"selected": self.verification, "field": {"name": "Verification"}}
                )
            vals = {"issueFieldValues": {"nodes": nodes}}
            return {"data": {"repository": {"issue": vals}}}
        if query == org_fields.SET_ORG_FIELDS:
            return self._set_org_fields(variables)
        if (reply := status_reply(query, self.status)) is not None:
            return reply
        self.status = cast("str", variables["status"]).removeprefix("PS_")
        return {"data": {"setIssueStatus": {"issue": {"id": variables["issue"]}}}}

    def _set_org_fields(self, variables: Json) -> Json:
        if self.fail_field:
            self.fail_field = False
            msg = "lost field reply"
            raise TimeoutError(msg)
        if not self.stale:
            self.verification = "Verified"
        return {"data": {"setIssueFieldValue": {"issue": {"id": variables["issue"]}}}}


def _run(argv: list[str]) -> int:
    return issue.main(argv, "tbhbdev issue")


def _verify(c: DefectClient, ev: str = "Reproduced.") -> Json:
    return verify.verify_issue(_REF, ev, client=cast("Client", c))


def _patch_gh(mocker: MockerFixture, verification: str | None = None) -> DefectClient:
    fake = DefectClient(verification=verification)
    api = mocker.patch.object(issues, "GitHubClient", autospec=True).return_value
    api.rest.side_effect = fake.rest
    api.graphql.side_effect = fake.graphql
    return fake


@pytest.mark.usefixtures("private_issue_scans")
@pytest.mark.parametrize("initial", [None, "Unverified"])
def test_defect_verify_then_todo_succeeds(
    initial: str | None, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = _patch_gh(mocker, initial)
    assert _run(["edit", _REF.issue_id, "--field", "Verification=Verified"]) == 1
    assert "issue verify" in capsys.readouterr().err
    todo = ["transition", _REF.issue_id, "--status", "Todo", "--reason", "Ready."]
    assert _run(todo) == 1
    assert "Verification must be Verified" in capsys.readouterr().err

    assert _run(["verify", _REF.issue_id, "--evidence", "Reproduced on main."]) == 0
    verified = json.loads(capsys.readouterr().out)
    assert (verified["verification"], verified["comment_id"]) == ("Verified", 101)
    assert fake.verification == "Verified"
    assert "Reproduced on main." in str(fake.comments[0]["body"])
    assert _run(todo) == 0
    assert json.loads(capsys.readouterr().out)["work_status"] == "Todo"
    assert fake.status == "Todo"


@pytest.mark.usefixtures("private_issue_scans")
def test_verify_refusals_dry_run_and_help(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = _patch_gh(mocker, "Unverified")
    for argv, code in [
        (["verify", _REF.issue_id], 64),
        (["verify", _REF.issue_id, "--evidence", "   "], 64),
        (["verify", "7", "--evidence", "Reproduced."], 64),
        (["verify", _REF.issue_id, "--evidence", "Ok.", "--request-id", " "], 64),
    ]:
        assert _run(argv) == code
    fake.issue_type = "Feature"
    assert _run(["verify", _REF.issue_id, "--evidence", "Reproduced."]) == 1
    assert "only a Defect can be verified" in capsys.readouterr().err

    for ev, kind, state, msg in [
        ("   ", "Defect", "open", "evidence must not be blank"),
        ("Ok.", None, "open", "only a Defect can be verified"),
        ("Ok.", "Defect", "closed", "cannot verify closed issue"),
    ]:
        c = DefectClient(issue_type=kind, state=state)
        with pytest.raises(Refused, match=msg):
            _verify(c, ev)
        assert c.comments == []

    assert _run(["verify", _REF.issue_id, "--evidence", "Ok.", "--dry-run"]) == 1
    fake.issue_type = "Defect"
    capsys.readouterr()
    assert _run(["verify", _REF.issue_id, "--evidence", "Ok.", "--dry-run"]) == 0
    dry = json.loads(capsys.readouterr().out)
    assert dry["steps"] == ["add_comment", "set_verification"]
    assert fake.comments == []

    no_id = DefectClient(comment_reply={})
    res = _verify(no_id)
    assert (res["comment_id"], no_id.verification) == (0, "Verified")
    with pytest.raises(SystemExit) as exc:
        _run(["--help"])
    assert exc.value.code == 0
    assert re.search(r"(?m)^\s+verify\b", capsys.readouterr().out)


@pytest.mark.usefixtures("private_issue_scans")
def test_verify_journal_recovery_and_replay() -> None:
    c1 = DefectClient(lose_comment=True)
    journal = IssueJournal()
    with journal.request("v1"), pytest.raises(TimeoutError):
        _verify(c1)
    with journal.request("v1"):
        done = _verify(c1)
    assert (len(c1.comments), done["comment_id"], done["verification"]) == (
        1,
        101,
        "Verified",
    )
    c1.rest_calls.clear()
    c1.gql_calls.clear()
    with journal.request("v1"):
        assert _verify(c1) == done
    assert (c1.rest_calls, c1.gql_calls) == ([], [])

    c2 = DefectClient(fail_field=True)
    with journal.request("v2"), pytest.raises(TimeoutError):
        _verify(c2)
    c2.stale = True
    with journal.request("v2"), pytest.raises(RuntimeError, match="read-back failed"):
        _verify(c2)
    c2.stale = False
    with journal.request("v2"):
        assert _verify(c2)["comment_id"] == 101

    c3 = DefectClient(reject=True)
    with journal.request("v3", release_rejected=True), pytest.raises(GHCommandError):
        _verify(c3)
    assert journal.receipt("v3") is None
