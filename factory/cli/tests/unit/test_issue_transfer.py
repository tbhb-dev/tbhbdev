import json
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock

import httpx2
import pytest
from unit.content import snapshot_cases as sc

from tbhbdev import cli
from tbhbdev.content import issue_pickup
from tbhbdev.content import issue_snapshot as snap
lazy from tbhbdev.content_model import Json

_ID = "12345678-1234-4234-8234-123456789abc"


class TransferGitHub:
    def __init__(self) -> None:
        self.repositories: dict[str, dict[str, object]] = {
            repo: {
                "full_name": f"o/{repo}",
                "owner": {"type": "Organization"},
                "visibility": "private",
            }
            for repo in ("source", "target")
        }
        self.audiences: dict[str, list[object]] = {
            "source": [{"id": "reader"}],
            "target": [{"id": "reader"}],
        }
        self.issue: dict[str, object] | None = {
            "id": "issue-node",
            "number": 7,
            "title": "Issue title",
            "body": "Issue body",
            "state": "OPEN",
            "updatedAt": "2026-01-01T00:00:00Z",
        }
        self.details: dict[str, object] = {
            "number": 7,
            "repository": {"nameWithOwner": "o/source"},
            "body": "Issue body",
            "milestone": {"title": "Milestone", "description": None},
        }
        self.connections: dict[str, list[object]] = {
            "issueFieldValues": [{"text": _ID, "field": {"name": "ID"}}],
            "comments": [{"id": "comment-node", "body": "Comment body"}],
            "labels": [{"name": "bug", "description": "Label description"}],
            "timelineItems": [
                {"previousTitle": "Old title", "currentTitle": "Issue title"}
            ],
        }
        self.edits: dict[str, list[object]] = {
            "issue-node": [{"diff": "Issue edit", "deletedAt": None}],
            "comment-node": [{"diff": "Comment edit", "deletedAt": None}],
        }
        self.scan = Mock()

    def rest(self, method: str, path: str) -> dict[str, object]:
        assert method == "GET"
        prefix = "/repos/o/"
        assert path.startswith(prefix)
        return self.repositories[path.removeprefix(prefix)]

    def graphql(self, query: str, variables: dict[str, object]) -> dict[str, object]:
        if "issue(number:" in query:
            assert variables == {"owner": "o", "name": "source", "number": 7}
            return {"data": {"repository": {"issue": self.issue}}}
        if "page: collaborators(" in query:
            assert variables["owner"] == "o"
            return _page("repository", self.audiences[str(variables["name"])])
        if "page: userContentEdits(" in query:
            return _page("node", self.edits[str(variables["id"])])
        assert variables["id"] == "issue-node"
        for field, nodes in self.connections.items():
            if f"page: {field}(" in query:
                return _page("node", nodes)
        assert "nameWithOwner" in query
        return {"data": {"node": self.details}}


def _page(root: str, nodes: list[object]) -> dict[str, object]:
    page = {
        "nodes": nodes,
        "totalCount": len(nodes),
        "pageInfo": {"hasNextPage": False},
    }
    return {"data": {root: {"page": page}}}


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> TransferGitHub:
    api = TransferGitHub()
    monkeypatch.setattr("tbhbdev.content.issue_read.GitHubClient", lambda: api)
    monkeypatch.setattr("tbhbdev.content.issues.check_text", api.scan)
    return api


def _move(*, address: str = "O/Source#7", target: str = "O/Target") -> int:
    return cli.main(["issue", "move", address, "--repo", target, "--dry-run"])


