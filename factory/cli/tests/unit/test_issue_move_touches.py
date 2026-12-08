import json
from typing import TYPE_CHECKING, ClassVar, cast

import pytest

from tbhbdev import cli
from tbhbdev.content import issue_journal
from tbhbdev.content import issues as cw

if TYPE_CHECKING:
    from pathlib import Path


def _noop_scan(*_args: object, **_kwargs: object) -> None:
    return None


def _make_move_touches_client(
    issues_by_number: dict[int, dict[str, object]],
    edits_by_number: dict[int, list[dict[str, object]]],
) -> type:
    class Client:
        patched: ClassVar[dict[str, dict[str, object]]] = {}

        def configure(self, _repo: str, *, projects: bool = False) -> None:
            _ = projects

        def rest(
            self, method: str, path: str, payload: dict[str, object] | None = None
        ) -> object:
            if method == "GET" and path == "/repos/o/r":
                return {"full_name": "o/r", "visibility": "public"}
            if method == "GET" and path.startswith("/repos/o/r/issues?"):
                empty: list[dict[str, object]] = []
                return (
                    list(issues_by_number.values())
                    if path.endswith("page=1")
                    else empty
                )
            if method == "GET" and path.startswith("/repos/o/r/issues/"):
                number = int(path.rsplit("/", 1)[-1])
                return dict(issues_by_number[number])
            if method == "PATCH" and path.startswith("/repos/o/r/issues/"):
                number = int(path.rsplit("/", 1)[-1])
                assert payload is not None
                Client.patched[path] = dict(payload)
                updated = {**issues_by_number[number], **payload}
                issues_by_number[number] = updated
                return updated
            msg = f"unexpected REST call: {method} {path}"
            raise AssertionError(msg)

        def graphql(
            self, _query: str, variables: dict[str, object]
        ) -> dict[str, object]:
            number = int(str(variables["number"]))
            if number not in edits_by_number:
                return {"data": None}
            nodes = edits_by_number[number]
            return {
                "data": {
                    "repository": {"issue": {"userContentEdits": {"nodes": nodes}}}
                }
            }

    return Client


def test_move_touches_moves_preamble_and_section_lines_and_preserves_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    record = (
        '\n\n```json tbhbdev-record\n{\n  "version": 1,\n'
        '  "values": {\n    "Source": "Review"\n  }\n}\n```\n'
    )
    issues_by_number: dict[int, dict[str, object]] = {
        1: {
            "number": 1,
            "title": "Imported preamble",
            "version": 1,
            "body": "Touches: `a.py`\n\n## Context\n\nBody one." + record,
        },
        2: {
            "number": 2,
            "title": "Imported section",
            "version": 1,
            "body": (
                "## Outcome\n\nGoal.\n\nTouches: `b.py`\n\n"
                "## Context\n\nBody two.\n```\n## Not a heading\n```\n\n"
                "## Verification\n\n- V1\n"
            ),
        },
        3: {
            "number": 3,
            "title": "Already moved",
            "version": 1,
            "body": "## Context\n\nBody three.\n\nTouches: `c.py`\n",
        },
        7: {
            "number": 7,
            "title": "No blank after touches",
            "version": 1,
            "body": "Touches: `g.py`\n## Context\n\nBody seven.\n",
        },
    }
    client_cls = _make_move_touches_client(issues_by_number, {})
    monkeypatch.setattr("tbhbdev.issue_move_touches.GitHubClient", client_cls)
    monkeypatch.setattr("tbhbdev.content.issues._scan", _noop_scan)
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("HOME", str(tmp_path))

    assert cli.main(["issue", "move-touches", "o/r#1", "o/r#2", "o/r#3", "o/r#7"]) == 0
    out = capsys.readouterr().out
    assert "Updated o/r#1" in out
    assert "Updated o/r#2" in out
    assert "Unchanged o/r#3" in out
    assert "Updated o/r#7" in out
    assert client_cls.patched["/repos/o/r/issues/1"]["body"] == (
        "## Context\n\nBody one.\n\nTouches: `a.py`" + record
    )
    assert client_cls.patched["/repos/o/r/issues/2"]["body"] == (
        "## Outcome\n\nGoal.\n\n"
        "## Context\n\nBody two.\n```\n## Not a heading\n```\n\nTouches: `b.py`\n\n"
        "## Verification\n\n- V1\n"
    )
    assert client_cls.patched["/repos/o/r/issues/7"]["body"] == (
        "## Context\n\nBody seven.\n\nTouches: `g.py`\n"
    )
    assert "/repos/o/r/issues/3" not in client_cls.patched


