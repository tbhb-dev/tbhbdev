import argparse
import json
import re
from hashlib import sha256
from typing import TYPE_CHECKING, TypedDict, cast
from unittest.mock import Mock

import httpx2
import pytest

from tbhbdev import cli
from tbhbdev.content.issue import journal as issue_journal
from tbhbdev.content.issue import read_snapshot as reads
from tbhbdev.content.issue import restore
from tbhbdev.content.issue import snapshot as snap
from tbhbdev.content.model import Refused
from tbhbdev.testing.fakes import snapshot_graphql as sc

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

FAKE = "fake-read-value"  # Stub credential.
_SCOPE = snap.SnapshotScope("app-cred-1", ("tbhb-dev/alpha",))

_ID = "12345678-1234-4234-8234-123456789abc"
_ADDRESS = "o/source#7"
_RECOVERY_PAYLOADS = {
    "plan_order": [["plan-a", _ADDRESS, 3]],
    "leases": [{"issue": _ADDRESS, "owner": "agent"}],
    "retries": [{"issue": _ADDRESS, "attempt": 2}],
    "timers": [{"key": "retry", "due_at": "2026-01-02T00:00:00Z"}],
    "seen_revisions": [{"issue": _ADDRESS, "revision": 1}],
    "completed_keys": ["done"],
    "watcher_history": ["opened", "updated"],
    "picker": [{"id": _ID, "plan_positions": {"plan-a": 3}}],
    "precedent": [{"address": _ADDRESS, "body": "A ruling"}],
}


class ExportGitHub:
    def __init__(self) -> None:
        self.issues: list[object] = [
            {
                "id": "issue-node",
                "number": 7,
                "title": "Issue title",
                "body": "Issue body",
                "state": "CLOSED",
                "updatedAt": "2026-01-01T00:00:00Z",
            }
        ]
        self.connections: dict[str, list[object]] = {
            "issues": self.issues,
            "issueFieldValues": [{"text": _ID, "field": {"name": "ID"}}],
            "comments": [{"id": "c1", "body": "Note", "updatedAt": "2026-01-02"}],
            "blockedBy": [{"number": 3, "repository": {"nameWithOwner": "o/x"}}],
            "timelineItems": [{"__typename": "ClosedEvent", "createdAt": "2026-01-03"}],
        }
        self.hidden: str | None = None
        self.uuids: dict[str, str] = {}

    def graphql(self, query: str, _variables: dict[str, object]) -> dict[str, object]:
        match = re.search(r"page: (\w+)\(", query)
        if match is None:
            return {"data": {"node": {"parent": None}}}
        field = match[1]
        root = "repository" if field == "issues" else "node"
        if field == self.hidden:
            return {"data": {root: None}}
        nodes = self.connections.get(field, [])
        uuid = self.uuids.get(str(_variables.get("id")))
        if field == "issueFieldValues" and uuid:
            nodes = [{"text": uuid, "field": {"name": "ID"}}]
        page = {
            "nodes": nodes,
            "totalCount": len(nodes),
            "pageInfo": {"hasNextPage": False},
        }
        return {"data": {root: {"page": page}}}


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> ExportGitHub:
    api = ExportGitHub()
    monkeypatch.setattr("tbhbdev.content.issue.read.GitHubClient", lambda: api)
    return api


@pytest.fixture
def journal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> issue_journal.IssueJournal:
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    return issue_journal.IssueJournal(root=tmp_path / "journal")


def _receipt(journal: issue_journal.IssueJournal, address: str, origin: str) -> None:
    with journal.request(f"req-{address}", origin=origin):
        receipt = journal.reserve(f"digest-{address}", ["file"], address)
        journal.advance(receipt, "file", address)


def _export(
    capsys: pytest.CaptureFixture[str], *args: str
) -> tuple[int, dict[str, object]]:
    status = cli.main(["issue", "export", "--repo", "O/Source", *args])
    return status, json.loads(capsys.readouterr().out)


