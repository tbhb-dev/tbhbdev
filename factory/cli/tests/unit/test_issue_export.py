import json
from typing import TYPE_CHECKING

import pytest

from tbhbdev import cli
from tbhbdev.content.issue_journal import IssueJournal
from tbhbdev.content.issue_snapshot import IssueSnapshotStore, SnapshotScope

if TYPE_CHECKING:
    from pathlib import Path

ID_1 = "12345678-1234-4234-8234-123456789ab1"
ID_2 = "12345678-1234-4234-8234-123456789ab2"
ID_3 = "12345678-1234-4234-8234-123456789ab3"


def _page(
    root: str, nodes: list[object], *, has_next: bool = False
) -> dict[str, object]:
    return {
        "data": {
            root: {
                "page": {
                    "nodes": nodes,
                    "totalCount": len(nodes) + (1 if has_next else 0),
                    "pageInfo": {"hasNextPage": has_next, "endCursor": None},
                }
            }
        }
    }


class ExportGitHub:
    def __init__(self) -> None:
        self.repo_issues: dict[str, list[dict[str, object]]] = {"o/r": []}
        self.qualified: dict[str, dict[str, object] | None] = {}
        self.connections: dict[tuple[str, str], list[object]] = {}
        self.parents: dict[str, dict[str, object] | None] = {}
        self.work_items: list[dict[str, object]] = []
        self.hide_page: tuple[str, str] | None = None

    def graphql(self, query: str, variables: dict[str, object]) -> dict[str, object]:
        result: dict[str, object] | None = None
        if "page: issues(" in query:
            repo = f"{variables['owner']}/{variables['name']}"
            result = (
                {"data": {"repository": {"page": None}}}
                if self.hide_page == ("issues", repo)
                else _page("repository", self.repo_issues.get(repo, []))
            )
        elif "issue(number:" in query:
            addr = f"{variables['owner']}/{variables['name']}#{variables['number']}"
            result = {"data": {"repository": {"issue": self.qualified.get(addr)}}}
        elif "page: items(" in query:
            result = (
                {"data": {"node": {"page": None}}}
                if self.hide_page == ("work_items", str(variables["project"]))
                else _page("node", self.work_items)
            )
        else:
            node_id = str(variables["id"])
            for field in (
                "issueFieldValues",
                "labels",
                "comments",
                "timelineItems",
                "subIssues",
                "blockedBy",
                "blocking",
                "relatesTo",
            ):
                if f"page: {field}(" in query:
                    result = (
                        {"data": {"node": {"page": None}}}
                        if self.hide_page == (field, node_id)
                        else _page("node", self.connections.get((node_id, field), []))
                    )
                    break
            if result is None:
                result = {"data": {"node": {"parent": self.parents.get(node_id)}}}
        return result


def _node(
    node_id: str,
    number: int,
    *,
    title: str = "Title",
    state: str = "OPEN",
    repo: str = "o/r",
) -> dict[str, object]:
    return {
        "id": node_id,
        "number": number,
        "title": title,
        "body": "Body",
        "state": state,
        "issueType": {"name": "Feature"},
        "updatedAt": "2026-01-01T00:00:00Z",
        "lastEditedAt": None,
        "repository": {"nameWithOwner": repo},
    }


@pytest.fixture
def env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[ExportGitHub, Path, Path]:
    api = ExportGitHub()
    journal_dir = tmp_path / "journal"
    cache_path = tmp_path / "snapshot.sqlite3"
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(journal_dir))
    monkeypatch.setenv("TBHBDEV_ISSUE_SNAPSHOT", str(cache_path))
    monkeypatch.setattr("tbhbdev.content.issue_read.GitHubClient", lambda: api)
    monkeypatch.setattr("tbhbdev.content.issue_export.GitHubClient", lambda: api)
    return api, journal_dir, cache_path


def _export(
    capsys: pytest.CaptureFixture[str], *extra: str
) -> tuple[int, dict[str, object]]:
    code = cli.main(["issue", "export", "--repo", "o/r", "--json", *extra])
    out = capsys.readouterr().out
    return code, json.loads(out)