def test_issue_move_rejects_an_unqualified_address(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert _move(address="7") == 64
    assert "qualified address" in capsys.readouterr().err


@pytest.mark.parametrize("target", ["o/source", "other/target"])
def test_issue_move_requires_another_repository_in_the_same_org(
    target: str, github: TransferGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _move(target=target) == 1
    assert "different repository in the same organization" in capsys.readouterr().err
    github.scan.assert_not_called()


@pytest.mark.parametrize(
    ("milestone", "milestone_text"),
    [({"title": "Milestone", "description": None}, "Milestone\n"), (None, "")],
)
def test_issue_move_scans_open_issue_history(
    milestone: object,
    milestone_text: str,
    github: TransferGitHub,
    capsys: pytest.CaptureFixture[str],
) -> None:
    github.details["milestone"] = milestone
    assert _move() == 0
    assert json.loads(capsys.readouterr().out) == {
        "old_address": "o/source#7",
        "destination": "o/target",
        "id": _ID,
        "capability": "open-preflight-passed",
    }
    github.scan.assert_called_once_with(
        github,
        f"Issue title\nIssue body\n{_ID}\n{milestone_text}comment-node\nComment body\n"
        "bug\nLabel description\nOld title\nIssue title\nIssue edit\nComment edit",
        "issue history",
        "PRIVATE",
        repo="o/target",
    )


def test_issue_move_marks_closed_issue_capability_unverified(
    github: TransferGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    for metadata in github.repositories.values():
        metadata["visibility"] = "public"
    github.audiences.clear()
    assert github.issue is not None
    github.issue["state"] = "CLOSED"
    assert _move() == 0
    assert json.loads(capsys.readouterr().out)["capability"] == "closed-unverified"
    github.scan.assert_not_called()


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("full_name", "o/another", "cannot confirm organization"),
        ("owner", {"type": "User"}, "cannot confirm organization"),
        ("visibility", "unknown", "cannot confirm organization"),
        ("visibility", "public", "incompatible visibility or audiences"),
    ],
)
def test_issue_move_validates_repository_metadata(
    field: str,
    value: object,
    message: str,
    github: TransferGitHub,
    capsys: pytest.CaptureFixture[str],
) -> None:
    github.repositories["target"][field] = value
    assert _move() == 1
    assert message in capsys.readouterr().err
    github.scan.assert_not_called()


@pytest.mark.parametrize(
    ("audience", "message"),
    [
        ([None], "cannot verify repository audience"),
        ([{}], "cannot verify repository audience"),
        ([{"id": "other-reader"}], "incompatible visibility or audiences"),
    ],
)
def test_issue_move_requires_verified_matching_audiences(
    audience: list[object],
    message: str,
    github: TransferGitHub,
    capsys: pytest.CaptureFixture[str],
) -> None:
    github.audiences["target"] = audience
    assert _move() == 1
    assert message in capsys.readouterr().err
    github.scan.assert_not_called()


def test_issue_move_refuses_a_missing_source(
    github: TransferGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    github.issue = None
    assert _move() == 1
    assert "cannot verify the source issue and its ID" in capsys.readouterr().err
    github.scan.assert_not_called()


@pytest.mark.parametrize(
    ("field", "value"),
    [("repository", {"nameWithOwner": "o/target"}), ("number", 8), ("body", None)],
)
def test_issue_move_verifies_the_source_address(
    field: str,
    value: object,
    github: TransferGitHub,
    capsys: pytest.CaptureFixture[str],
) -> None:
    github.details[field] = value
    assert _move() == 1
    assert "source address still names the issue" in capsys.readouterr().err
    github.scan.assert_not_called()


@pytest.mark.parametrize("edit", [None, {"deletedAt": "2026-01-01T00:00:00Z"}, {}])
def test_issue_move_refuses_incomplete_history(
    edit: object, github: TransferGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    github.edits["comment-node"] = [edit]
    assert _move() == 1
    assert "cannot scan incomplete issue history" in capsys.readouterr().err
    github.scan.assert_not_called()


_REPO = "tbhb-dev/alpha"


def _issue_json(capsys: pytest.CaptureFixture[str], *args: str) -> dict[str, Any]:
    assert cli.main(["issue", *args, "--json"]) == 0
    return json.loads(capsys.readouterr().out)


def _list_json(capsys: pytest.CaptureFixture[str], *args: str) -> dict[str, Any]:
    return _issue_json(capsys, "list", "--repo", _REPO, *args)


def _seed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    titles: list[str],
    *,
    types: list[str | None] | None = None,
) -> Path:
    db = tmp_path / "snap.sqlite3"
    store = snap.IssueSnapshotStore(db, snap.SnapshotScope("default", (_REPO,)))
    issue_types = types or [None] * len(titles)
    issues: list[object] = [
        sc.snap_issue(n, t, issue_type=it)
        for n, (t, it) in enumerate(zip(titles, issue_types, strict=True), 1)
    ]
    store.bootstrap(sc.SnapClient(lambda _q, _v: sc.snap_repo(issues)))
    monkeypatch.setenv("TBHBDEV_ISSUE_SNAPSHOT", str(db))
    return db


def _fake_live_graphql(_client: object, query: str, _v: object) -> dict[str, object]:
    node = {
        "id": "ISSUE_1",
        "number": 1,
        "title": "Live issue",
        "state": "OPEN",
        "body": "",
        "issueType": {"name": "Task"},
        "updatedAt": "2026-12-06T12:00:00Z",
        "lastEditedAt": None,
    }
    empty: dict[str, object] = {
        "nodes": [],
        "totalCount": 0,
        "pageInfo": {"hasNextPage": False, "endCursor": None},
    }
    if "issue(number:" in query:
        return {"data": {"repository": {"issue": node}}}
    if "page: issues(" in query:
        page = {**empty, "nodes": [node], "totalCount": 1}
        return {"data": {"repository": {"page": page}}}
    if "page: issueFieldValues(" in query:
        page = {
            **empty,
            "nodes": [{"field": {"name": "ID"}, "text": _ID}],
            "totalCount": 1,
        }
        return {"data": {"node": {"page": page}}}
    return {"data": {"node": {"page": empty}}}


@pytest.mark.parametrize("flag", ["--offline", "--snapshot", "--fresh"])
def test_view_and_list_accept_each_freshness_flag(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    flag: str,
) -> None:
    _seed(tmp_path, monkeypatch, ["Alpha one", "Alpha two"])
    monkeypatch.setattr(
        "tbhbdev.content.issue_client.GitHubClient.graphql", _fake_live_graphql
    )
    assert _issue_json(capsys, "view", f"{_REPO}#1", flag)["issue"]["address"] == (
        f"{_REPO}#1"
    )
    assert len(_list_json(capsys, flag)["issues"]) >= 1


@pytest.mark.parametrize(("verb", "target"), [("view", [f"{_REPO}#1"]), ("list", [])])
@pytest.mark.parametrize(
    ("first", "second"),
    [("--offline", "--snapshot"), ("--offline", "--fresh"), ("--snapshot", "--fresh")],
)
def test_view_and_list_reject_two_freshness_flags_together(
    capsys: pytest.CaptureFixture[str],
    verb: str,
    target: list[str],
    first: str,
    second: str,
) -> None:
    assert cli.main(["issue", verb, *target, first, second]) == 64
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "not allowed with argument" in captured.err


def test_list_pages_with_snap_cursor_returning_pinned_rows(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _seed(tmp_path, monkeypatch, ["First", "Second", "Third"])
    p1 = _list_json(capsys, "--snapshot", "--limit", "2")
    assert [row["title"] for row in p1["issues"]] == ["First", "Second"]
    cursor = p1["next_cursor"]
    assert isinstance(cursor, str)
    assert cursor.startswith("snap:")

    _seed(tmp_path, monkeypatch, ["Edited", "Second", "EditedThird", "Fourth"])
    p2 = _list_json(capsys, "--limit", "2", "--cursor", cursor)
    assert [row["title"] for row in p2["issues"]] == ["Third"]
    assert p2["next_cursor"] is None


def test_list_rejects_fresh_with_snap_cursor(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["issue", "list", "--fresh", "--cursor", "snap:abc"]) == 64
    assert "snapshot cursor cannot be used with --fresh" in capsys.readouterr().err


def test_offline_list_resolves_local_github_origin_without_repo(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _seed(tmp_path, monkeypatch, ["Alpha one"])
    git_mock = Mock(return_value=(0, f"git@github.com:{_REPO}.git"))
    monkeypatch.setattr("tbhbdev.content.issue_read_snapshot.git", git_mock)
    fail = Mock(side_effect=AssertionError("GitHub should not be called"))
    monkeypatch.setattr("tbhbdev.content.issue_client.GitHubClient.graphql", fail)
    monkeypatch.setattr("tbhbdev.pull_request.close.gh", fail)

    out = _issue_json(capsys, "list", "--offline")
    assert [row["title"] for row in out["issues"]] == ["Alpha one"]

    git_mock.side_effect = [
        (0, "/var/cache/agent-mirrors/github.com/tbhb-dev/tbhbdev.git"),
        (0, f"https://github.com/{_REPO}.git"),
    ]
    out = _issue_json(capsys, "list", "--offline")
    assert [row["title"] for row in out["issues"]] == ["Alpha one"]

    git_mock.side_effect = None
    git_mock.return_value = (0, f"https://gitlab.com/{_REPO}.git")
    assert cli.main(["issue", "list", "--offline", "--json"]) == 2
    assert "supply --repo" in capsys.readouterr().err


def test_snapshot_type_filter_and_legacy_missing_type_diagnostic(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db = _seed(tmp_path, monkeypatch, ["Task issue", "Untyped"], types=["Task", None])
    out = _list_json(capsys, "--offline", "--type", "Task")
    assert [row["title"] for row in out["issues"]] == ["Task issue"]

    with closing(sqlite3.connect(db)) as conn, conn:
        key = ("issue", f"{_REPO}#2")
        raw = conn.execute(
            "SELECT row_json FROM snapshot_rows WHERE kind = ? AND row_key = ?", key
        ).fetchone()
        assert raw is not None
        legacy = json.loads(raw[0])
        legacy.pop("type")
        conn.execute(
            "UPDATE snapshot_rows SET row_json = ? WHERE kind = ? AND row_key = ?",
            (json.dumps(legacy), *key),
        )

    cmd = ["issue", "list", "--repo", _REPO, "--offline", "--type", "Task"]
    assert cli.main(cmd) == 1
    assert "refresh the snapshot" in capsys.readouterr().err
    assert len(_list_json(capsys, "--offline", "--state", "open")["issues"]) == 2


def test_list_rejects_snap_cursor_with_filter_before_reading_store(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("TBHBDEV_ISSUE_SNAPSHOT", str(tmp_path / "missing.sqlite3"))
    assert cli.main(["issue", "list", "--cursor", "snap:abc", "--state", "open"]) == 64
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "snapshot cursor cannot be used with list filters" in captured.err


def _list_snapshot(*extra: str) -> int:
    base = ["issue", "list", "--repo", "tbhb-dev/alpha", "--limit", "1", "--json"]
    return cli.main([*base, *extra])


def test_list_refuses_a_snap_cursor_under_another_reader(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _seed(tmp_path, monkeypatch, ["First", "Second"])
    monkeypatch.setenv("TBHBDEV_SNAPSHOT_READER", "alice")
    assert _list_snapshot("--snapshot") == 0
    cursor = json.loads(capsys.readouterr().out)["next_cursor"]

    monkeypatch.setenv("TBHBDEV_SNAPSHOT_READER", "bob")
    assert _list_snapshot("--cursor", cursor) != 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "another reader" in captured.err


def test_offline_read_refuses_after_the_credential_is_revoked(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db = _seed(tmp_path, monkeypatch, ["First", "Second"])
    scope = snap.SnapshotScope("default", ("tbhb-dev/alpha",))
    snap.IssueSnapshotStore(db, scope).revoke_credential()
    assert cli.main(["issue", "view", "tbhb-dev/alpha#1", "--offline", "--json"]) != 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "credential revoked" in captured.err


@pytest.mark.parametrize(
    ("merged", "pr_refusal"),
    [(True, ""), (False, "unmerged PR"), (None, "missing access to PR")],
)
def test_pickup_replays_plan_order(
    merged: bool | None,
    pr_refusal: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fixture = Path(__file__).parent / "testdata" / "issue_pickup.json"
    data = json.loads(fixture.read_text(encoding="utf-8"))
    context, rows = data["context"], data["issues"]
    run = context["watcher_history"][0]
    plan = tmp_path / "plans.json"
    original = json.dumps(context)
    plan.write_text(original, encoding="utf-8")
    snapshot = SimpleNamespace(rows={"issue": rows}, age_seconds=10)
    store = Mock(run_snapshot=Mock(return_value=snapshot))
    monkeypatch.setattr(issue_pickup, "IssueSnapshotStore", Mock(return_value=store))
    monkeypatch.setattr(
        issue_pickup,
        "satisfied",
        Mock(return_value=merged, side_effect=OSError if merged is None else None),
    )
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    args = ["issue", "pickup", str(plan), "--repo", "example/demo", "--snapshot"]

    def report(status: int = 0, *options: str) -> dict[str, Any]:
        assert cli.main([*args, *options]) == status
        return json.loads(capsys.readouterr().out)

    result = report()
    assert result["selected"] == ["a" if merged else "b", "c", "free"]
    by_id = {row["id"]: row for row in result["issues"]}
    assert by_id["a"]["memberships"] == [
        {"plan": "p", "rank": 1},
        {"plan": "q", "rank": 2},
    ]
    assert by_id["b" if merged else "a"]["reasons"] == (
        ["plan p has no slots"]
        if merged
        else [f"{pr_refusal} example/demo#10", "plan q has no slots"]
    )
    assert by_id["run"]["reasons"] == ["issue already active"]

    assert [row["id"] for row in report(0, "--blocker", "done")["issues"]] == ["a"]
    filtered = report(0, "--plan", "q", "--parent", "run")
    assert [row["id"] for row in filtered["issues"]] == ["c"]
    assert plan.read_text(encoding="utf-8") == original

    rows.append(rows[0])
    assert report(2)["problems"] == [
        "incomplete pickup input: duplicate issue ID a in snapshot"
    ]
    rows.pop()

    candidate = rows[0]
    fields = cast("Json", candidate["fields"])
    fields.pop("needs")
    journal = Mock(has_pending_steps=lambda issue: issue == "example/demo#6")
    monkeypatch.setattr(issue_pickup, "IssueJournal", Mock(return_value=journal))

    def refusals() -> list[str]:
        return cast("list[str]", report()["issues"][0]["reasons"])

    for parent, blockers, reason in (
        ("first", [], "ancestor cycle at a"),
        ("unknown", [], "missing access to ancestor unknown"),
        ("done", [], "ancestor done is closed"),
        ("free", [], "pending writes for free"),
        (None, ["free"], "pending writes for free"),
        (None, ["run"], "open blocker run"),
        (None, ["unknown"], "missing access to blocker unknown"),
    ):
        candidate["graph"] = {"parent": parent, "blocked_by": blockers}
        assert refusals()[0] == reason

    candidate["graph"] = {"parent": None, "blocked_by": []}
    candidate["body"] = ""
    assert refusals()[0] == "missing or invalid Touches"
    candidate["body"] = "Touches: running/file"
    assert refusals()[0] == "path claim held by run"
    candidate["graph"] = {"parent": None, "blocked_by": ["run"]}
    fields.update(stack_on="run", stack_reason="follow-up")
    assert refusals()[0] == "stack on run is not permitted"
    run["allow_stack"] = True
    plan.write_text(json.dumps(context), encoding="utf-8")
    assert not refusals()
    snapshot.age_seconds = 301
    result = report(2)
    assert (result["selected"], result["problems"]) == ([], ["stale issue snapshot"])


@pytest.fixture
def decision_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fixture = Path(__file__).with_name("testdata") / "decision_reads.json"
    data = json.loads(fixture.read_text(encoding="utf-8"))
    repo = data["row"]["repo"]

    def ruling(number: int, title: str, **changes: object) -> dict[str, object]:
        record = data["record"] | {"id": f"decision:{number}"} | changes
        body = json.dumps({"version": 1, "values": record})
        return sc.snap_issue(number, title) | {
            "state": data["row"]["state"],
            "body": f"Ruling text.\n\n```json tbhbdev-record\n{body}\n```\n",
            "comments": sc.sp(data["row"]["comments"]),
        }

    path = tmp_path / "snapshot.db"
    monkeypatch.setenv("TBHBDEV_ISSUE_SNAPSHOT", str(path))
    monkeypatch.delenv("TBHBDEV_SNAPSHOT_CREDENTIAL", raising=False)
    store = snap.IssueSnapshotStore(path, snap.SnapshotScope("default", (repo,)))
    cases: list[object] = [
        ruling(n, title, **changes) for n, title, changes in data["cases"]
    ]
    cases.extend(
        sc.snap_issue(n, title) | fields for n, title, fields in data["issues"]
    )
    cases.extend(ruling(n, "Ceiling") for n in range(10, 22))
    store.bootstrap(sc.SnapClient(lambda _q, _v: sc.snap_repo(cases)))


def _read_decisions(
    capsys: pytest.CaptureFixture[str], *args: str
) -> dict[str, object]:
    argv = ["issue", "decision", *args, "--repo", "example/demo", "--json"]
    assert cli.main(argv) == 0
    output = capsys.readouterr().out
    assert "decision:hidden" not in output
    return cast("dict[str, object]", json.loads(output))


@pytest.mark.usefixtures("decision_snapshot")
@pytest.mark.parametrize(
    ("at", "valid", "extra"),
    [
        ("2026-05-01", "1", set()),
        ("2026-07-01", "2", {"3"}),
    ],
)
def test_decision_precedent(
    at: str, valid: str, extra: set[str], capsys: pytest.CaptureFixture[str]
) -> None:
    payload = _read_decisions(
        capsys, "precedent", "runtime", "--at", at, "--scope", "build"
    )
    rows = cast("list[dict[str, str]]", payload["decisions"])
    matches = {row["id"].removeprefix("decision:"): row for row in rows}
    assert set(matches) == {valid, "4", "5", "8", "9"} | extra
    assert matches[valid]["validity"] == "valid"
    assert matches[valid]["authority"] == "operator"
    assert all(matches[n]["authority"] == "unknown" for n in ("4", "5", "8", "9"))


@pytest.mark.usefixtures("decision_snapshot")
@pytest.mark.parametrize(
    "terms",
    [
        ("show", "decision:1"),
        ("view", "example/demo#1"),
        ("search", "runtime ruling"),
        ("list",),
    ],
)
def test_decision_read(
    terms: tuple[str, ...], capsys: pytest.CaptureFixture[str]
) -> None:
    payload = _read_decisions(capsys, *terms, "--at", "2026-07-01", "--history")
    assert cast("float", payload["index_age_seconds"]) >= 0
    rows = cast("list[dict[str, object]]", payload["decisions"])
    row = next(row for row in rows if row["id"] == "decision:1")
    assert row["state"] == "closed"
    assert row["validity"] == "superseded"
    assert row["duty"] == "Operator"
    assert row["basis"] == ["issue:example/demo#7"]
    assert row["links"] == {"superseded_by": ["decision:2"]}
    assert row["history"] == [{"body": "Recorded a correction."}]


@pytest.mark.usefixtures("decision_snapshot")
@pytest.mark.parametrize(
    ("query", "count"), [("ceiling", 10), ("unmatched", 0), ("?!", 0)]
)
def test_decision_precedent_limit_and_empty(
    query: str, count: int, capsys: pytest.CaptureFixture[str]
) -> None:
    payload = _read_decisions(capsys, "precedent", query)
    assert len(cast("list[object]", payload["decisions"])) == count
    assert payload["result"] == ("matches" if count else "no matches")


@pytest.mark.usefixtures("decision_snapshot")
def test_decision_text_and_unreadable_snapshot(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cmd = ["issue", "decision", "show", "decision:23", "--repo", "example/demo"]
    assert cli.main(cmd) == 0
    (row,) = json.loads(capsys.readouterr().out)["decisions"]
    assert row["validity"] == "invalid"
    assert row["authority"] == "unknown"
    assert cli.main([*cmd, "--at", "2025-01-01"]) == 0
    assert "not-yet-effective" in capsys.readouterr().out
    cmd[3] = "decision:missing"
    assert cli.main(cmd) == 0
    assert capsys.readouterr().out == "No matching decisions.\n"
    monkeypatch.setenv("TBHBDEV_ISSUE_SNAPSHOT", str(tmp_path))
    assert cli.main(cmd) == 1
    assert "unable to open database file" in capsys.readouterr().err


@pytest.mark.usefixtures("decision_snapshot")
@pytest.mark.parametrize(
    ("depth", "nodes", "edges"),
    [
        (0, {"decision:2"}, []),
        (
            1,
            {"decision:1", "decision:2", "decision:3"},
            [
                ["decision:2", "supersedes", "decision:1"],
                ["decision:3", "amends", "decision:2"],
            ],
        ),
    ],
)
def test_decision_graph_obeys_depth(
    depth: int,
    nodes: set[str],
    edges: list[list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    payload = _read_decisions(
        capsys, "graph", "decision:2", "--depth", str(depth), "--at", "2026-07-01"
    )
    rows = cast("list[dict[str, object]]", payload["nodes"])
    assert {row["id"] for row in rows} == nodes
    assert payload["edges"] == edges


@pytest.mark.usefixtures("decision_snapshot")
def test_decision_graph_hides_inaccessible_links_and_shows_history(
    capsys: pytest.CaptureFixture[str],
) -> None:
    payload = _read_decisions(
        capsys, "graph", "decision:8", "--depth", "0", "--history"
    )
    (row,) = cast("list[dict[str, object]]", payload["nodes"])
    assert payload["edges"] == []
    assert row["hidden_links"] == 1
    assert row["history"] == [{"body": "Recorded a correction."}]
    payload = _read_decisions(capsys, "graph", "decision:22")
    nodes = cast("list[dict[str, object]]", payload["nodes"])
    assert {"id": "issue:example/demo#7", "depth": 1, "validity": "unknown"} in nodes
    assert cli.main(["issue", "decision", "graph", "decision:2", "--depth", "x"]) == 2
    assert "expected a whole number of links" in capsys.readouterr().err


@pytest.mark.usefixtures("decision_snapshot")
def test_decision_lint_reports_broken_links_dates_and_authority_by_severity(
    capsys: pytest.CaptureFixture[str],
) -> None:
    cmd = ["issue", "decision", "lint", "--repo", "example/demo", "--at", "2026-07-01"]
    assert cli.main(cmd) == 1
    found = json.loads(capsys.readouterr().out)["findings"]
    seen = {(row["severity"], row["code"], row["id"]) for row in found}
    assert ("error", "missing-inverse", "decision:2") in seen
    assert ("error", "missing-inverse", "decision:3") in seen
    assert ("error", "authority-evidence-broken", "decision:26") in seen
    assert ("warning", "authority-unverified", "decision:4") in seen
    assert ("warning", "pending-steps", "decision:5") in seen
    assert ("error", "closed-before-decided", "decision:30") in seen
    assert ("warning", "review-before-decided", "decision:30") in seen
    assert ("warning", "unresolved-link", "decision:8") in seen
    assert ("warning", "review-overdue", "decision:27") in seen
    assert ("warning", "unresolved-link", "decision:22") not in seen
    assert ("warning", "review-overdue", "decision:28") not in seen
    assert "decision:hidden" not in json.dumps(found)
    assert ("warning", "authority-missing", "decision:23") in seen
    assert [row["severity"] for row in found] == sorted(
        (row["severity"] for row in found), key=("error", "warning").index
    )


@pytest.mark.usefixtures("decision_snapshot")
def test_decision_index_is_stable_and_check_never_rewrites(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    index = tmp_path / "index.md"
    args = ["issue", "decision", "index", "--repo", "example/demo", "--file"]
    assert cli.main([*args, str(index)]) == 0
    first = json.loads(capsys.readouterr().out)
    text = index.read_text(encoding="utf-8")
    assert list(first["months"]) == sorted(first["months"])
    assert text.index("## 2026-01") < text.index("## 2026-06")
    links = "amended_by decision:3, supersedes decision:1"
    row = f"| decision:2 | example/demo#2 | active | {links} | Replacement |"
    assert row in text
    assert cli.main([*args, str(index), "--check"]) == 0
    assert json.loads(capsys.readouterr().out)["months"] == first["months"]
    index.write_text(text.replace("Replacement", "Edited"), encoding="utf-8")
    drifted = index.read_text(encoding="utf-8")
    assert cli.main([*args, str(index), "--check"]) == 1
    assert json.loads(capsys.readouterr().out)["written"] is False
    assert index.read_text(encoding="utf-8") == drifted
    assert cli.main([*args, str(index)]) == 0
    assert index.read_text(encoding="utf-8") == text


_RENDER_SCOPE = snap.SnapshotScope("app-cred-1", ("tbhb-dev/alpha",))
_RENDER_ARGS = ["--repo", "tbhb-dev/alpha"]


def _render_client(query: str, _variables: dict[str, object]) -> dict[str, object]:
    assert "repository(" in query
    issues: list[object] = [
        sc.snap_issue(2, 'Second "quoted"'),
        sc.snap_issue(1, "First") | {"comments": sc.sp([{"id": "IC_1", "body": "Hi"}])},
    ]
    return sc.snap_repo(issues)


@pytest.fixture(name="env")
def _render_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "snapshot.sqlite3"
    snap.IssueSnapshotStore(path, _RENDER_SCOPE).bootstrap(
        sc.SnapClient(_render_client)
    )
    monkeypatch.setenv("TBHBDEV_ISSUE_SNAPSHOT", str(path))
    monkeypatch.setenv("TBHBDEV_SNAPSHOT_CREDENTIAL", "app-cred-1")
    monkeypatch.delenv("TBHBDEV_EVENT_GATEWAY", raising=False)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _render_cli(argv: list[str]) -> int:
    return cli.main(["issue", "render", *argv])


def _render_tree(root: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob("*.md"))
    }


def _render_gateway(monkeypatch: pytest.MonkeyPatch, page: dict[str, object]) -> None:
    def get(url: str, **_: object) -> httpx2.Response:
        return httpx2.Response(200, json=page, request=httpx2.Request("GET", url))

    monkeypatch.setenv("TBHBDEV_EVENT_GATEWAY", "http://gateway.example/")
    monkeypatch.setattr(httpx2, "get", get)


def test_v1_render_writes_the_expected_notes(
    env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = env / "notes"
    assert _render_cli([*_RENDER_ARGS, "--out", str(out)]) == 0
    assert capsys.readouterr().out == "Rendered 2 issue notes.\n"
    tree = _render_tree(out)
    assert sorted(tree) == ["tbhb-dev/alpha/1.md", "tbhb-dev/alpha/2.md"]
    assert tree["tbhb-dev/alpha/2.md"].decode() == (
        "---\n"
        'address: "tbhb-dev/alpha#2"\n'
        'title: "Second \\"quoted\\""\n'
        'state: "open"\n'
        "type: null\n"
        "labels: []\n"
        "fields: {}\n"
        'graph: {"blocked_by": [], "parent": null, "sub_issues": []}\n'
        "updated_at: null\n"
        "---\n\n\n"
    )
    assert (
        tree["tbhb-dev/alpha/1.md"].decode().endswith("---\n\n\n\n## Comment\n\nHi\n")
    )


def test_v2_a_gap_or_a_backlog_refuses_and_writes_nothing(
    env: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    out = env / "notes"
    stale = {"seq": 1, "received_at": "2020-01-01T00:00:00Z"}
    gap: dict[str, object] = {"gap": {"from": 1, "to": 9}, "events": [], "last_seq": 9}
    backlog: dict[str, object] = {"events": [stale], "last_seq": 1}
    for page, message in ((gap, "retention gap"), (backlog, "older than 60 seconds")):
        _render_gateway(monkeypatch, page)
        assert _render_cli([*_RENDER_ARGS, "--out", str(out)]) == 1
        assert message in capsys.readouterr().err
        assert not out.exists()


def test_v3_render_twice_is_identical_with_the_old_directories_unreadable(
    env: Path,
) -> None:
    old = env / ".tbhbdev" / "issues"
    old.mkdir(parents=True)
    (old / "note.md").write_text("keep", encoding="utf-8")
    old.chmod(0o000)
    try:
        for name in ("one", "two"):
            argv = [*_RENDER_ARGS, "--out", str(env / name)]
            assert _render_cli(argv) == 0
    finally:
        old.chmod(0o755)
    assert _render_tree(env / "one") == _render_tree(env / "two") != {}
    assert (old / "note.md").read_text(encoding="utf-8") == "keep"


def test_render_refuses_a_directory_with_notes_and_a_missing_snapshot(
    env: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    notes = env / "vault"
    notes.mkdir()
    (notes / "1.md").write_text("mine", encoding="utf-8")
    assert _render_cli([*_RENDER_ARGS, "--out", str(notes)]) == 1
    assert (notes / "1.md").read_text(encoding="utf-8") == "mine"
    assert "new or empty directory" in capsys.readouterr().err
    monkeypatch.setenv("TBHBDEV_ISSUE_SNAPSHOT", str(env / "missing.sqlite3"))
    assert _render_cli([*_RENDER_ARGS, "--out", str(env / "x")]) == 1
    assert not (env / "missing.sqlite3").exists()