def test_issue_export_reports_origin_and_every_change_kind(
    github: ExportGitHub,
    journal: issue_journal.IssueJournal,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _receipt(journal, _ADDRESS, "import:abc")
    status, result = _export(capsys)
    assert (status, result["complete"], result["watermarks"]) == (
        0,
        True,
        {"start": 2, "end": 2},
    )
    [issue] = cast("list[dict[str, object]]", result["issues"])
    assert issue | {"body": None} == {
        "address": _ADDRESS,
        "node_id": "issue-node",
        "id": _ID,
        "repo": "o/source",
        "title": "Issue title",
        "state": "closed",
        "type": None,
        "revisions": {"updated_at": "2026-01-01T00:00:00Z", "body_edited_at": None},
        "body": None,
        "fields": {"ID": _ID},
        "labels": [],
        "notes": github.connections["comments"],
        "edges": {
            "subIssues": [],
            "blockedBy": ["o/x#3"],
            "blocking": [],
            "relatesTo": [],
            "parent": None,
        },
        "transitions": github.connections["timelineItems"],
        "origin": "import:abc",
        "journal_revision": 1,
    }


def test_issue_export_marks_a_hidden_page_incomplete(
    github: ExportGitHub,
    journal: issue_journal.IssueJournal,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _receipt(journal, _ADDRESS, "import:abc")
    github.hidden = "comments"
    status, result = _export(capsys)
    assert (status, result["complete"]) == (1, False)
    assert result["problems"] == ["o/source#7 comments: restricted or unavailable"]


@pytest.mark.usefixtures("github")
def test_issue_export_reports_an_unexplained_removal(
    journal: issue_journal.IssueJournal,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _receipt(journal, _ADDRESS, "import:abc")
    _receipt(journal, "o/source#8", "filed:def")
    _receipt(journal, "o/elsewhere#1", "filed:ghi")
    status, result = _export(capsys)
    assert (status, result["removed"], result["complete"]) == (
        1,
        ["o/source#8"],
        False,
    )
    assert result["problems"] == ["o/source#8: removed without a recorded transfer"]


def test_issue_export_marks_writes_during_the_export_incomplete(
    github: ExportGitHub,
    journal: issue_journal.IssueJournal,
    capsys: pytest.CaptureFixture[str],
) -> None:
    original = github.graphql

    def write_during(query: str, variables: dict[str, object]) -> dict[str, object]:
        if "page: comments(" in query:
            _receipt(journal, "o/source#9", "filed:late")
        return original(query, variables)

    github.graphql = write_during  # type: ignore[method-assign]
    status, result = _export(capsys)
    assert (status, result["watermarks"]) == (1, {"start": 0, "end": 2})
    assert "journal advanced during export: 0 to 2" in cast(
        "list[str]", result["problems"]
    )


@pytest.fixture
def recovery(tmp_path: Path, journal: issue_journal.IssueJournal) -> Path:
    _receipt(journal, _ADDRESS, "import:abc")
    root = tmp_path / "recovery"
    root.mkdir()
    payloads = {}
    for name, records in _RECOVERY_PAYLOADS.items():
        pages = []
        for number, record in enumerate(records, 1):
            raw = json.dumps([record]).encode()
            (root / f"{name}-{number}.json").write_bytes(raw)
            pages.append(sha256(raw).hexdigest())
        payloads[name] = {"count": len(records), "pages": pages}
    (root / "manifest.json").write_text(
        json.dumps(
            {
                "repositories": ["o/source"],
                "watermarks": {"start": 2, "end": 2},
                "revisions": {
                    _ADDRESS: {
                        "node_id": "issue-node",
                        "github": {
                            "updated_at": "2026-01-01T00:00:00Z",
                            "body_edited_at": None,
                        },
                        "journal": 1,
                    }
                },
                "payloads": payloads,
            }
        ),
        encoding="utf-8",
    )
    return root


@pytest.mark.usefixtures("github")
def test_export_seals_only_after_the_last_journal_page_arrives(
    recovery: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    page = recovery / "watcher_history-2.json"
    saved = page.read_bytes()
    page.unlink()
    status, refused = _export(capsys, "--recovery", str(recovery))
    assert (status, refused["complete"]) == (1, False)
    assert "manifest_sha256" not in refused

    page.write_bytes(saved)
    status, sealed = _export(capsys, "--recovery", str(recovery))
    assert (status, sealed["complete"]) == (0, True)
    payloads = cast("dict[str, list[str]]", sealed["payloads"])
    for name, records in _RECOVERY_PAYLOADS.items():
        assert [json.loads(raw)[0] for raw in payloads[name]] == records

    bundle = tmp_path / "bundle.json"
    bundle.write_text(json.dumps(sealed), encoding="utf-8")
    assert (
        cli.main(
            ["issue", "restore", str(bundle), "--staging", str(tmp_path / "stage")]
        )
        == 0
    )


@pytest.mark.usefixtures("github")
def test_export_refuses_to_seal_pending_journal_writes(
    recovery: Path,
    journal: issue_journal.IssueJournal,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with journal.request("pending"):
        journal.reserve("pending-digest", ["file"], _ADDRESS)

    status, refused = _export(capsys, "--recovery", str(recovery))
    assert (status, refused["complete"]) == (1, False)
    assert refused["problems"] == ["issue journal has pending writes"]


@pytest.mark.usefixtures("github")
@pytest.mark.parametrize(
    ("field", "message"),
    [
        ("repositories", "repository scope does not match"),
        ("revisions", "issue revisions do not match"),
        ("watermarks", "manifest watermarks do not match"),
        ("payloads", "must list every recovery payload"),
    ],
)
def test_export_refuses_a_manifest_that_does_not_match(
    recovery: Path, capsys: pytest.CaptureFixture[str], field: str, message: str
) -> None:
    path = recovery / "manifest.json"
    manifest = json.loads(path.read_bytes())
    manifest[field] = {}
    path.write_text(json.dumps(manifest), encoding="utf-8")
    status, refused = _export(capsys, "--recovery", str(recovery))
    assert (status, refused["complete"]) == (1, False)
    assert message in cast("list[str]", refused["problems"])[0]
    assert "manifest_sha256" not in refused


@pytest.mark.usefixtures("github")
@pytest.mark.parametrize(
    ("count", "raw", "message"),
    [
        (2, b"[1]", "expected 2 records, found 1"),
        (True, b"[1]", "expected a record count and ordered page hashes"),
        (1, b"{}", "expected a JSON array"),
    ],
)
def test_export_refuses_invalid_payload_pages(
    recovery: Path,
    capsys: pytest.CaptureFixture[str],
    count: object,
    raw: bytes,
    message: str,
) -> None:
    (recovery / "plan_order-1.json").write_bytes(raw)
    path = recovery / "manifest.json"
    manifest = json.loads(path.read_bytes())
    manifest["payloads"]["plan_order"] = {
        "count": count,
        "pages": [sha256(raw).hexdigest()],
    }
    path.write_text(json.dumps(manifest), encoding="utf-8")

    status, refused = _export(capsys, "--recovery", str(recovery))
    assert (status, refused["complete"]) == (1, False)
    assert message in cast("list[str]", refused["problems"])[0]


@pytest.mark.usefixtures("github")
@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"complete": False}, "the issue export is incomplete"),
        ({"manifest": None}, "incomplete recovery seal"),
        ({"manifest_sha256": ""}, "recovery manifest sha256 mismatch"),
        ({"issues": []}, "recovery issue payload count or sha256 mismatch"),
        ({"watermarks": {"start": 2, "end": 3}}, "needs a stable issue journal"),
    ],
)
def test_restore_refuses_an_invalid_seal(
    recovery: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    changes: dict[str, object],
    message: str,
) -> None:
    status, sealed = _export(capsys, "--recovery", str(recovery))
    assert status == 0
    sealed.update(changes)
    bundle = tmp_path / "bundle.json"
    bundle.write_text(json.dumps(sealed), encoding="utf-8")

    assert (
        cli.main(
            ["issue", "restore", str(bundle), "--staging", str(tmp_path / "stage")]
        )
        == 1
    )
    assert message in capsys.readouterr().err


@pytest.mark.usefixtures("github")
def test_plan_position_and_payload_bytes_are_covered_by_the_seal(
    recovery: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = ("--recovery", str(recovery))
    _, original = _export(capsys, *args)
    path = recovery / "plan_order-1.json"
    raw = path.read_bytes().replace(b", 3", b", 4")
    path.write_bytes(raw)
    status, refused = _export(capsys, *args)
    assert (status, refused["complete"]) == (1, False)
    assert "sha256" in cast("list[str]", refused["problems"])[0]

    path = recovery / "manifest.json"
    manifest = json.loads(path.read_bytes())
    manifest["payloads"]["plan_order"]["pages"] = [sha256(raw).hexdigest()]
    path.write_text(json.dumps(manifest), encoding="utf-8")
    status, changed = _export(capsys, *args)
    assert status == 0
    assert original["manifest_sha256"] != changed["manifest_sha256"]

    bundle = tmp_path / "bundle.json"
    payloads = cast("dict[str, list[str]]", changed["payloads"])
    payloads["plan_order"][0] += " "
    bundle.write_text(json.dumps(changed), encoding="utf-8")
    assert (
        cli.main(
            ["issue", "restore", str(bundle), "--staging", str(tmp_path / "stage")]
        )
        == 1
    )
    assert "sha256" in capsys.readouterr().err


_NOTES = [{"id": "c1", "body": "Note", "updatedAt": "2026-01-02"}]


def _issue(address: str, title: str, **extra: object) -> dict[str, object]:
    no_notes: list[object] = []
    return {
        "address": address,
        "title": title,
        "state": "open",
        "id": None,
        "fields": {"ID": _ID},
        "notes": no_notes,
        "edges": {"blockedBy": ["o/x#3"]},
        "transitions": [{"__typename": "ClosedEvent", "createdAt": "2026-01-03"}],
        "origin": None,
    } | extra


def _bundle(tmp_path: Path, issues: list[dict[str, object]]) -> Path:
    path = tmp_path / "bundle.json"
    path.write_text(json.dumps({"issues": issues}), encoding="utf-8")
    return path


def _namespace(
    bundle: Path, staging: Path, digest: str | None = None, *, apply: bool = False
) -> argparse.Namespace:
    return argparse.Namespace(
        verb="restore", bundle=bundle, staging=staging, digest=digest, apply=apply
    )


def _tree(staging: Path) -> dict[str, str]:
    return {
        str(p.relative_to(staging)): sha256(p.read_bytes()).hexdigest()
        for p in sorted(staging.rglob("*"))
        if p.is_file()
    }


class _Output(TypedDict):
    digest: str
    applied: bool
    operations: list[dict[str, str]]
    conflicts: list[str]


def _output(capsys: pytest.CaptureFixture[str]) -> _Output:
    return cast("_Output", json.loads(capsys.readouterr().out))


@pytest.fixture
def staging(tmp_path: Path) -> Path:
    old = tmp_path / "staging" / "private" / "open" / "old-title.json"
    old.parent.mkdir(parents=True)
    old.write_text(json.dumps(_issue("o/old#3", "Old title", id=_ID)), encoding="utf-8")
    return tmp_path / "staging"


def test_restore_checks_then_applies_and_repeats_without_changes(
    tmp_path: Path, staging: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    moved = _issue(
        "o/new#9", "Old title", id=_ID, previous=["o/old#3"], state="closed"
    ) | {"notes": _NOTES, "origin": "import:abc"}
    filed = _issue("o/new#10", "Same title", origin="filed:def", visibility="public")
    bundle = _bundle(tmp_path, [moved, filed, _issue("o/new#11", "Same title")])
    before = _tree(staging)

    assert restore.run_if_requested(_namespace(bundle, staging)) == 0
    checked = _output(capsys)
    assert _tree(staging) == before
    assert [(o["op"], o["path"]) for o in checked["operations"]] == [
        ("create", "public/open/same-title.json"),
        ("create", "private/open/same-title-2.json"),
        ("move", "private/closed/old-title.json"),
        ("replace", "private/closed/old-title.json"),
    ]

    digest = checked["digest"]
    assert (
        restore.run_if_requested(_namespace(bundle, staging, digest, apply=True)) == 0
    )
    assert _output(capsys)["applied"] is True
    restored = {
        path: json.loads((staging / path).read_text(encoding="utf-8"))
        for path in _tree(staging)
        if path != restore.JOURNAL
    }
    assert restored == {
        "private/closed/old-title.json": moved,
        "public/open/same-title.json": filed,
        "private/open/same-title-2.json": _issue("o/new#11", "Same title"),
    }
    done = json.loads((staging / restore.JOURNAL).read_text(encoding="utf-8"))
    assert done["status"] == "done"
    assert [o["sha256"] for o in done["operations"]] == [
        o["sha256"] for o in checked["operations"]
    ]

    settled = _tree(staging)
    assert (
        restore.run_if_requested(_namespace(bundle, staging, digest, apply=True)) == 0
    )
    assert (_output(capsys)["operations"], _tree(staging)) == ([], settled)


def test_restore_refuses_a_corrupted_payload_and_keeps_the_staging_tree(
    tmp_path: Path, staging: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = _bundle(tmp_path, [_issue("o/new#10", "New")])
    restore.run_if_requested(_namespace(bundle, staging))
    digest = _output(capsys)["digest"]
    bundle.write_text(bundle.read_text("utf-8").replace("New", "Bad"), "utf-8")
    before = _tree(staging)

    status = restore.run_if_requested(_namespace(bundle, staging, digest, apply=True))
    assert (status, _tree(staging)) == (1, before)
    assert _output(capsys)["conflicts"] == [
        f"bundle digest {sha256(bundle.read_bytes()).hexdigest()} is not {digest}"
    ]


def test_restore_reports_base_conflicts_without_writing(
    tmp_path: Path, staging: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    twice = [_issue("o/new#10", "A"), _issue("o/new#10", "B")]
    bundle = _bundle(tmp_path, twice)
    before = _tree(staging)
    assert restore.run_if_requested(_namespace(bundle, staging)) == 1
    assert _output(capsys)["conflicts"] == [
        "o/new#10: duplicate, ambiguous or unplaceable record"
    ]
    assert _tree(staging) == before


def test_restore_apply_needs_a_digest(tmp_path: Path, staging: Path) -> None:
    bundle = _bundle(tmp_path, [])
    with pytest.raises(restore.Refused):
        restore.run_if_requested(_namespace(bundle, staging, apply=True))


def test_restore_rejects_a_bundle_that_is_not_an_export(
    tmp_path: Path, staging: Path
) -> None:
    bundle = tmp_path / "bundle.json"
    bundle.write_text('{"issues": [{"title": "x"}]}', encoding="utf-8")
    with pytest.raises(restore.Refused):
        restore.run_if_requested(_namespace(bundle, staging))


def _world(titles: dict[int, str], items: list[str]) -> sc.SnapClient:
    status = sc.sp([{"name": "Todo", "field": {"name": "Status"}}])
    nodes = {i: {"id": i, "fieldValues": status} for i in items}

    def handle(query: str, variables: dict[str, object]) -> dict[str, object]:
        if "issue(number" in query:
            number = int(str(variables["number"]))
            found = sc.snap_issue(number, titles[number]) if number in titles else None
            return {"data": {"repository": {"issue": found}}}
        if "$item" in query:
            return {"data": {"node": nodes.get(str(variables["item"]))}}
        if "repository(" in query:
            return sc.snap_repo([sc.snap_issue(n, t) for n, t in titles.items()])
        project = {"id": "PVT_WORK", "items": sc.sp(list(nodes.values()))}
        return {"data": {"node": project}}

    return sc.SnapClient(handle)


def _work_store(path: Path, world: sc.SnapClient) -> snap.IssueSnapshotStore:
    store = snap.IssueSnapshotStore(path, _SCOPE)
    store.bootstrap(world, work_project="PVT_WORK")
    return store


def test_v1_refresh_matches_a_full_read_after_dropped_repeated_reordered_hints(
    tmp_path: Path,
) -> None:
    store = _work_store(tmp_path / "s.sqlite3", _world({1: "a", 2: "b"}, ["I1", "I2"]))
    after = _world({1: "edited", 2: "b"}, ["I1"])
    deliveries = [
        reads.Delivery("d3", "work_item", "I2"),
        reads.Delivery("d2", "issue", "tbhb-dev/alpha#1"),
        reads.Delivery("d3", "work_item", "I2"),
        reads.Delivery("d2", "issue", "tbhb-dev/Alpha#1"),
    ]
    reads.refresh_events(store, after, deliveries, 7)
    full = _work_store(tmp_path / "full.sqlite3", after)
    for kind in ("issue", "work_item"):
        assert store.list_rows(kind) == full.list_rows(kind)
    assert [r["item_id"] for r in store.list_rows("work_item")] == ["I1"]
    assert store.event_cursor() == 7
    with pytest.raises(Refused, match="access set"):
        reads.refresh_events(store, after, [reads.Delivery("d4", "issue", "x/y#1")], 9)


def test_v2_failed_fetch_keeps_rows_and_cursor(tmp_path: Path) -> None:
    store = _work_store(tmp_path / "s.sqlite3", _world({1: "a"}, ["I1"]))
    reads.refresh_events(store, _world({1: "a"}, ["I1"]), [], 3)
    rows = [store.list_rows(k) for k in ("issue", "work_item")]
    world = _world({1: "edited"}, [])

    def fail(query: str, variables: dict[str, object]) -> dict[str, object]:
        if "$item" in query:
            raise RuntimeError
        return world.graphql(query, variables)

    deliveries = [
        reads.Delivery("d1", "issue", "tbhb-dev/alpha#1"),
        reads.Delivery("d2", "work_item", "I1"),
    ]
    with pytest.raises(Refused, match="I1"):
        reads.refresh_events(store, sc.SnapClient(fail), deliveries, 9)
    assert [store.list_rows(k) for k in ("issue", "work_item")] == rows
    assert store.event_cursor() == 3


def test_v3_list_with_the_gateway_configured_refreshes_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "s.sqlite3"
    _work_store(path, _world({1: "a"}, []))
    ops = _gateway_env(monkeypatch, path)
    hints = [
        {"delivery_id": "w", "payload": {"projects_v2_item": {"node_id": "I9"}}},
        {"seq": 3, "payload": {"projects_v2_item": {"node_id": 5}}},
        {"seq": 2},
    ]
    events = [_issue_event(4, "tbhb-dev/alpha", 1), *hints]
    seen = _pages(monkeypatch, {0: {"events": events, "last_seq": 4}})
    monkeypatch.setattr(reads, "GitHubClient", lambda: _world({1: "edited"}, []))
    assert _list(ops) == 0
    assert [r["title"] for r in cast("Mock", ops.emit).call_args[0][2]] == ["edited"]
    assert seen == [0, 4]
    monkeypatch.setattr(httpx2, "get", Mock(side_effect=httpx2.ConnectError("down")))
    with pytest.raises(Refused, match="gateway read failed"):
        _list(ops)


def test_v4_refresh_refuses_a_bad_address_and_an_unpublished_store(
    tmp_path: Path,
) -> None:
    world = _world({}, [])
    with pytest.raises(Refused, match="invalid issue address"):
        reads.fetch_issue(world, "no-number")
    store = snap.IssueSnapshotStore(tmp_path / "empty.sqlite3", _SCOPE)
    with pytest.raises(Refused, match="no snapshot published"):
        store.apply_refresh({}, {}, 1)


def _gateway_env(monkeypatch: pytest.MonkeyPatch, path: Path) -> reads.SnapshotReadOps:
    monkeypatch.setenv("TBHBDEV_ISSUE_SNAPSHOT", str(path))
    monkeypatch.setenv("TBHBDEV_SNAPSHOT_CREDENTIAL", "app-cred-1")
    monkeypatch.setenv("TBHBDEV_EVENT_GATEWAY", "http://gateway.example/")
    monkeypatch.setenv("TBHBDEV_EVENT_GATEWAY_TOKEN", FAKE)
    unused = Mock()
    return reads.SnapshotReadOps(str, unused, unused, unused, Mock(return_value=0))


def _list(ops: reads.SnapshotReadOps, *, offline: bool = False) -> int:
    args = argparse.Namespace(
        repo=["tbhb-dev/alpha"], include=None, limit=None, cursor=0, offline=offline
    )
    return reads.run_snapshot_read(args, {}, None, ops)


def _pages(
    monkeypatch: pytest.MonkeyPatch, pages: dict[int, dict[str, object]]
) -> list[int]:
    seen: list[int] = []

    def get(
        url: str, params: dict[str, int], headers: dict[str, str], timeout: float
    ) -> httpx2.Response:
        assert (headers, timeout > 0) == ({"Authorization": f"Bearer {FAKE}"}, True)
        seen.append(params["after"])
        page = pages.get(params["after"], {"events": [], "last_seq": params["after"]})
        return httpx2.Response(200, json=page, request=httpx2.Request("GET", url))

    monkeypatch.setattr(httpx2, "get", get)
    return seen


def _issue_event(seq: int, repo: str, number: int) -> dict[str, object]:
    payload = {"issue": {"number": number}, "repository": {"full_name": repo}}
    return {"seq": seq, "payload": payload}


def test_v5_explicit_offline_list_never_contacts_the_gateway(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "s.sqlite3"
    _work_store(path, _world({1: "a"}, []))
    ops = _gateway_env(monkeypatch, path)
    contacted: list[object] = []

    def down(*a: object, **_k: object) -> httpx2.Response:
        contacted.append(a)
        msg = "down"
        raise httpx2.ConnectError(msg)

    monkeypatch.setattr(httpx2, "get", down)
    monkeypatch.setattr(reads, "GitHubClient", lambda: contacted.append("gh"))
    assert _list(ops, offline=True) == 0
    assert [r["title"] for r in cast("Mock", ops.emit).call_args[0][2]] == ["a"]
    assert contacted == []
    with pytest.raises(Refused, match="gateway read failed"):
        _list(ops)
    assert ("http://gateway.example/v1/events",) in contacted


def test_v6_unrelated_page_advances_the_cursor_and_mixed_pages_fetch_in_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "s.sqlite3"
    store = _work_store(path, _world({1: "a"}, []))
    ops = _gateway_env(monkeypatch, path)
    fetched: list[object] = []
    world = _world({1: "edited"}, [])

    def record(query: str, variables: dict[str, object]) -> dict[str, object]:
        fetched.append(variables)
        return world.graphql(query, variables)

    monkeypatch.setattr(reads, "GitHubClient", lambda: sc.SnapClient(record))
    seen = _pages(
        monkeypatch,
        {
            0: {"events": [_issue_event(1, "other/repo", 5)], "last_seq": 1},
            1: {
                "events": [
                    _issue_event(2, "other/repo", 6),
                    _issue_event(3, "TBHB-dev/Alpha", 1),
                ],
                "last_seq": 3,
            },
        },
    )
    assert _list(ops) == 0
    assert seen == [0, 1, 3]
    assert [v["number"] for v in cast("list[dict[str, int]]", fetched)] == [1]
    assert [r["title"] for r in store.list_rows("issue")] == ["edited"]
    assert store.event_cursor() == 3


def test_v7_gap_refuses_and_keeps_the_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "s.sqlite3"
    store = _work_store(path, _world({1: "a"}, []))
    reads.refresh_events(store, _world({1: "a"}, []), [], 2)
    rows = store.list_rows("issue")
    ops = _gateway_env(monkeypatch, path)
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    world = _world({1: "a"}, [])
    monkeypatch.setattr(reads, "GitHubClient", lambda: world)
    gap, late = {"from": 3, "to": 9}, _issue_event(10, "tbhb-dev/alpha", 1)
    page = {"gap": gap, "events": [late], "last_seq": 10}

    def keeps(pages: dict[int, dict[str, object]], run: Callable[[], object]) -> None:
        _pages(monkeypatch, pages)
        with pytest.raises(Refused, match=r"3 through 9.*resynchronization"):
            run()
        assert (store.list_rows("issue"), store.event_cursor()) == (rows, 2)

    empty = {2: {**page, "events": [], "last_seq": 9}}
    keeps({2: page}, lambda: _list(ops))
    cast("Mock", ops.emit).assert_not_called()
    keeps(empty, lambda: _list(ops))


def test_issue_refresh_applies_gateway_events_and_reports_cursor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "s.sqlite3"
    store = _work_store(path, _world({1: "original"}, []))
    _gateway_env(monkeypatch, path)
    monkeypatch.setattr(reads, "GitHubClient", lambda: _world({1: "edited"}, []))
    seen = _pages(
        monkeypatch,
        {0: {"events": [_issue_event(1, "tbhb-dev/alpha", 1)], "last_seq": 1}},
    )
    argv = ["issue", "refresh", "--repo", "tbhb-dev/alpha"]
    assert cli.main(argv) == 0
    assert json.loads(capsys.readouterr().out) == {"cursor": 1}
    assert seen == [0, 1]
    assert store.event_cursor() == 1
    assert [r["title"] for r in store.list_rows("issue")] == ["edited"]

    monkeypatch.delenv("TBHBDEV_EVENT_GATEWAY")
    assert cli.main(argv) == 1
    assert "TBHBDEV_EVENT_GATEWAY must name" in capsys.readouterr().err
    assert store.event_cursor() == 1


def test_snapshot_cursor_pins_rows_and_refuses_other_readers_or_queries(
    tmp_path: Path,
) -> None:
    store = _work_store(tmp_path / "s.sqlite3", _world({1: "a", 2: "b"}, []))
    original = store.list_rows("issue")
    first, cursor = store.page("issue", "alice", limit=1)
    assert cursor is not None
    _, sid, query, reader, offset = cursor.split(":")
    for token, who, limit, message in [
        (cursor, "bob", 1, "another reader"),
        (cursor, "alice", 2, "another query"),
        (f"snap:{sid}:{query}:{reader}:x", "alice", 1, "invalid snapshot cursor"),
        (
            f"other:{sid}:{query}:{reader}:{offset}",
            "alice",
            1,
            "invalid snapshot cursor",
        ),
        (f"snap:{'0' * 16}:{query}:{reader}:{offset}", "alice", 1, "unknown snapshot"),
    ]:
        with pytest.raises(Refused, match=message):
            store.page("issue", who, limit=limit, cursor=token)

    store.bootstrap(_world({1: "edited"}, []))
    last, end = store.page("issue", "alice", limit=1, cursor=cursor)
    assert first + last == original
    assert end is None
    assert [row["title"] for row in store.list_rows("issue")] == ["edited"]


def test_snapshot_reads_require_a_published_snapshot_or_an_authorized_client(
    tmp_path: Path,
) -> None:
    store = snap.IssueSnapshotStore(tmp_path / "s.sqlite3", _SCOPE)
    with pytest.raises(Refused, match="no snapshot published"):
        store.page("issue", "alice", limit=1)
    with pytest.raises(Refused, match="no snapshot published"):
        store.run_snapshot(offline=True)
    with pytest.raises(Refused, match="limit"):
        store.page("issue", "alice", limit=0)
    with pytest.raises(Refused, match="authorized client"):
        store.run_snapshot()

    checkpoint = Mock(return_value=7)
    fresh = store.run_snapshot(_world({1: "new"}, []), checkpoint=checkpoint)
    checkpoint.assert_called_once_with(0)
    assert store.event_cursor() == 7
    assert [row["title"] for row in fresh.rows["issue"]] == ["new"]
    assert store.run_snapshot(offline=True).rows == fresh.rows


def _ruling(number: int, key: str, **changes: object) -> dict[str, object]:
    record = {
        "type": "Decision",
        "id": key,
        "status": "active",
        "decider": "Maintainer",
        "decided_by": "@tbhb",
        "duty": "Operator",
        "reversible": True,
        "dates": {"decided": "2026-01-01"},
        "basis": ["issue:o/source#9"],
        "undo": "Restore the earlier rule.",
        "authority_basis": {"kind": "operator-direct", "evidence": "issue:o/source#9"},
    } | changes
    body = json.dumps({"version": 1, "values": record})
    return {
        "id": f"node-{number}",
        "number": number,
        "title": f"Ruling {number}",
        "body": f"Text.\n\n```json tbhbdev-record\n{body}\n```\n",
        "state": "OPEN",
        "updatedAt": "2026-01-01T00:00:00Z",
    }


def test_decision_export_is_the_decision_subset_of_a_full_export(
    github: ExportGitHub,
    journal: issue_journal.IssueJournal,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _receipt(journal, _ADDRESS, "import:abc")
    github.issues[:] = [
        _ruling(7, "decision:1", links={"supersedes": ["decision:2"]}),
        _ruling(
            8,
            "decision:2",
            status="superseded",
            links={"superseded_by": ["decision:1"]},
        ),
        _ruling(9, "decision:3"),
        _ruling(10, "decision:4"),
    ]
    _, full = _export(capsys)
    status, scoped = _export(capsys, "--decision", "decision:1")
    assert status == 0
    assert scoped["watermarks"] == full["watermarks"]
    rows = cast("list[dict[str, object]]", full["issues"])
    assert scoped["issues"] == [r for r in rows if r["address"] != "o/source#10"]
    [first, _] = cast("list[dict[str, object]]", scoped["decisions"])
    assert first["authority"] == "operator"
    assert first["evidence"] == "issue:o/source#9"
    assert first["links"] == {"supersedes": ["decision:2"]}
    assert all(r["notes"] == github.connections["comments"] for r in rows)


def test_decision_export_carries_an_issue_cited_by_uuid(
    github: ExportGitHub,
    journal: issue_journal.IssueJournal,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _receipt(journal, _ADDRESS, "import:abc")
    cited, other = "aaaaaaaa-1234-4234-8234-123456789abc", _ID[::-1]
    evidence = f"issue:{cited}"
    github.uuids = {"node-11": cited, "node-12": other}
    plain = {"title": "Plain", "body": "Body", "state": "OPEN"}
    github.issues[:] = [
        _ruling(
            7,
            "decision:1",
            basis=[evidence],
            authority_basis={"kind": "operator-direct", "evidence": evidence},
        ),
        {**plain, "id": "node-11", "number": 11, "updatedAt": "2026-01-01"},
        {**plain, "id": "node-12", "number": 12, "updatedAt": "2026-01-01"},
    ]
    _, full = _export(capsys)
    status, scoped = _export(capsys, "--decision", "decision:1")
    assert status == 0
    [decision] = cast("list[dict[str, object]]", scoped["decisions"])
    assert decision["authority"] == "operator"
    rows = cast("list[dict[str, object]]", full["issues"])
    assert [r["address"] for r in scoped["issues"]] == ["o/source#7", "o/source#11"]
    assert scoped["issues"] == [r for r in rows if r["address"] != "o/source#12"]


def test_issue_export_uses_inline_connections_without_per_issue_queries(
    github: ExportGitHub,
    journal: issue_journal.IssueJournal,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _receipt(journal, _ADDRESS, "import:abc")
    calls: list[str] = []

    def _page(nodes: list[object]) -> dict[str, object]:
        return {
            "nodes": nodes,
            "totalCount": len(nodes),
            "pageInfo": {"hasNextPage": False},
        }

    inline_issue = {
        **cast("dict[str, object]", github.issues[0]),
        "issueFieldValues": _page([{"text": _ID, "field": {"name": "ID"}}]),
        "labels": _page([]),
        "comments": _page(github.connections["comments"]),
        "parent": None,
        "subIssues": _page([]),
        "blockedBy": _page(github.connections["blockedBy"]),
        "blocking": _page([]),
        "relatesTo": _page([]),
        "timelineItems": _page(github.connections["timelineItems"]),
    }

    def graphql(query: str, _variables: dict[str, object]) -> dict[str, object]:
        calls.append(query)
        assert "page: issues(" in query
        return {"data": {"repository": {"page": _page([inline_issue])}}}

    github.graphql = graphql  # type: ignore[method-assign]
    status, result = _export(capsys)
    assert status == 0
    assert result["complete"] is True
    assert len(calls) == 1
    [issue] = cast("list[dict[str, object]]", result["issues"])
    assert issue["id"] == _ID
    assert issue["edges"] == {
        "subIssues": [],
        "blockedBy": ["o/x#3"],
        "blocking": [],
        "relatesTo": [],
        "parent": None,
    }
    assert issue["transitions"] == github.connections["timelineItems"]