def test_move_touches_skips_and_lists_human_edited_issues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    issues_by_number: dict[int, dict[str, object]] = {
        4: {
            "number": 4,
            "title": "Human edited",
            "version": 1,
            "body": "Touches: `d.py`\n\n## Context\n\nBody four.\n",
        },
        5: {
            "number": 5,
            "title": "Bot edited",
            "version": 1,
            "body": "Touches: `e.py`\n\n## Context\n\nBody five.\n",
        },
    }
    edits_by_number: dict[int, list[dict[str, object]]] = {
        4: [
            {"editor": {"login": "alice", "__typename": "User"}},
            {"editor": {"login": "alice", "__typename": "User"}},
            {"editor": None},
        ],
        5: [{"editor": {"login": "tbhbdev[bot]", "__typename": "Bot"}}],
    }
    client_cls = _make_move_touches_client(issues_by_number, edits_by_number)
    monkeypatch.setattr("tbhbdev.issue_move_touches.GitHubClient", client_cls)
    monkeypatch.setattr("tbhbdev.content.issues._scan", _noop_scan)
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("HOME", str(tmp_path))

    assert cli.main(["issue", "move-touches", "o/r#4", "o/r#5"]) == 0
    out = capsys.readouterr().out
    assert "Skipped o/r#4: edited by alice, unknown\n" in out
    assert "Updated o/r#5" in out
    assert "/repos/o/r/issues/4" not in client_cls.patched
    assert "/repos/o/r/issues/5" in client_cls.patched


