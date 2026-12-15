"""IO tests for decision_validity closing the ruling with native Done read-back."""

from datetime import date
from typing import cast

import pytest

from tbhbdev.content import issues as cw
from tbhbdev.content.issue import close_status
from tbhbdev.content.issue import decision_validity as dv
from tbhbdev.content.issue.journal import IssueJournal
from tbhbdev.content.model import render_issue_body
from tbhbdev.testing.fakes.native_status import status_reply
lazy from tbhbdev.support.json import Json

RULING = cw.IssueRef("example", "demo", 7)
SUCCESSOR = cw.IssueRef("example", "demo", 9)


class _DecisionGitHub:
    def __init__(
        self, *, stale_native: bool = False, stale_project: bool = False
    ) -> None:
        self.stale_native = stale_native
        self.stale_project = stale_project
        self.native_status = "In review"
        self.project_status = "In review"
        self.status_writes: list[Json] = []
        self.read_backs: list[str] = []
        self.ruling_patches = 0
        self.comments: list[Json] = []
        base: Json = {
            "status": "decided",
            "decided_by": "agent",
            "dates": {"decided": "2026-11-01"},
        }
        self.issues: dict[str, Json] = {
            RULING.path: {
                "node_id": "N_RULING",
                "state": "open",
                "body": render_issue_body("# Ruling", base),
            },
            SUCCESSOR.path: {
                "node_id": "N_SUCCESSOR",
                "state": "open",
                "body": render_issue_body("# Successor", base),
            },
        }

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        if path.count("/") == 3:
            return {"visibility": "private", "full_name": "example/demo"}
        if method == "GET" and "/comments" in path:
            return cast("Json", cast("object", list(self.comments)))
        if method == "GET":
            return self.issues[path]
        if method == "POST":
            self.comments.append({"id": len(self.comments) + 1, **(payload or {})})
            return self.comments[-1]
        if path == RULING.path:
            self.ruling_patches += 1
        self.issues[path] |= payload or {}
        return {}

    def graphql(self, query: str, variables: Json) -> Json:
        if "projectItems(" in query:
            self.read_backs.append("project")
            value = self.project_status
            if self.stale_project and self.read_backs.count("project") > 1:
                self.project_status = "Done"
                value = "Done"
            return cast("Json", status_reply(query, value))
        if "issue(number" in query:
            self.read_backs.append("native")
            return cast("Json", status_reply(query, self.native_status))
        if (reply := status_reply(query, self.native_status)) is not None:
            return reply
        assert "setIssueStatus(" in query
        self.status_writes.append(variables)
        if not self.stale_native or len(self.status_writes) > 1:
            self.native_status = "Done"
        if not self.stale_project or len(self.status_writes) > 1:
            self.project_status = "Done"
        return {}


def _change(verb: str) -> dv.Change:
    return dv.Change(
        verb=verb,
        ruling=RULING,
        successor=SUCCESSOR if verb in {"supersede", "amend"} else None,
        effective=date(2026, 12, 1),
        reason="clearer",
        request_id="req-1",
    )


@pytest.mark.usefixtures("private_issue_scans")
@pytest.mark.parametrize("verb", ["supersede", "withdraw", "expire"])
def test_closing_decision_writes_done_and_reads_back_both_statuses(verb: str) -> None:
    github = _DecisionGitHub()
    cw.change_decision(_change(verb), client=github)
    assert github.issues[RULING.path]["state"] == "closed"
    assert github.status_writes == [{"issue": "N_RULING", "status": "PS_Done"}]
    assert github.read_backs == ["native", "native", "project"]
    assert (github.native_status, github.project_status) == ("Done", "Done")
    stored = IssueJournal().receipt("req-1")
    assert stored is not None
    assert stored.pending_steps == ()
    assert stored.completed_steps[-1] == close_status.STEP


@pytest.mark.usefixtures("private_issue_scans")
def test_amend_keeps_ruling_open_without_writing_done() -> None:
    github = _DecisionGitHub()
    cw.change_decision(_change("amend"), client=github)
    assert github.issues[RULING.path]["state"] == "open"
    assert github.status_writes == []
    assert github.read_backs == []


@pytest.mark.usefixtures("private_issue_scans")
@pytest.mark.parametrize(
    ("flags", "message"),
    [
        ({"stale_native": True}, "Work status"),
        ({"stale_project": True}, "Work project Status"),
    ],
)
def test_stale_read_back_journals_set_work_status_for_retry(
    flags: dict[str, bool], message: str
) -> None:
    github = _DecisionGitHub(**flags)
    with pytest.raises(RuntimeError, match="retry with request ID req-1") as caught:
        cw.change_decision(_change("withdraw"), client=github)
    assert message in str(caught.value)
    pending = IssueJournal().receipt("req-1")
    assert pending is not None
    assert pending.pending_steps == (close_status.STEP,)
    patches_before_retry = github.ruling_patches
    cw.change_decision(_change("withdraw"), client=github)
    assert github.ruling_patches == patches_before_retry
    assert (github.native_status, github.project_status) == ("Done", "Done")
    expected_writes = 2 if flags.get("stale_native") else 1
    assert len(github.status_writes) == expected_writes
