# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Tests for tbhbdev.pull_request.issue_creation."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, cast
from uuid import UUID

import pytest
from unit.pull_request.pr_test_support import make_issue_create_graphql

from tbhbdev.pull_request import issue_creation

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

_REPO = "tbhb-dev/tbhbdev"


class _FakeClient:
    def __init__(self, *, id_bad: bool = False, status_bad: bool = False) -> None:
        self.calls: list[tuple[str, str]] = []
        self.body = ""
        self.org: dict[str, str] = {}
        self.work: dict[str, str] = {}
        self._gql = cast(
            "Callable[[str, dict[str, object]], dict[str, object]]",
            make_issue_create_graphql(
                mismatches={"id": id_bad, "status": status_bad},
                state=(self.org, self.work),
            ),
        )

    def rest(
        self, method: str, path: str, payload: dict[str, object] | None = None
    ) -> dict[str, object]:
        self.calls.append(("REST", f"{method} {path}"))
        if method == "GET" and path == f"/repos/{_REPO}":
            return {"full_name": _REPO, "visibility": "public"}
        if method == "POST":
            self.body = str(cast("dict[str, object]", payload)["body"])
            return {"number": 7, "node_id": "I_7"}
        return {
            "number": 7,
            "node_id": "I_7",
            "title": "Send reports",
            "type": {"name": "Chore"},
            "labels": [],
            "body": self.body,
        }

    def graphql(self, query: str, variables: dict[str, object]) -> dict[str, object]:
        self.calls.append(("GQL", query.split("{", 1)[0].strip()))
        return self._gql(query, variables)


def _argv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    body = tmp_path / "body.md"
    body.write_text("criteria:\n- Reports reach readers\n", encoding="utf-8")
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("TBHBDEV_ISSUE_WRITER", "github")
    monkeypatch.setattr("tbhbdev.content.issues._scan", lambda *_a, **_k: None)
    return [
        f"--repo={_REPO}",
        "--type=Chore",
        "--title=Send reports",
        "--body-file",
        str(body),
    ]


def test_full_create_and_dry_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    client = _FakeClient()
    monkeypatch.setattr(issue_creation, "GitHubClient", lambda: client)
    base = _argv(tmp_path, monkeypatch)

    assert issue_creation.main([*base, "--dry-run", "--json"], "tbhbdev issue") == 0
    out = json.loads(capsys.readouterr().out)
    assert UUID(out["request_id"]).version == 7
    assert out["preview"]["org_fields"] == {"ID": out["request_id"]}
    assert out["preview"]["work"]["add_item"]["variables"]["project"] == "PVT_work"
    assert not (tmp_path / "journal").exists()

    assert (
        issue_creation.main([*base, "--status=Ready", "--json"], "tbhbdev issue") == 0
    )
    rec = json.loads(capsys.readouterr().out)
    assert UUID(rec["request_id"]).version == 7
    assert rec["address"] == f"{_REPO}#7"
    assert rec["status"] == "completed"
    assert rec["completed_steps"] == [
        "create_issue",
        "add_to_work",
        "set_org_fields",
        "verify_issue",
    ]
    assert client.org == {"ID": rec["request_id"]}
    assert client.work == {"Status": "Ready"}


@pytest.mark.parametrize("case", [(True, False, "ID"), (False, True, "Status")])
def test_mismatched_readback_and_resume(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    case: tuple[bool, bool, str],
) -> None:
    client = _FakeClient(id_bad=case[0], status_bad=case[1])
    monkeypatch.setattr(issue_creation, "GitHubClient", lambda: client)
    base = _argv(tmp_path, monkeypatch)

    assert issue_creation.main([*base, "--json"], "tbhbdev issue") == 1
    first = capsys.readouterr()
    assert case[2] in first.err
    rec1 = json.loads(first.out)
    assert (rec1["status"], rec1["pending_steps"]) == ("pending", ["verify_issue"])

    client.calls.clear()
    assert (
        issue_creation.main(
            [*base, "--request-id", rec1["request_id"], "--json"], "tbhbdev issue"
        )
        == 0
    )
    rec2 = json.loads(capsys.readouterr().out)
    assert (rec2["status"], rec2["pending_steps"]) == ("completed", [])
    assert not any(k == "REST" and t.startswith("POST ") for k, t in client.calls)
    assert not any("addProjectV2ItemById" in t for _, t in client.calls)
