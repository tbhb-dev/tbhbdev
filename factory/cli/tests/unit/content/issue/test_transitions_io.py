"""Verify issue transition notes pass the repository's Vale rules."""

import shutil
from dataclasses import dataclass, field
from typing import cast
lazy from pathlib import Path

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev.content import issue_client, issues
from tbhbdev.content.issues import TransitionContext
from tbhbdev.support import tools, vale
lazy from tbhbdev.support.json import Json

_REF = issues.IssueRef("example", "demo", 7)
_READY = {"selected": "Ready", "field": {"name": "Readiness"}}
_STATUSES: list[Json] = [
    {"id": f"PS_{name}", "name": name} for name in (*issues.OPEN_WORK_STATUSES, "Done")
]
_HAS_VALE = (
    shutil.which("vale") is not None
    and (vale.PACKAGED / vale.PACKAGED_STYLES / "tbhbdev").is_dir()
)


@dataclass
class _Client:
    issue: Json = field(default_factory=lambda: {"state": "open"})
    comments: list[Json] = field(default_factory=list)
    status: str | None = None
    project_reads: list[str | None] = field(default_factory=list)

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        _ = path
        if method == "POST":
            note: Json = {"id": 900, **(payload or {})}
            self.comments.append(note)
            return note
        if method == "PATCH":
            assert payload is not None
            self.issue["state"] = payload["state"]
        return {
            "node_id": "ISSUE",
            "full_name": "example/demo",
            "visibility": "private",
            **self.issue,
        }

    def graphql(self, query: str, variables: Json) -> Json:
        if "planningStatuses(" in query:
            return {
                "data": {"organization": {"planningStatuses": {"nodes": _STATUSES}}}
            }
        if "setIssueStatus(" in query:
            self.status = cast("str", variables["status"]).removeprefix("PS_")
            return {"data": {"setIssueStatus": {"issue": {"id": variables["issue"]}}}}
        if "issueFieldValues(" in query:
            return {
                "data": {
                    "repository": {"issue": {"issueFieldValues": {"nodes": [_READY]}}}
                }
            }
        if "projectItems(" in query:
            self.project_reads.append(self.status)
            item = {
                "project": {"title": "Work", "owner": {"login": "example"}},
                "fieldValueByName": {"name": self.status},
            }
            return {"data": {"node": {"projectItems": {"nodes": [item]}}}}
        status_value = (
            None if self.status is None else {"id": "PS", "name": self.status}
        )
        return {"data": {"repository": {"issue": {"status": status_value}}}}


@pytest.mark.usefixtures("private_issue_scans")
def test_lifecycle_reads_every_status_from_work() -> None:
    api = _Client()
    ctx = TransitionContext(client=api)
    for status in issues.OPEN_WORK_STATUSES:
        issues.move_issue(_REF, status, "Update the project.", ctx=ctx)
    issues.close_issue(_REF, "not-planned", client=api)
    assert api.issue["state"] == "closed"
    issues.reopen_issue(_REF, ctx=ctx)
    assert api.issue["state"] == "open"
    assert api.project_reads == [*issues.OPEN_WORK_STATUSES, "Done", "Backlog"]


@pytest.mark.skipif(not _HAS_VALE, reason="vale or the repository rules are missing")
@pytest.mark.parametrize("status", issues.OPEN_WORK_STATUSES)
def test_transition_notes_pass_vale_for_every_status(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    status: str,
) -> None:
    vale_bin = shutil.which("vale")
    assert vale_bin is not None
    packaged = tmp_path / "packaged"
    shutil.copytree(vale.PACKAGED / vale.PACKAGED_STYLES, packaged / vale.STYLES)
    (packaged / vale.VALE_INI).write_text(
        "StylesPath = .vale\nVocab = project, tbhbdev\n"
        "[*.md]\nBasedOnStyles = Vale, project, tbhbdev\n",
        encoding="utf-8",
    )
    (packaged / vale.PACKAGED_PINS).write_text("[tools]\n", encoding="utf-8")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    mocker.patch.object(vale, "installed_root", autospec=True, return_value=packaged)
    mocker.patch.object(tools, "find_tool", autospec=True, return_value=vale_bin)
    mocker.patch.object(issues, "_scan", autospec=True, return_value=None)
    mocker.patch.object(
        issue_client, "vale_errors", autospec=True, side_effect=vale.errors
    )

    reason = "The reproduction is ready."
    client = _Client()
    ctx = TransitionContext(actor="Generated-by: agent", client=client)
    issues.move_issue(_REF, status, reason, ctx=ctx)
    assert len(client.comments) == 1
    body = str(client.comments[0]["body"])
    assert status in body
    assert reason in body

    reopen_client = _Client(issue={"state": "closed"})
    reopen_ctx = TransitionContext(actor="Closed-by: worker/wf-1", client=reopen_client)
    issues.reopen_issue(_REF, status=status, reason=reason, ctx=reopen_ctx)
    assert len(reopen_client.comments) == 1
    reopen_body = str(reopen_client.comments[0]["body"])
    assert status in reopen_body
    assert reason in reopen_body
