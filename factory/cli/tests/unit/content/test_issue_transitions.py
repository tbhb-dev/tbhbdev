from dataclasses import dataclass, field
from typing import cast
lazy from pathlib import Path

import pytest

from tbhbdev.content import issues as cw

REF = cw.IssueRef("example", "demo", 7)
DEFAULT_ORG_FIELDS: list[cw.Json] = [
    {
        "id": "F_WS",
        "name": "Work status",
        "dataType": "SINGLE_SELECT",
        "options": [{"id": f"O_{s.upper()}", "name": s} for s in cw.OPEN_WORK_STATUSES],
    }
]


@dataclass
class TransitionClient:
    issue: cw.Json = field(
        default_factory=lambda: {"state": "open", "node_id": "ISSUE"}
    )
    org_fields: list[cw.Json] = field(default_factory=lambda: list(DEFAULT_ORG_FIELDS))
    field_values: list[cw.Json] = field(default_factory=list)
    calls: list[tuple[str, str, cw.Json | None]] = field(default_factory=list)
    comments: list[cw.Json] = field(default_factory=list)

    def rest(self, method: str, path: str, payload: cw.Json | None = None) -> cw.Json:
        if (method, path) == ("GET", "/repos/example/demo"):
            return {"visibility": "private", "full_name": "example/demo"}
        if method == "GET" and path.endswith("/comments"):
            return cast("cw.Json", cast("object", list(self.comments)))
        self.calls.append((method, path, payload))
        if method == "POST" and path.endswith("/comments") and payload is not None:
            self.comments.append({"id": 900 + len(self.comments), **payload})
        return {"number": 7, "id": 123, "node_id": "ISSUE", **self.issue}

    def graphql(self, query: str, variables: cw.Json) -> cw.Json:
        if "issueFields(" in query:
            return {
                "data": {"organization": {"issueFields": {"nodes": self.org_fields}}}
            }
        if "issueFieldValues(" in query:
            node = {"issueFieldValues": {"nodes": self.field_values}}
            return {"data": {"repository": {"issue": node}}}
        self.calls.append(("graphql", query, variables))
        return {"data": {"setIssueFieldValue": {"issue": {"id": "ISSUE"}}}}


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setattr(cw, "root", lambda: tmp_path)
    monkeypatch.setattr(cw, "find_tool", lambda _n, **_kw: "gitleaks")
    monkeypatch.setattr(cw.secret_scan, "scan", lambda *_a, **_kw: None)


