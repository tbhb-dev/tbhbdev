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
            nodes = {"issueFields": {"nodes": self.org_fields}}
            return {"data": {"organization": nodes}}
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


def _retry(
    mp: pytest.MonkeyPatch, j: cw.issue_journal.IssueJournal, step: str, fn: object
) -> cw.Json:
    orig = j.advance
    before = step == "add_comment"

    def crash(
        rec: cw.issue_journal.IssueReceipt,
        s: str,
        iid: str,
        *,
        data: dict[str, int | str] | None = None,
    ) -> cw.issue_journal.IssueReceipt:
        if before and s == step:
            raise RuntimeError(s)
        out = orig(rec, s, iid, data=data)
        if not before and s == step:
            raise RuntimeError(s)
        return out

    mp.setattr(j, "advance", crash)
    with j.request("r", expected_revision=0), pytest.raises(RuntimeError):
        fn()  # type: ignore[operator]
    mp.setattr(j, "advance", orig)
    with j.request("r", expected_revision=0):
        return cast("cw.Json", fn())  # type: ignore[operator]


@pytest.mark.parametrize("fail_step", ["set_work_status", "add_comment"])
def test_move_retries(
    fail_step: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    c = TransitionClient(
        issue={"state": "open", "type": {"name": "Task"}},
        field_values=[{}, {"selected": "Ready", "field": {"name": "Readiness"}}],
    )
    j = cw.issue_journal.IssueJournal(root=tmp_path / "journal")
    ctx = cw.TransitionContext(actor="Generated-by: agent", client=c)
    res = _retry(
        monkeypatch, j, fail_step, lambda: cw.move_issue(REF, "Todo", "R", ctx=ctx)
    )
    assert res["work_status"] == "Todo"
    assert len(c.comments) == 1
    assert "Work status: Todo" in str(c.comments[0]["body"])


def test_reopen_dry_run_and_unjournaled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    c = TransitionClient(issue={"state": "closed", "type": {"name": "Task"}})
    j = cw.issue_journal.IssueJournal(root=tmp_path / "journal")
    ctx = cw.TransitionContext(actor="Closed-by: worker/wf-1", client=c)
    res = _retry(
        monkeypatch,
        j,
        "add_comment",
        lambda: cw.reopen_issue(REF, reason="Fix", ctx=ctx),
    )
    assert res == {
        "dry_run": False,
        "issue": REF.issue_id,
        "state": "open",
        "work_status": "Backlog",
    }
    assert ("PATCH", REF.path, {"state": "open", "state_reason": "reopened"}) in c.calls
    dry = cw.TransitionContext(client=c, dry_run=True)
    assert cw.move_issue(REF, "Backlog", "C", ctx=dry)["dry_run"] is True
    assert (
        cw.move_issue(REF, "Backlog", "R", ctx=cw.TransitionContext(client=c))[
            "dry_run"
        ]
        is False
    )
    scoped = cw.TransitionContext(client=c, request=("q1", 0))
    assert cw.move_issue(REF, "Backlog", "S", ctx=scoped)["dry_run"] is False


def test_refusals() -> None:
    no_opt: list[cw.Json] = [{"id": "F_WS", "name": "Work status", "options": []}]
    ready: list[cw.Json] = [{"selected": "Ready", "field": {"name": "Readiness"}}]
    defect: cw.Json = {"state": "open", "type": {"name": "Defect"}}
    cases: list[tuple[str, str, dict[str, object], str]] = [
        ("m", "Backlog", {"issue": {"state": "closed"}}, "closed"),
        ("m", "Done", {}, "invalid Work status"),
        ("m", "Backlog", {"org_fields": []}, "no Work status field"),
        ("m", "Todo", {"org_fields": no_opt}, "no option"),
        ("m", "Todo", {}, "Readiness must be Ready"),
        ("m", "Todo", {"issue": defect, "field_values": ready}, "Verification"),
        ("r", "Backlog", {}, "already open"),
    ]
    for act, st, kw, match in cases:
        ctx = cw.TransitionContext(client=TransitionClient(**kw))  # type: ignore[arg-type]
        fn = (
            (lambda s=st, c=ctx: cw.move_issue(REF, s, "R", ctx=c))
            if act == "m"
            else (lambda s=st, c=ctx: cw.reopen_issue(REF, status=s, ctx=c))
        )
        with pytest.raises(cw.Refused, match=match):
            fn()
