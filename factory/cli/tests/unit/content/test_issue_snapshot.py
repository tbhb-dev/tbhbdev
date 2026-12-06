import json
from typing import TYPE_CHECKING

from tbhbdev import cli
from tbhbdev.content import issue_snapshot

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def _snapshot_replies(title_two: str = "Second issue") -> dict[str, dict[str, object]]:
    def page(nodes: list[object]) -> dict[str, object]:
        return {
            "nodes": nodes,
            "totalCount": len(nodes),
            "pageInfo": {"hasNextPage": False, "endCursor": None},
        }

    def issue(nid: str, num: int, title: str) -> dict[str, object]:
        return {
            "id": nid,
            "number": num,
            "title": title,
            "state": "OPEN",
            "body": "",
            "issueType": {"name": "Task"},
            "updatedAt": "2026-12-06T12:00:00Z",
            "lastEditedAt": None,
        }

    return {
        "repo": {
            "data": {
                "repository": {
                    "page": page(
                        [
                            issue("Issue_1", 1, "First issue"),
                            issue("Issue_2", 2, title_two),
                        ]
                    )
                }
            }
        },
        "fields_1": {
            "data": {
                "node": {
                    "page": page(
                        [
                            {
                                "field": {"name": "ID"},
                                "text": "00000000-0000-4000-8000-000000000001",
                            }
                        ]
                    )
                }
            }
        },
        "fields_2": {
            "data": {
                "node": {
                    "page": page(
                        [
                            {
                                "field": {"name": "ID"},
                                "text": "00000000-0000-4000-8000-000000000002",
                            },
                            {"field": {"name": "Priority"}, "selected": "High"},
                        ]
                    )
                }
            }
        },
        "empty": {"data": {"node": {"page": page([])}}},
        "parent": {"data": {"node": {"parent": None}}},
    }


def _mock_snapshot_graphql(
    monkeypatch: pytest.MonkeyPatch,
    replies: dict[str, dict[str, object]],
    *,
    fail_on: str | None = None,
    on_fields: object = None,
) -> None:
    def graphql(
        _client: object, query: str, variables: dict[str, object]
    ) -> dict[str, object]:
        if fail_on and fail_on in query:
            msg = "network error"
            raise OSError(msg)
        if "page: issues" in query:
            return replies["repo"]
        if "page: issueFieldValues" in query:
            if callable(on_fields):
                on_fields(variables)
            key = "fields_1" if variables.get("id") == "Issue_1" else "fields_2"
            return replies[key]
        if "parent {" in query:
            return replies["parent"]
        return replies["empty"]

    monkeypatch.setattr("tbhbdev.content.issue_client.GhClient.graphql", graphql)


def test_snapshot_bootstrap_and_failed_nested_page(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db = tmp_path / "snapshots.db"
    monkeypatch.setenv("TBHBDEV_ISSUE_SNAPSHOT_DB", str(db))
    monkeypatch.setenv("TBHBDEV_ISSUE_PRINCIPAL", "reader-a")

    # Failed nested page must not publish a snapshot or return an empty queue.
    _mock_snapshot_graphql(monkeypatch, _snapshot_replies(), fail_on="page: comments")
    assert cli.main(["issue", "list", "--repo", "octo/demo", "--fresh", "--json"]) == 2
    failed = json.loads(capsys.readouterr().out)
    assert failed["complete"] is False
    assert failed["problems"]
    offline = ["issue", "list", "--repo", "octo/demo", "--offline", "--json"]
    assert cli.main(offline) == 2
    capsys.readouterr()

    # Bootstrap captures buffered delivery changes and replays them before publish.
    def capture_during_bootstrap(variables: dict[str, object]) -> None:
        if variables.get("id") == "Issue_2":
            issue_snapshot.record_buffered_change(
                db,
                "octo/demo#2",
                "title",
                {"title": "Replayed buffered title"},
            )

    _mock_snapshot_graphql(
        monkeypatch, _snapshot_replies(), on_fields=capture_during_bootstrap
    )
    assert cli.main(["issue", "list", "--repo", "octo/demo", "--fresh", "--json"]) == 0
    ok = json.loads(capsys.readouterr().out)
    assert ok["complete"] is True
    titles = {item["address"]: item["title"] for item in ok["issues"]}
    assert titles["octo/demo#2"] == "Replayed buffered title"


def test_snapshot_paging_during_edit_and_cross_reader_rejection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db = tmp_path / "snapshots.db"
    monkeypatch.setenv("TBHBDEV_ISSUE_SNAPSHOT_DB", str(db))
    monkeypatch.setenv("TBHBDEV_ISSUE_PRINCIPAL", "reader-a")
    _mock_snapshot_graphql(monkeypatch, _snapshot_replies("Original title"))

    assert (
        cli.main(
            [
                "issue",
                "list",
                "--repo",
                "octo/demo",
                "--snapshot",
                "--limit",
                "1",
                "--json",
            ]
        )
        == 0
    )
    page1 = json.loads(capsys.readouterr().out)
    cursor = page1["next_cursor"]
    assert isinstance(cursor, str)
    assert [item["address"] for item in page1["issues"]] == ["octo/demo#1"]

    # Edit live issue while paging continues.
    _mock_snapshot_graphql(monkeypatch, _snapshot_replies("Edited title"))
    assert (
        cli.main(
            [
                "issue",
                "list",
                "--repo",
                "octo/demo",
                "--snapshot",
                "--limit",
                "1",
                "--cursor",
                cursor,
                "--json",
            ]
        )
        == 0
    )
    page2 = json.loads(capsys.readouterr().out)
    assert page2["issues"][0]["title"] == "Original title"

    # Reject cursor reuse under another reader or different query.
    monkeypatch.setenv("TBHBDEV_ISSUE_PRINCIPAL", "reader-b")
    assert (
        cli.main(
            ["issue", "list", "--repo", "octo/demo", "--snapshot", "--cursor", cursor]
        )
        == 1
    )
    capsys.readouterr()

    monkeypatch.setenv("TBHBDEV_ISSUE_PRINCIPAL", "reader-a")
    assert (
        cli.main(
            [
                "issue",
                "list",
                "--repo",
                "octo/demo",
                "--snapshot",
                "--state",
                "closed",
                "--cursor",
                cursor,
            ]
        )
        == 1
    )
    capsys.readouterr()


def test_offline_age_and_revoked_credential_refusal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db = tmp_path / "snapshots.db"
    monkeypatch.setenv("TBHBDEV_ISSUE_SNAPSHOT_DB", str(db))
    monkeypatch.setenv("TBHBDEV_ISSUE_PRINCIPAL", "reader-a")
    _mock_snapshot_graphql(monkeypatch, _snapshot_replies())

    assert cli.main(["issue", "list", "--repo", "octo/demo", "--fresh", "--json"]) == 0
    capsys.readouterr()

    # Offline read returns last complete snapshot and age.
    view_cmd = [
        "issue",
        "view",
        "octo/demo#2",
        "--offline",
        "--include",
        "fields",
        "--json",
    ]
    assert cli.main(view_cmd) == 0
    viewed = json.loads(capsys.readouterr().out)
    assert isinstance(viewed["age_seconds"], float | int)
    assert viewed["issue"]["fields"]["Priority"] == "High"

    # Revoke credential before an offline read: refuses access to restricted fields.
    issue_snapshot.revoke_credential(db, "reader-a")
    assert cli.main(view_cmd) == 1
    assert "revoked" in capsys.readouterr().err.lower()