@pytest.mark.parametrize("fail_step", ["set_work_status", "add_comment"])
def test_move_issue_retries_and_appends_one_note(
    fail_step: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = TransitionClient(
        issue={"state": "open", "node_id": "ISSUE", "type": {"name": "Task"}},
        field_values=[{}, {"selected": "Ready", "field": {"name": "Readiness"}}],
    )
    journal = cw.issue_journal.IssueJournal(root=tmp_path / "journal")
    advance = journal.advance

    def interrupt(
        receipt: cw.issue_journal.IssueReceipt,
        step: str,
        issue_id: str,
        *,
        data: dict[str, int | str] | None = None,
    ) -> cw.issue_journal.IssueReceipt:
        if fail_step == "add_comment" and step == "add_comment":
            msg = "crash after post"
            raise RuntimeError(msg)
        rec = advance(receipt, step, issue_id, data=data)
        if fail_step == "set_work_status" and step == "set_work_status":
            msg = "interrupted"
            raise RuntimeError(msg)
        return rec

    ctx = cw.TransitionContext(actor="Generated-by: agent", client=client)
    monkeypatch.setattr(journal, "advance", interrupt)
    with journal.request("move-1", expected_revision=0), pytest.raises(RuntimeError):
        cw.move_issue(REF, "Todo", "Ready for work", ctx=ctx)

    monkeypatch.setattr(journal, "advance", advance)
    with journal.request("move-1", expected_revision=0):
        res = cw.move_issue(REF, "Todo", "Ready for work", ctx=ctx)
    assert res["work_status"] == "Todo"
    assert len(client.comments) == 1
    assert "Work status: Todo" in str(client.comments[0]["body"])
    receipt = journal.receipt("move-1")
    assert receipt is not None
    assert (receipt.completed_steps, receipt.status) == (
        ("set_work_status", "add_comment"),
        "completed",
    )


def test_reopen_issue_restores_open_work_status_and_retries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = TransitionClient(
        issue={"state": "closed", "node_id": "ISSUE", "type": {"name": "Task"}}
    )
    journal = cw.issue_journal.IssueJournal(root=tmp_path / "journal")
    advance = journal.advance

    def fail_comment(
        receipt: cw.issue_journal.IssueReceipt,
        step: str,
        issue_id: str,
        *,
        data: dict[str, int | str] | None = None,
    ) -> cw.issue_journal.IssueReceipt:
        if step == "add_comment":
            msg = "crash after post"
            raise RuntimeError(msg)
        return advance(receipt, step, issue_id, data=data)

    ctx = cw.TransitionContext(actor="Closed-by: worker/wf-1", client=client)
    monkeypatch.setattr(journal, "advance", fail_comment)
    with journal.request("reopen-1", expected_revision=0), pytest.raises(RuntimeError):
        cw.reopen_issue(REF, status="Backlog", reason="Fixed", ctx=ctx)
    monkeypatch.setattr(journal, "advance", advance)
    with journal.request("reopen-1", expected_revision=0):
        res = cw.reopen_issue(REF, status="Backlog", reason="Fixed", ctx=ctx)
    assert res == {
        "dry_run": False,
        "issue": REF.issue_id,
        "state": "open",
        "work_status": "Backlog",
    }
    assert (
        "PATCH",
        REF.path,
        {"state": "open", "state_reason": "reopened"},
    ) in client.calls
    assert len(client.comments) == 1


def test_dry_run_and_unjournaled_transition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL_DIR", str(tmp_path / "j"))
    client = TransitionClient(
        field_values=[{"selected": "Ready", "field": {"name": "Readiness"}}]
    )
    dry = cw.move_issue(
        REF, "Todo", "Check", ctx=cw.TransitionContext(client=client, dry_run=True)
    )
    assert dry == {"dry_run": True, "issue": REF.issue_id, "work_status": "Todo"}
    assert client.calls == [("GET", REF.path, None)]
    live = cw.move_issue(
        REF, "Backlog", "Reset", ctx=cw.TransitionContext(client=client)
    )
    assert live["dry_run"] is False
    scoped = cw.move_issue(
        REF,
        "Backlog",
        "Scoped",
        ctx=cw.TransitionContext(client=client, request=("req-1", 0)),
    )
    assert scoped["dry_run"] is False


@pytest.mark.parametrize(
    ("action", "status", "kwargs", "match"),
    [
        ("move", "Backlog", {"issue": {"state": "closed"}}, "closed"),
        ("move", "Done", {}, "invalid Work status"),
        ("move", "Backlog", {"org_fields": []}, "no Work status field"),
        (
            "move",
            "Todo",
            {"org_fields": [{"id": "F_WS", "name": "Work status", "options": []}]},
            "no option",
        ),
        ("move", "Todo", {}, "Readiness must be Ready"),
        (
            "move",
            "Todo",
            {
                "issue": {"state": "open", "type": {"name": "Defect"}},
                "field_values": [{"selected": "Ready", "field": {"name": "Readiness"}}],
            },
            "Verification must be Verified",
        ),
        ("reopen", "Backlog", {}, "already open"),
    ],
)
def test_transition_refusals(
    action: str, status: str, kwargs: dict[str, object], match: str
) -> None:
    client = TransitionClient(**kwargs)  # type: ignore[arg-type]
    ctx = cw.TransitionContext(client=client)
    call = (
        (lambda: cw.move_issue(REF, status, "Reason", ctx=ctx))
        if action == "move"
        else (lambda: cw.reopen_issue(REF, status=status, ctx=ctx))
    )
    with pytest.raises(cw.Refused, match=match):
        call()
