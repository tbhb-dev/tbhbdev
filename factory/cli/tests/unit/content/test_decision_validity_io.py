"""IO tests for decision_validity closing the ruling with native Done read-back."""

from dataclasses import dataclass, field
from datetime import date
from typing import cast, override

import pytest

from tbhbdev.content import issues as cw
from tbhbdev.content.issue import close_status
from tbhbdev.content.issue import decision_validity as dv
from tbhbdev.content.issue.journal import IssueJournal, request_digest
from tbhbdev.content.model import render_issue_body
from tbhbdev.testing.fakes.native_status import NativeStatusClient, status_reply
lazy from tbhbdev.support.json import Json

pytestmark = pytest.mark.usefixtures("private_issue_scans")
RULING = cw.IssueRef("example", "demo", 7)
SUCCESSOR = cw.IssueRef("example", "demo", 9)


@dataclass
class _DecisionGitHub(NativeStatusClient):
    stale_native: bool = False
    stale_project: bool = False
    project_status: str = "In review"
    read_backs: list[str] = field(default_factory=list)
    ruling_patches: int = 0
    comments: list[Json] = field(default_factory=list)

    def __post_init__(self) -> None:
        meta: Json = {"status": "decided", "decided_by": "agent"}
        body = render_issue_body(
            "# Ruling", meta | {"dates": {"decided": "2026-11-01"}}
        )
        self.issues: dict[str, Json] = {
            RULING.path: {"node_id": "N_RULING", "state": "open", "body": body},
            SUCCESSOR.path: {"node_id": "N_SUCCESSOR", "state": "open", "body": body},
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
        self.ruling_patches += path == RULING.path
        self.issues[path] |= payload or {}
        return {}

    @override
    def graphql(self, query: str, variables: Json) -> Json:
        if "projectItems(" in query:
            self.read_backs.append("project")
            if self.stale_project and len(self.read_backs) > 3:
                self.project_status = "Done"
            return cast("Json", status_reply(query, self.project_status))
        if "issue(number" in query:
            self.read_backs.append("native")
        if (reply := status_reply(query, self.status)) is not None:
            return reply
        self.status_writes.append(variables)
        if not self.stale_native or len(self.status_writes) > 1:
            self.status = "Done"
        if not self.stale_project or len(self.status_writes) > 1:
            self.project_status = "Done"
        return {}


def _change(verb: str) -> dv.Change:
    succ = SUCCESSOR if verb in {"supersede", "amend"} else None
    return dv.Change(verb, RULING, succ, date(2026, 12, 1), "clearer", "req-1")


@pytest.mark.parametrize("verb", ["supersede", "withdraw", "expire"])
def test_closing_decision_writes_done_and_reads_back_both_statuses(verb: str) -> None:
    github = _DecisionGitHub()
    cw.change_decision(_change(verb), client=github)
    assert github.issues[RULING.path]["state"] == "closed"
    assert github.status_writes == [{"issue": "N_RULING", "status": "PS_Done"}]
    assert github.read_backs == ["native", "native", "project"]
    assert (github.status, github.project_status) == ("Done", "Done")
    stored = IssueJournal().receipt("req-1")
    assert stored is not None
    assert (stored.pending_steps, stored.completed_steps[-1]) == ((), close_status.STEP)


def test_amend_keeps_ruling_open_without_writing_done() -> None:
    github = _DecisionGitHub()
    cw.change_decision(_change("amend"), client=github)
    assert github.issues[RULING.path]["state"] == "open"
    assert (github.status_writes, github.read_backs) == ([], [])


@pytest.mark.parametrize(
    ("stale", "message", "legacy"),
    [
        ((True, False), "Work status", False),
        ((False, True), "Work project Status", False),
        ((False, True), "Work project Status", True),
    ],
)
def test_stale_read_back_journals_set_work_status_for_retry(
    stale: tuple[bool, bool], message: str, legacy: bool
) -> None:
    change = _change("withdraw")
    journal = IssueJournal()
    if legacy:
        steps = ("link_ruling", "note", "finish_ruling")
        inputs: Json = {"issue": RULING.issue_id, "input": {"change": repr(change)}}
        digest = request_digest("withdraw", inputs | {"origin": None})
        with journal.request("req-1"):
            rec = journal.reserve(digest, steps, RULING.issue_id)
        for step in ("link_ruling", "note"):
            rec = journal.advance(rec, step, RULING.issue_id)
    github = _DecisionGitHub(stale_native=stale[0], stale_project=stale[1])
    with pytest.raises(RuntimeError, match="retry with request ID req-1") as caught:
        cw.change_decision(change, client=github)
    assert message in str(caught.value)
    pending = journal.receipt("req-1")
    assert pending is not None
    assert pending.pending_steps == (close_status.STEP,)
    patches_before_retry = github.ruling_patches
    cw.change_decision(change, client=github)
    stored = journal.receipt("req-1")
    assert stored is not None
    assert stored.pending_steps == ()
    assert (github.ruling_patches, github.status) == (patches_before_retry, "Done")
    assert github.project_status == "Done"
    assert len(github.status_writes) == (2 if stale[0] else 1)