def test_v1_export_after_deleting_read_cache_matches_receipt(
    env: tuple[ExportGitHub, Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    api, journal_dir, cache_path = env
    store = IssueSnapshotStore(cache_path, SnapshotScope("cred", ("o/r",)))
    assert store.db_path.exists()

    journal = IssueJournal(root=journal_dir)
    with journal.request("req-1", expected_revision=0, origin="vault:f1"):
        rec = journal.reserve("digest-1", ("create_issue",))
        journal.advance(rec, "create_issue", "o/r#9")
    saved = journal.receipt("req-1")
    assert saved is not None

    api.repo_issues["o/r"] = [_node("N_9", 9, title="New issue", state="CLOSED")]
    api.connections[("N_9", "issueFieldValues")] = [
        {"text": ID_1, "field": {"name": "ID"}},
        {"selected": "Ready", "field": {"name": "Readiness"}},
    ]
    api.connections[("N_9", "comments")] = [
        {"id": "C_1", "body": "Work note", "updatedAt": "2026-01-01T01:00:00Z"}
    ]
    api.connections[("N_9", "timelineItems")] = [
        {"__typename": "ClosedEvent", "createdAt": "2026-01-01T02:00:00Z"}
    ]
    api.connections[("N_9", "blockedBy")] = [
        {"number": 2, "repository": {"nameWithOwner": "o/r"}}
    ]

    cache_path.unlink()
    assert not cache_path.exists()

    code, payload = _export(capsys)
    assert code == 0
    assert payload["complete"] is True
    assert payload["watermarks"] == {"w0": 0, "w1": saved.watermark}
    [item] = payload["issues"]  # type: ignore[misc]
    assert item["id"] == ID_1
    assert item["node_id"] == "N_9"
    assert item["address"] == "o/r#9"
    assert item["state"] == "closed"
    assert item["origin"] == saved.origin == "vault:f1"
    assert item["revisions"]["journal_revision"] == saved.revisions["current"]
    assert item["revisions"]["watermark"] == saved.watermark
    assert item["fields"]["Readiness"] == "Ready"
    assert len(item["notes"]) == 1
    assert any(t.get("event") == "ClosedEvent" for t in item["transitions"])
    assert item["edges"]["blockedBy"] == ["o/r#2"]


def test_export_filters_between_watermarks_and_follows_transfer(
    env: tuple[ExportGitHub, Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    api, journal_dir, _ = env
    journal = IssueJournal(root=journal_dir)
    with journal.request("req-old", expected_revision=0, origin="import:old.md"):
        r1 = journal.reserve("d1", ("create_issue",))
        journal.advance(r1, "create_issue", "o/r#1")
    (journal.root / "watermarks.json").write_text(
        json.dumps({"seq": 1, "freeze": 1}), encoding="utf-8"
    )  # W0 = 1

    with journal.request("req-new", expected_revision=0, origin="vault:new.md"):
        r2 = journal.reserve("d2", ("create_issue",))
        journal.advance(r2, "create_issue", "o/r#2")

    api.repo_issues["o/r"] = [_node("N_1", 1, title="Old")]
    api.connections[("N_1", "issueFieldValues")] = [
        {"text": ID_1, "field": {"name": "ID"}}
    ]
    # o/r#2 was transferred to o/other#20
    api.qualified["o/r#2"] = _node("N_20", 20, title="Moved", repo="o/other")
    api.connections[("N_20", "issueFieldValues")] = [
        {"text": ID_2, "field": {"name": "ID"}}
    ]

    code, payload = _export(capsys)
    assert code == 0
    assert payload["watermarks"] == {"w0": 1, "w1": 2}
    [item] = payload["issues"]  # type: ignore[misc]
    assert item["id"] == ID_2
    assert item["address"] == "o/other#20"
    assert item["transferred_from"] == "o/r#2"
    assert item["origin"] == "vault:new.md"


def test_v2_work_member_removal_and_hidden_page_incomplete(
    env: tuple[ExportGitHub, Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    api, journal_dir, _ = env
    journal = IssueJournal(root=journal_dir)
    with journal.request("req-1", expected_revision=0, origin="vault:w1"):
        r1 = journal.reserve("d1", ("add_to_project",))
        journal.advance(
            r1, "add_to_project", "o/r#5", data={"project_item_id": "PVTI_5"}
        )

    api.repo_issues["o/r"] = [
        _node("N_5", 5, title="Closed outside Work", state="CLOSED")
    ]
    api.connections[("N_5", "issueFieldValues")] = [
        {"text": ID_1, "field": {"name": "ID"}}
    ]
    api.connections[("N_5", "timelineItems")] = [
        {"__typename": "RemovedFromProjectV2Event", "createdAt": "2026-01-02T00:00:00Z"}
    ]
    api.work_items = []

    code, payload = _export(capsys, "--work-project", "PVT_1")
    assert code == 0
    [item] = payload["issues"]  # type: ignore[misc]
    assert item["work_member"] is False
    assert item["work_removed"] is True

    # Now hide a required page (comments) and verify incomplete result.
    api.hide_page = ("comments", "N_5")
    code, payload = _export(capsys, "--work-project", "PVT_1")
    assert code == 2
    assert payload["complete"] is False
    assert any("comments" in p for p in payload["problems"])  # type: ignore[arg-type]


def test_inaccessible_transfer_or_unexplained_removal_is_incomplete(
    env: tuple[ExportGitHub, Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    api, journal_dir, _ = env
    journal = IssueJournal(root=journal_dir)
    with journal.request("req-1", expected_revision=0, origin="vault:gone"):
        r1 = journal.reserve("d1", ("create_issue",))
        journal.advance(r1, "create_issue", "o/r#99")

    api.repo_issues["o/r"] = []
    api.qualified["o/r#99"] = None

    code, payload = _export(capsys)
    assert code == 2
    assert payload["complete"] is False
    assert any("o/r#99" in p for p in payload["problems"])  # type: ignore[arg-type]
