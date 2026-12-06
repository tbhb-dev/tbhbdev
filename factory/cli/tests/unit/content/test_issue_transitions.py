from dataclasses import dataclass, field
from typing import cast
lazy from pathlib import Path

import pytest

from tbhbdev.content import issues as cw

REF = cw.IssueRef("example", "demo", 7)
WS: cw.Json = {
    "id": "F_WS",
    "name": "Work status",
    "options": [{"id": f"O_{s}", "name": s} for s in cw.OPEN_WORK_STATUSES],
}


@dataclass
class TransitionClient:
    issue: cw.Json = field(default_factory=lambda: {"state": "open"})
    org_fields: list[cw.Json] = field(default_factory=lambda: [WS])
    field_values: list[cw.Json] = field(default_factory=list)
    calls: list[tuple[str, str, cw.Json | None]] = field(default_factory=list)
    comments: list[cw.Json] = field(default_factory=list)

    def rest(self, method: str, path: str, payload: cw.Json | None = None) -> cw.Json:
        if (method, path) == ("GET", "/repos/example/demo"):
            return {"visibility": "private", "full_name": "example/demo"}
        if method == "GET" and "/comments" in path:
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
            nodes = {"issueFieldValues": {"nodes": self.field_values}}
            return {"data": {"repository": {"issue": nodes}}}
        self.calls.append(("graphql", query, variables))
        return {"data": {"setIssueFieldValue": {"issue": {"id": "ISSUE"}}}}


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL_DIR", str(tmp_path / "j"))
    monkeypatch.setattr(cw, "root", lambda: tmp_path)
    monkeypatch.setattr(cw, "find_tool", lambda _n, **_kw: "gitleaks")
    monkeypatch.setattr(cw.secret_scan, "scan", lambda *_a, **_kw: None)


def _retry_once(
    monkeypatch: pytest.MonkeyPatch,
    journal: cw.issue_journal.IssueJournal,
    fail_step: str,
    fn: object,
    *,
    before: bool = True,
) -> cw.Json:
    orig = journal.advance

    def crash(
        rec: cw.issue_journal.IssueReceipt,
        step: str,
        iid: str,
        *,
        data: dict[str, int | str] | None = None,
    ) -> cw.issue_journal.IssueReceipt:
        if before and step == fail_step:
            raise RuntimeError(fail_step)
        out = orig(rec, step, iid, data=data)
        if not before and step == fail_step:
            raise RuntimeError(fail_step)
        return out

    monkeypatch.setattr(journal, "advance", crash)
    with journal.request("req", expected_revision=0), pytest.raises(RuntimeError):
        fn()  # type: ignore[operator]
    monkeypatch.setattr(journal, "advance", orig)
    with journal.request("req", expected_revision=0):
        return cast("cw.Json", fn())  # type: ignore[operator]


@pytest.mark.parametrize(
    ("fail_step", "before"), [("set_work_status", False), ("add_comment", True)]
)
def test_move_retries(
    fail_step: str, before: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = TransitionClient(
        issue={"state": "open", "type": {"name": "Task"}},
        field_values=[{}, {"selected": "Ready", "field": {"name": "Readiness"}}],
    )
    journal = cw.issue_journal.IssueJournal(root=tmp_path / "journal")
    ctx = cw.TransitionContext(actor="Generated-by: agent", client=client)
    res = _retry_once(
        monkeypatch,
        journal,
        fail_step,
        lambda: cw.move_issue(REF, "Todo", "Ready", ctx=ctx),
        before=before,
    )
    assert res["work_status"] == "Todo"
    assert len(client.comments) == 1
    rec = journal.receipt("req")
    assert rec is not None
    assert (rec.completed_steps, rec.status) == (
        ("set_work_status", "add_comment"),
        "completed",
    )


def test_reopen_dry_run_and_unjournaled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = TransitionClient(issue={"state": "closed", "type": {"name": "Task"}})
    journal = cw.issue_journal.IssueJournal(root=tmp_path / "journal")
    ctx = cw.TransitionContext(actor="Closed-by: worker/wf-1", client=client)
    res = _retry_once(
        monkeypatch,
        journal,
        "add_comment",
        lambda: cw.reopen_issue(REF, status="Backlog", reason="Fixed", ctx=ctx),
    )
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
    assert (
        cw.move_issue(
            REF,
            "Backlog",
            "Check",
            ctx=cw.TransitionContext(client=client, dry_run=True),
        )["dry_run"]
        is True
    )
    assert (
        cw.move_issue(REF, "Backlog", "Reset", ctx=cw.TransitionContext(client=client))[
            "dry_run"
        ]
        is False
    )
    assert (
        cw.move_issue(
            REF,
            "Backlog",
            "Scoped",
            ctx=cw.TransitionContext(client=client, request=("q1", 0)),
        )["dry_run"]
        is False
    )


def test_refusals() -> None:
    cases: list[tuple[str, str, dict[str, object], str]] = [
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
    ]
    for action, status, kw, match in cases:
        ctx = cw.TransitionContext(client=TransitionClient(**kw))  # type: ignore[arg-type]
        fn = (
            (lambda s=status, c=ctx: cw.move_issue(REF, s, "R", ctx=c))
            if action == "move"
            else (lambda s=status, c=ctx: cw.reopen_issue(REF, status=s, ctx=c))
        )
        with pytest.raises(cw.Refused, match=match):
            fn()
