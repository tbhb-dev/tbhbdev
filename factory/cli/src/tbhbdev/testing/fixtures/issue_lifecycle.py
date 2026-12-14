# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Prepare CLI issue creation and snapshot responses for tests."""

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tbhbdev.content.issue import read, read_snapshot
from tbhbdev.pull_request import issue_creation
from tbhbdev.testing.fakes import snapshot_graphql

if TYPE_CHECKING:
    from pytest_mock import MockerFixture, MockType

    from tbhbdev.content.issue.snapshot import IssueSnapshotStore
    from tbhbdev.support.json import Json


REPO = "tbhb-dev/tbhbdev"
REQUEST = "12345678-1234-4234-8234-123456789abc"


@pytest.fixture
def create_args(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> list[str]:
    """Prepare arguments and isolate issue creation from command I/O."""
    monkeypatch.delenv("TBHBDEV_RUN_LOG", raising=False)
    monkeypatch.delenv("TBHBDEV_RUN_STAMP_DIR", raising=False)
    body = tmp_path / "body.md"
    body.write_text("criteria:\n- Reports reach readers\n", encoding="utf-8")
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.delenv("TBHBDEV_ISSUE_WRITER", raising=False)
    mocker.patch("tbhbdev.content.issues._scan", autospec=True, return_value=None)
    mocker.patch.object(issue_creation.close, "trailer", autospec=True)
    mocker.patch.object(
        issue_creation.close.vet,
        "lint",
        autospec=True,
        return_value=issue_creation.close.vet.CheckResult(),
    )
    return [
        f"--repo={REPO}",
        "--type=Chore",
        "--title=Send reports to readers",
        "--body-file",
        str(body),
        "--label=reports",
        "--label=delivery",
        "--request-id",
        REQUEST,
        "--json",
    ]


def prepare_plan(
    args: list[str], monkeypatch: pytest.MonkeyPatch, repo: str
) -> tuple[list[str], IssueSnapshotStore]:
    """Write a Plan draft and bootstrap an empty snapshot for the repository."""
    draft = Path(args[args.index("--body-file") + 1])
    monkeypatch.delenv("TBHBDEV_PLAN_SNAPSHOT_EVENTS", raising=False)
    monkeypatch.setenv(
        "TBHBDEV_ISSUE_SNAPSHOT", str(draft.with_name("snapshot.sqlite3"))
    )
    monkeypatch.setenv("TBHBDEV_EVENT_GATEWAY", "https://events.example")
    monkeypatch.setenv("TBHBDEV_SNAPSHOT_CREDENTIAL", "default")
    store = read_snapshot.snapshot_store([repo])
    store.bootstrap(
        snapshot_graphql.SnapClient(lambda _q, _v: snapshot_graphql.snap_repo([]))
    )
    draft.write_text(
        "## Outcome\n\nReaders receive reports on time.\n\n"
        "## Verification\n\n- Check the delivery timestamp.\n",
        encoding="utf-8",
    )
    plan_args = [arg.replace("--type=Chore", "--type=Plan") for arg in args]
    return plan_args, store


def stub_issue_reads(mocker: MockerFixture, created: Json, request_id: str) -> None:
    """Serve the created issue on the GraphQL list and view paths."""
    page = {"totalCount": 0, "nodes": [], "pageInfo": {"hasNextPage": False}}
    node = {
        "id": created["node_id"],
        "number": 7,
        "title": created["title"],
        "body": created["body"],
        "state": "OPEN",
        "issueType": created["type"],
        "updatedAt": "2026-12-06T12:00:00Z",
        "issueFieldValues": page
        | {
            "totalCount": 1,
            "nodes": [{"field": {"name": "ID"}, "text": request_id}],
        },
        "labels": page,
    }
    reader = mocker.patch.object(read, "GitHubClient", autospec=True).return_value
    reader.graphql.side_effect = [
        {"data": {"repository": {"page": page | {"totalCount": 1, "nodes": [node]}}}},
        {"data": {"repository": {"issue": node}}},
        {"data": {"node": {"page": node["issueFieldValues"]}}},
        {"data": {"node": {"page": page}}},
    ]


def replay_plan_deliveries(mocker: MockerFixture, created: Json, repo: str) -> MockType:
    """Serve the Plan deliveries twice and return the mock for snapshot fetches."""
    deliveries: list[Json] = [
        {
            "delivery_id": str(seq),
            "payload": {
                "action": action,
                "issue": created,
                "repository": {"full_name": repo},
            },
        }
        for seq, action in enumerate(("opened", "edited", "closed"), 1)
    ]
    gateway = mocker.patch.object(read_snapshot, "read_gateway_page", autospec=True)
    pages: list[tuple[Json, list[Json], int]] = [
        ({}, deliveries, 3),
        ({}, [], 3),
        ({}, deliveries, 3),
    ]
    gateway.side_effect = pages
    return mocker.patch.object(read_snapshot, "fetch_issue", autospec=True)
