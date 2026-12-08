import argparse
import json
import re
from hashlib import sha256
from typing import TYPE_CHECKING, TypedDict, cast

import pytest

from tbhbdev import cli
from tbhbdev.content import issue_journal
from tbhbdev.content import issue_restore as restore

if TYPE_CHECKING:
    from pathlib import Path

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

    def graphql(self, query: str, _variables: dict[str, object]) -> dict[str, object]:
        match = re.search(r"page: (\w+)\(", query)
        if match is None:
            return {"data": {"node": {"parent": None}}}
        field = match[1]
        root = "repository" if field == "issues" else "node"
        if field == self.hidden:
            return {"data": {root: None}}
        nodes = self.connections.get(field, [])
        page = {
            "nodes": nodes,
            "totalCount": len(nodes),
            "pageInfo": {"hasNextPage": False},
        }
        return {"data": {root: {"page": page}}}


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> ExportGitHub:
    api = ExportGitHub()
    monkeypatch.setattr("tbhbdev.content.issue_read.GitHubClient", lambda: api)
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


def _reseal(recovery: Path, name: str, record: object) -> None:
    raw = json.dumps([record]).encode()
    (recovery / f"{name}-1.json").write_bytes(raw)
    manifest = json.loads((recovery / "manifest.json").read_bytes())
    manifest["payloads"][name]["pages"] = [sha256(raw).hexdigest()]
    (recovery / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def _restored(
    recovery: Path,
    stage: Path,
    capsys: pytest.CaptureFixture[str],
    *,
    apply: bool = True,
) -> _Output:
    _, sealed = _export(capsys, "--recovery", str(recovery))
    bundle = stage.parent / "bundle.json"
    bundle.write_text(json.dumps(sealed), encoding="utf-8")
    restore.run_if_requested(_namespace(bundle, stage))
    checked = _output(capsys)
    if apply:
        digest = checked["digest"]
        restore.run_if_requested(_namespace(bundle, stage, digest, apply=True))
        return _output(capsys)
    return checked


@pytest.mark.usefixtures("github")
def test_restore_installs_plans_and_watcher_state_under_restored_names(
    recovery: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stage = tmp_path / "stage"
    assert _restored(recovery, stage, capsys)["applied"] is True
    positions = json.loads((stage / "plans/plan-a.json").read_text("utf-8"))
    assert positions == {"positions": {"issue-title": 3}}
    state = {
        name: json.loads((stage / f"state/{name}.json").read_text("utf-8"))
        for name in ("leases", "retries", "seen_revisions", "completed_keys")
    }
    assert state["leases"] == [{"issue": "issue-title", "owner": "agent"}]
    assert state["retries"] == [{"issue": "issue-title", "attempt": 2}]
    assert state["seen_revisions"] == [{"issue": "issue-title", "revision": 1}]
    assert state["completed_keys"] == ["done"]

    settled = _tree(stage)
    again = _restored(recovery, stage, capsys)
    assert (again["operations"], _tree(stage)) == ([], settled)


@pytest.mark.usefixtures("github")
def test_restore_keeps_unrelated_plan_edits_and_reports_overlaps_by_id(
    recovery: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stage = tmp_path / "stage"
    _restored(recovery, stage, capsys)
    plan = stage / "plans/plan-a.json"

    plan.write_text(json.dumps({"positions": {"issue-title": 3, "mine": 1}}), "utf-8")
    _reseal(recovery, "plan_order", ["plan-a", _ADDRESS, 4])
    _restored(recovery, stage, capsys)
    assert json.loads(plan.read_text("utf-8")) == {
        "positions": {"issue-title": 4, "mine": 1}
    }

    plan.write_text(json.dumps({"positions": {"issue-title": 9}}), "utf-8")
    _reseal(recovery, "plan_order", ["plan-a", _ADDRESS, 5])
    before = _tree(stage)
    refused = _restored(recovery, stage, capsys)
    assert refused["conflicts"] == [
        f"{_ID}: plan plan-a position was edited in staging and in the bundle"
    ]
    assert (refused["applied"], _tree(stage)) == (False, before)


@pytest.mark.usefixtures("github")
def test_restore_keeps_a_position_removed_in_staging(
    recovery: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stage = tmp_path / "stage"
    _restored(recovery, stage, capsys)
    plan = stage / "plans/plan-a.json"
    plan.write_text(json.dumps({"positions": {}}), "utf-8")
    _restored(recovery, stage, capsys)
    assert json.loads(plan.read_text("utf-8")) == {"positions": {}}


@pytest.mark.usefixtures("github")
def test_restore_reports_plan_rows_it_cannot_place(
    recovery: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stage = tmp_path / "stage"
    _reseal(recovery, "plan_order", ["plan-a", "nowhere#1", 1])
    conflicts = _restored(recovery, stage, capsys, apply=False)["conflicts"]
    assert conflicts == ["nowhere#1: no restored name for plan plan-a"]

    _reseal(recovery, "plan_order", ["plan-a", _ADDRESS])
    with pytest.raises(restore.Refused):
        _restored(recovery, stage, capsys, apply=False)


def _reseal_empty(recovery: Path, name: str) -> None:
    (recovery / f"{name}-1.json").unlink()
    manifest = json.loads((recovery / "manifest.json").read_bytes())
    manifest["payloads"][name] = {"count": 0, "pages": []}
    (recovery / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


@pytest.mark.usefixtures("github")
def test_restore_of_an_issue_only_export_leaves_recovery_files_alone(
    recovery: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stage = tmp_path / "stage"
    _restored(recovery, stage, capsys)
    recovery_files = [
        stage / "plans/plan-a.json",
        stage / "state/leases.json",
        stage / restore.BASE,
    ]
    saved = {path: path.read_bytes() for path in recovery_files}

    status, plain = _export(capsys)
    assert status == 0
    assert "payloads" not in plain
    issues = cast("list[dict[str, object]]", plain["issues"])
    issues[0]["title"] = "Retitled"
    bundle = tmp_path / "plain.json"
    bundle.write_text(json.dumps(plain), encoding="utf-8")

    restore.run_if_requested(_namespace(bundle, stage))
    checked = _output(capsys)
    assert checked["conflicts"] == []
    assert checked["operations"]
    assert all(
        not op["path"].startswith(("plans/", "state/")) and op["path"] != restore.BASE
        for op in checked["operations"]
    )

    digest = checked["digest"]
    restore.run_if_requested(_namespace(bundle, stage, digest, apply=True))
    assert _output(capsys)["applied"] is True
    titles = [
        json.loads(p.read_text("utf-8"))["title"] for p in stage.glob("*/*/*.json")
    ]
    assert "Retitled" in titles
    assert {path: path.read_bytes() for path in recovery_files} == saved


@pytest.mark.usefixtures("github")
def test_restore_of_a_sealed_snapshot_without_plan_rows_removes_saved_positions(
    recovery: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stage = tmp_path / "stage"
    _restored(recovery, stage, capsys)
    plan = stage / "plans/plan-a.json"
    assert json.loads(plan.read_text("utf-8")) == {"positions": {"issue-title": 3}}

    _reseal_empty(recovery, "plan_order")
    result = _restored(recovery, stage, capsys)
    assert (result["conflicts"], result["applied"]) == ([], True)
    assert json.loads(plan.read_text("utf-8")) == {"positions": {}}