def test_move_touches_dry_run_on_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    issues_by_number: dict[int, dict[str, object]] = {
        6: {
            "number": 6,
            "title": "Repo issue",
            "version": 1,
            "body": "Touches: `f.py`\n\n## Context\n\nBody six.\n",
        },
    }
    client_cls = _make_move_touches_client(issues_by_number, {})
    monkeypatch.setattr("tbhbdev.issue_move_touches.GitHubClient", client_cls)
    monkeypatch.setattr("tbhbdev.content.issues._scan", _noop_scan)
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("HOME", str(tmp_path))

    assert cli.main(["issue", "move-touches", "o/r", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "Would update o/r#6" in out
    assert client_cls.patched == {}


def test_move_touches_error_exits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    issues_by_number: dict[int, dict[str, object]] = {
        8: {
            "number": 8,
            "title": "Stale",
            "version": 1,
            "body": "Touches: `h.py`\n\n## Context\n\nBody eight.\n",
        },
    }
    base_cls = _make_move_touches_client(issues_by_number, {})
    calls = 0

    class StaleClient(base_cls):  # type: ignore[valid-type, misc]
        def rest(
            self, method: str, path: str, payload: dict[str, object] | None = None
        ) -> object:
            nonlocal calls
            if method == "GET" and path == "/repos/o/r/issues/8":
                calls += 1
                res = super().rest(method, path, payload)
                if calls > 1:
                    res["version"] = 2  # type: ignore[index]
                return res
            return super().rest(method, path, payload)

    monkeypatch.setattr("tbhbdev.issue_move_touches.GitHubClient", StaleClient)
    monkeypatch.setattr("tbhbdev.content.issues._scan", _noop_scan)
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("HOME", str(tmp_path))

    assert cli.main(["issue", "move-touches", "bad-target"]) == 64
    assert cli.main(["issue", "move-touches", "o/r#8"]) == 1

    class ErrorClient(base_cls):  # type: ignore[valid-type, misc]
        def rest(self, *_args: object, **_kwargs: object) -> object:
            msg = "boom"
            raise OSError(msg)

    monkeypatch.setattr("tbhbdev.issue_move_touches.GitHubClient", ErrorClient)
    assert cli.main(["issue", "move-touches", "o/r#8"]) == 2


def test_move_touches_keeps_touches_outside_four_backtick_fence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    issues_by_number: dict[int, dict[str, object]] = {
        9: {
            "number": 9,
            "title": "Four-backtick fence",
            "version": 1,
            "body": (
                "Touches: `i.py`\n\n"
                "## Context\n\nBody.\n\n"
                "````\n```\n## Notes\n```\n````\n\n"
                "## Verification\n\n- V1\n"
            ),
        },
    }
    client_cls = _make_move_touches_client(issues_by_number, {})
    monkeypatch.setattr("tbhbdev.issue_move_touches.GitHubClient", client_cls)
    monkeypatch.setattr("tbhbdev.content.issues._scan", _noop_scan)
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("HOME", str(tmp_path))

    assert cli.main(["issue", "move-touches", "o/r#9"]) == 0
    assert client_cls.patched["/repos/o/r/issues/9"]["body"] == (
        "## Context\n\nBody.\n\n"
        "````\n```\n## Notes\n```\n````\n\n"
        "Touches: `i.py`\n\n"
        "## Verification\n\n- V1\n"
    )


def _ruling_body(number: int, **overrides: object) -> str:
    rec: dict[str, object] = {
        "id": f"decision:{number}",
        "type": "Decision",
        "status": "active",
        "reversible": True,
        "decider": "Maintainer",
        "decided_by": "@tbhb",
        "dates": {"decided": "2026-02-01"},
        "basis": ["issue:o/r#1"],
        "authority_basis": {"kind": "operator-direct", "evidence": "issue:o/r#1"},
        "undo": "Revert.",
        "links": {},
    }
    rec.update(overrides)
    body = json.dumps({"version": 1, "values": rec})
    return f"Ruling {number}.\n\n```json tbhbdev-record\n{body}\n```\n"


class _RulingClient:
    def __init__(
        self, issues: dict[str, cw.Json], fail_call: int | None = None
    ) -> None:
        self.issues = issues
        self.calls: list[tuple[str, str, cw.Json | None]] = []
        self.comments: dict[str, list[cw.Json]] = {}
        self.fail_call = fail_call

    def rest(self, method: str, path: str, payload: cw.Json | None = None) -> cw.Json:
        if method == "GET" and path.startswith("/repos/") and path.count("/") == 3:
            return {"visibility": "private", "full_name": path.removeprefix("/repos/")}
        if method == "GET" and path.endswith("/comments?per_page=100&page=1"):
            return cast(
                "cw.Json",
                cast(
                    "object",
                    self.comments.get(
                        path.removesuffix("/comments?per_page=100&page=1"), []
                    ),
                ),
            )
        if method == "GET":
            return dict(self.issues[path])
        self.calls.append((method, path, payload))
        if self.fail_call is not None and len(self.calls) == self.fail_call:
            msg = "interrupted"
            raise RuntimeError(msg)
        if method == "PATCH":
            self.issues[path] = {**self.issues[path], **(payload or {})}
        elif method == "POST" and path.endswith("/comments"):
            self.comments.setdefault(path.removesuffix("/comments"), []).append(
                {"id": 9, **(payload or {})}
            )
        return {}

    def graphql(self, query: str, variables: cw.Json) -> cw.Json:
        raise AssertionError(query, variables)


def test_withdraw_expire_and_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setattr("tbhbdev.content.issues._scan", _noop_scan)
    r1, r2, r3 = (
        cw.IssueRef("o", "r", 1),
        cw.IssueRef("o", "r", 2),
        cw.IssueRef("o", "r", 3),
    )
    client = _RulingClient(
        {
            r1.path: {"id": 1, "type": {"name": "Decision"}, "body": _ruling_body(1)},
            r2.path: {"id": 2, "type": {"name": "Decision"}, "body": _ruling_body(2)},
            r3.path: {
                "id": 3,
                "type": {"name": "Decision"},
                "body": _ruling_body(3, status="revoked"),
            },
        },
        fail_call=2,
    )
    opts = cw.DecisionOptions(client=client)
    journal = issue_journal.IssueJournal(root=tmp_path / "j")
    with journal.request("req-1"), pytest.raises(RuntimeError, match="interrupted"):
        cw.withdraw_decision(r1, "retired", effective_date="2026-04-01", opts=opts)
    client.fail_call = None
    with journal.request("req-1"):
        cw.withdraw_decision(r1, "retired", effective_date="2026-04-01", opts=opts)
    n_calls = len(client.calls)
    with journal.request("req-1"):
        cw.withdraw_decision(r1, "retired", effective_date="2026-04-01", opts=opts)
    assert len(client.calls) == n_calls
    assert len(client.comments[r1.path]) == 1
    _, v1 = cw.split_issue_record(str(client.issues[r1.path]["body"]))
    assert v1 is not None
    assert (v1["status"], v1["reason"], v1["effective_date"]) == (
        "revoked",
        "retired",
        "2026-04-01",
    )

    with pytest.raises(cw.Refused, match="unauthorized"):
        cw.withdraw_decision(
            r2, "x", opts=cw.DecisionOptions(actor="agent", client=client)
        )
    cw.expire_decision(r2, "sunset", effective_date="2026-04-02", opts=opts)
    _, v2 = cw.split_issue_record(str(client.issues[r2.path]["body"]))
    assert v2 is not None
    assert (v2["status"], v2["reason"], v2["effective_date"]) == (
        "deprecated",
        "sunset",
        "2026-04-02",
    )

    with pytest.raises(cw.Refused, match="inactive"):
        cw.withdraw_decision(r3, "x", opts=opts)
    with pytest.raises(cw.Refused, match="precedes"):
        cw.expire_decision(r2, "x", effective_date="2026-01-01", opts=opts)


def test_decision_requests_app_and_cli(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    configured: list[tuple[str, str]] = []

    class FakeClient:
        def configure(
            self, repository: str, *, projects: bool = False, app: str = "issues"
        ) -> None:
            del projects
            configured.append((repository, app))

        def rest(
            self, method: str, path: str, _payload: cw.Json | None = None
        ) -> cw.Json:
            if method == "GET" and path == "/repos/o/r":
                return {"visibility": "private", "full_name": "o/r"}
            if method == "GET" and path.endswith("/comments?per_page=100&page=1"):
                return cast("cw.Json", cast("object", []))
            return (
                {"id": 1, "type": {"name": "Decision"}, "body": _ruling_body(1)}
                if method == "GET"
                else {}
            )

    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setattr("tbhbdev.content.issues._scan", _noop_scan)
    monkeypatch.setattr(cw, "GitHubClient", FakeClient)
    cw.withdraw_decision(cw.IssueRef("o", "r", 1), "done", effective_date="2026-05-01")
    assert configured == [("o/r", "requests")]
    assert cli.main(["issue", "decision", "withdraw", "bad", "--reason", "r"]) == 64
