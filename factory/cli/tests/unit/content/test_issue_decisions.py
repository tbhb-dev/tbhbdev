import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, cast
from unittest.mock import Mock

import pytest

from tbhbdev import cli
from tbhbdev.content import issue_journal
from tbhbdev.content import issues as cw

if TYPE_CHECKING:
    from pathlib import Path

type Call = tuple[str, str, cw.Json | None]


def _decision_body(number: int, **overrides: object) -> str:
    record: dict[str, object] = {
        "id": f"decision:{number}",
        "type": "Decision",
        "status": "active",
        "reversible": True,
        "decider": "Maintainer",
        "decided_by": "@tbhb",
        "dates": {"decided": "2026-01-01"},
        "basis": ["issue:example/demo#1"],
        "authority_basis": {
            "kind": "operator-direct",
            "evidence": "issue:example/demo#1",
        },
        "undo": "Revert.",
        "links": {},
    }
    record.update(overrides)
    payload = json.dumps({"version": 1, "values": record}, indent=2)
    return f"Ruling {number}.\n\n```json tbhbdev-record\n{payload}\n```\n"


@dataclass
class _DecisionClient:
    issues: dict[str, cw.Json]
    visibilities: dict[str, str]
    calls: list[Call] = field(default_factory=list)
    comments: dict[str, list[cw.Json]] = field(default_factory=dict)
    fail_on_call: int | None = None

    def rest(self, method: str, path: str, payload: cw.Json | None = None) -> cw.Json:
        if method == "GET" and path.startswith("/repos/") and path.count("/") == 3:
            repo = path.removeprefix("/repos/")
            return {
                "visibility": self.visibilities.get(repo, "private"),
                "full_name": repo,
            }
        if method == "GET" and path.endswith("/comments?per_page=100&page=1"):
            issue_path = path.removesuffix("/comments?per_page=100&page=1")
            return cast("cw.Json", cast("object", self.comments.get(issue_path, [])))
        if method == "GET":
            return dict(self.issues[path])
        self.calls.append((method, path, payload))
        if self.fail_on_call is not None and len(self.calls) == self.fail_on_call:
            msg = "simulated interruption"
            raise RuntimeError(msg)
        if method == "PATCH":
            self.issues[path] = {**self.issues[path], **(payload or {})}
            return dict(self.issues[path])
        if method == "POST" and path.endswith("/comments"):
            issue_path = path.removesuffix("/comments")
            posted = {
                "id": 900 + len(self.comments.get(issue_path, [])),
                **(payload or {}),
            }
            self.comments.setdefault(issue_path, []).append(posted)
            return posted
        return {}

    def graphql(self, query: str, variables: cw.Json) -> cw.Json:
        msg = f"unexpected graphql: {query} {variables}"
        raise AssertionError(msg)


@pytest.fixture(autouse=True)
def _scans(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def _resolve(name: str, _top: Path, **_kw: object) -> str:
        return name

    def _scan(*_a: object, **_kw: object) -> None:
        return None

    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setattr(cw, "git", Mock(return_value=(0, str(tmp_path))))
    monkeypatch.setattr(cw, "resolve", _resolve)
    monkeypatch.setattr(cw.secret_scan, "scan", _scan)


def test_supersede_and_amend(tmp_path: Path) -> None:
    t_ref = cw.IssueRef("example", "demo", 1)
    s_ref = cw.IssueRef("example", "demo", 2)
    a_ref = cw.IssueRef("example", "demo", 3)
    client = _DecisionClient(
        issues={
            t_ref.path: {
                "id": 1,
                "type": {"name": "Decision"},
                "body": _decision_body(1),
            },
            s_ref.path: {
                "id": 2,
                "type": {"name": "Decision"},
                "body": _decision_body(2, dates={"decided": "2026-06-01"}),
            },
            a_ref.path: {
                "id": 3,
                "type": {"name": "Decision"},
                "body": _decision_body(3, dates={"decided": "2026-05-01"}),
            },
        },
        visibilities={"example/demo": "private"},
    )
    opts = cw.DecisionOptions(client=client)
    cw.amend_decision(
        t_ref, a_ref, reason="clarify", effective_date="2026-05-01", opts=opts
    )
    _, t_after_amend = cw.split_issue_record(str(client.issues[t_ref.path]["body"]))
    _, a_after_amend = cw.split_issue_record(str(client.issues[a_ref.path]["body"]))
    assert t_after_amend is not None
    assert t_after_amend["status"] == "active"
    assert a_after_amend is not None
    assert cast("cw.Json", t_after_amend["links"])["amended_by"] == ["decision:3"]
    assert cast("cw.Json", a_after_amend["links"])["amends"] == ["decision:1"]
    assert "pending_steps" not in t_after_amend

    cw.supersede_decision(
        t_ref, s_ref, reason="replace", effective_date="2026-06-01", opts=opts
    )
    _, t_after_sup = cw.split_issue_record(str(client.issues[t_ref.path]["body"]))
    _, s_after_sup = cw.split_issue_record(str(client.issues[s_ref.path]["body"]))
    assert t_after_sup is not None
    assert t_after_sup["status"] == "superseded"
    assert s_after_sup is not None
    assert cast("cw.Json", t_after_sup["dates"])["closed"] == "2026-06-01"
    assert cast("cw.Json", t_after_sup["links"])["superseded_by"] == ["decision:2"]
    assert cast("cw.Json", s_after_sup["links"])["supersedes"] == ["decision:1"]
    assert len(client.comments[t_ref.path]) == 2
    assert (tmp_path / "audit.jsonl").exists()


def test_withdraw_and_expire() -> None:
    w_ref = cw.IssueRef("example", "demo", 1)
    e_ref = cw.IssueRef("example", "demo", 2)
    client = _DecisionClient(
        issues={
            w_ref.path: {
                "id": 1,
                "type": {"name": "Decision"},
                "body": _decision_body(1),
            },
            e_ref.path: {
                "id": 2,
                "type": {"name": "Decision"},
                "body": _decision_body(2),
            },
        },
        visibilities={"example/demo": "private"},
    )
    opts = cw.DecisionOptions(client=client)
    cw.withdraw_decision(
        w_ref, "no longer needed", effective_date="2026-04-01", opts=opts
    )
    cw.expire_decision(e_ref, "sunset reached", effective_date="2026-04-02", opts=opts)
    _, w_vals = cw.split_issue_record(str(client.issues[w_ref.path]["body"]))
    _, e_vals = cw.split_issue_record(str(client.issues[e_ref.path]["body"]))
    assert w_vals is not None
    assert w_vals["status"] == "revoked"
    assert w_vals["reason"] == "no longer needed"
    assert w_vals["effective_date"] == "2026-04-01"
    assert cast("cw.Json", w_vals["dates"])["closed"] == "2026-04-01"
    assert e_vals is not None
    assert e_vals["status"] == "deprecated"
    assert e_vals["reason"] == "sunset reached"
    assert e_vals["effective_date"] == "2026-04-02"


def test_rejects_cycles_self_inactive_and_dates() -> None:
    r1 = cw.IssueRef("example", "demo", 1)
    r2 = cw.IssueRef("example", "demo", 2)
    r3 = cw.IssueRef("example", "demo", 3)
    r4 = cw.IssueRef("example", "demo", 4)
    client = _DecisionClient(
        issues={
            r1.path: {
                "id": 1,
                "type": {"name": "Decision"},
                "body": _decision_body(1, links={"supersedes": ["decision:2"]}),
            },
            r2.path: {
                "id": 2,
                "type": {"name": "Decision"},
                "body": _decision_body(2, dates={"decided": "2026-02-01"}),
            },
            r3.path: {
                "id": 3,
                "type": {"name": "Decision"},
                "body": _decision_body(3, status="revoked"),
            },
            r4.path: {
                "id": 4,
                "type": {"name": "Decision"},
                "body": _decision_body(4, dates={"decided": "2025-12-01"}),
            },
        },
        visibilities={"example/demo": "private"},
    )
    opts = cw.DecisionOptions(client=client)
    with pytest.raises(cw.Refused, match="itself"):
        cw.supersede_decision(r1, r1, opts=opts)
    with pytest.raises(cw.Refused, match="cycle"):
        cw.supersede_decision(r1, r2, opts=opts)
    with pytest.raises(cw.Refused, match="inactive"):
        cw.supersede_decision(r3, r2, opts=opts)
    with pytest.raises(cw.Refused, match="precedes"):
        cw.withdraw_decision(r2, "too early", effective_date="2026-01-01", opts=opts)
    with pytest.raises(cw.Refused, match="precedes"):
        cw.supersede_decision(r2, r4, opts=opts)
    assert client.calls == []


def test_v1_interrupt_and_resume_twice(tmp_path: Path) -> None:
    t_ref = cw.IssueRef("example", "demo", 1)
    s_ref = cw.IssueRef("example", "demo", 2)
    client = _DecisionClient(
        issues={
            t_ref.path: {
                "id": 1,
                "type": {"name": "Decision"},
                "body": _decision_body(1),
            },
            s_ref.path: {
                "id": 2,
                "type": {"name": "Decision"},
                "body": _decision_body(2, dates={"decided": "2026-06-01"}),
            },
        },
        visibilities={"example/demo": "private"},
        fail_on_call=2,
    )
    opts = cw.DecisionOptions(client=client)
    journal = issue_journal.IssueJournal(root=tmp_path / "journal")
    with journal.request("req-v1"), pytest.raises(RuntimeError, match="interruption"):
        cw.supersede_decision(
            t_ref, s_ref, reason="replace", effective_date="2026-06-01", opts=opts
        )

    _, mid_target = cw.split_issue_record(str(client.issues[t_ref.path]["body"]))
    assert mid_target is not None
    assert mid_target["pending_steps"]

    client.fail_on_call = None
    with journal.request("req-v1"):
        cw.supersede_decision(
            t_ref, s_ref, reason="replace", effective_date="2026-06-01", opts=opts
        )
    calls_after_first_resume = len(client.calls)
    with journal.request("req-v1"):
        cw.supersede_decision(
            t_ref, s_ref, reason="replace", effective_date="2026-06-01", opts=opts
        )
    assert len(client.calls) == calls_after_first_resume
    assert len(client.comments[t_ref.path]) == 1
    _, final_t = cw.split_issue_record(str(client.issues[t_ref.path]["body"]))
    _, final_s = cw.split_issue_record(str(client.issues[s_ref.path]["body"]))
    assert final_t is not None
    assert "pending_steps" not in final_t
    assert final_s is not None
    assert "pending_steps" not in final_s
    assert cast("cw.Json", final_t["links"])["superseded_by"] == ["decision:2"]
    assert cast("cw.Json", final_s["links"])["supersedes"] == ["decision:1"]


def test_v2_public_successor_and_unauthorized_zero_writes() -> None:
    priv = cw.IssueRef("example", "priv", 1)
    pub = cw.IssueRef("example", "pub", 2)
    unauth = cw.IssueRef("example", "priv", 3)
    client = _DecisionClient(
        issues={
            priv.path: {
                "id": 1,
                "type": {"name": "Decision"},
                "body": _decision_body(1),
            },
            pub.path: {
                "id": 2,
                "type": {"name": "Decision"},
                "body": _decision_body(2, dates={"decided": "2026-06-01"}),
            },
            unauth.path: {
                "id": 3,
                "type": {"name": "Decision"},
                "body": _decision_body(
                    3,
                    decided_by="agent",
                    authority_basis={
                        "kind": "relay",
                        "evidence": "issue:example/demo#1",
                    },
                ),
            },
        },
        visibilities={"example/priv": "private", "example/pub": "public"},
    )
    opts = cw.DecisionOptions(client=client)
    with pytest.raises(cw.Refused, match="public successor"):
        cw.supersede_decision(priv, pub, opts=opts)
    with pytest.raises(cw.Refused, match="unauthorized"):
        cw.supersede_decision(priv, unauth, opts=opts)
    with pytest.raises(cw.Refused, match="unauthorized"):
        cw.withdraw_decision(
            priv, "nope", opts=cw.DecisionOptions(actor="agent", client=client)
        )
    assert client.calls == []


def test_mutations_use_requests_app(monkeypatch: pytest.MonkeyPatch) -> None:
    configured: list[tuple[str, str]] = []

    class FakeGitHubClient:
        def configure(
            self, repository: str, *, projects: bool = False, app: str = "issues"
        ) -> None:
            del projects
            configured.append((repository, app))

        def rest(
            self, method: str, path: str, payload: cw.Json | None = None
        ) -> cw.Json:
            del payload
            if method == "GET" and path == "/repos/example/demo":
                return {"visibility": "private", "full_name": "example/demo"}
            if method == "GET" and path.endswith("/comments?per_page=100&page=1"):
                return cast("cw.Json", cast("object", []))
            if method == "GET":
                return {
                    "id": 1,
                    "type": {"name": "Decision"},
                    "body": _decision_body(1),
                }
            return {}

    monkeypatch.setattr(cw, "GitHubClient", FakeGitHubClient)
    cw.withdraw_decision(
        cw.IssueRef("example", "demo", 1), "retired", effective_date="2026-05-01"
    )
    assert configured == [("example/demo", "requests")]


@pytest.mark.parametrize(
    ("argv", "func_name"),
    [
        (
            ["issue", "decision", "supersede", "o/r#1", "--by", "o/r#2"],
            "supersede_decision",
        ),
        (["issue", "amend", "o/r#1", "--by", "o/r#2"], "amend_decision"),
        (
            ["issue", "decision", "withdraw", "o/r#1", "--reason", "r"],
            "withdraw_decision",
        ),
        (["issue", "expire", "o/r#1", "--reason", "r"], "expire_decision"),
    ],
)
def test_cli_dispatch(
    argv: list[str],
    func_name: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    called: list[tuple[object, ...]] = []

    def stub(*args: object, **kwargs: object) -> dict[str, object]:
        called.append((args, kwargs))
        return {"ok": True}

    monkeypatch.setattr(cw, func_name, stub)
    assert cli.main(argv) == 0
    assert len(called) == 1
    assert json.loads(capsys.readouterr().out) == {"ok": True}


def test_cli_errors(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["issue", "decision", "withdraw", "bad-ref", "--reason", "r"]) == 64
    assert "owner/repo#N" in capsys.readouterr().err
