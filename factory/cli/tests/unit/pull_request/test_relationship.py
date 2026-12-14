# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for the receipts that issue relationship writes return."""

import json
import re
import subprocess
from dataclasses import dataclass, field
from typing import cast
lazy from pathlib import Path

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev.content import issues as cw
from tbhbdev.content.issue.journal import IssueJournal
from tbhbdev.pull_request import close
lazy from tbhbdev.support.json import Json

LINK = ["issue", "link", "example/demo#7", "--duplicate-of", "example/other#9"]
DOWN = subprocess.CalledProcessError(4, "gh", stderr="down\n")


@dataclass
class Boundary:
    """A GitHub boundary that answers relationship reads and records writes."""

    failing: set[str] = field(default_factory=set)
    rejected: set[str] = field(default_factory=set)
    unmarks: int = 0
    unmark_state: str = "CLOSED"
    writes: list[tuple[str, str]] = field(default_factory=list)

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        del payload
        if path.startswith("/repos/example/") and path.count("/") == 3:
            return {"visibility": "private", "full_name": path.removeprefix("/repos/")}
        if method != "GET":
            self.writes.append((method, path))
            if method in self.failing:
                raise DOWN
        if path.endswith("per_page=100"):
            return cast("Json", cast("object", []))
        number = int(path.rsplit("/", 1)[-1]) if path[-1].isdigit() else 0
        return {
            "number": number,
            "id": 100 + number,
            "node_id": f"N{number}",
            "url": f"https://api.github.com{path}",
        }

    def graphql(self, query: str, variables: Json) -> Json:
        del variables
        name = cast("re.Match[str]", re.search(r"\{\s*(\w+)\(", query))[1]
        self.writes.append(("graphql", name))
        if name in self.rejected:
            message = "GitHub GraphQL write failed"
            raise RuntimeError(message)
        if name in self.failing:
            raise DOWN
        if name == "unmarkIssueAsDuplicate":
            self.unmarks += 1
            return {"data": {name: {"duplicate": {"state": self.unmark_state}}}}
        return {"data": {name: {}}}


@pytest.fixture
def boundary(
    mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Boundary:
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    client = Boundary()
    mocker.patch.object(cw, "GitHubClient", autospec=True, return_value=client)
    mocker.patch.object(cw.secret_scan, "scan", autospec=True)
    return client


def run(argv: list[str]) -> int:
    return close.main(argv, prog="tbhbdev issue")


def test_issue_relationship_resumes_with_a_durable_receipt(
    boundary: Boundary, capsys: pytest.CaptureFixture[str]
) -> None:
    boundary.failing = {"DELETE"}
    argv = ["issue", "unlink-sub", "example/demo#7", "example/other#9"]
    argv += ["--request-id", "retry"]
    assert run(argv) == 4
    assert capsys.readouterr().err == "down\nrequest ID retry\n"
    pending = IssueJournal().receipt("retry")
    assert pending is not None
    assert pending.completed_steps == ("resolve_endpoint",)
    assert pending.pending_steps == ("unlink_sub_issue",)

    boundary.failing = set()
    assert run(argv) == 0
    receipt = json.loads(capsys.readouterr().out)["receipt"]
    assert receipt["opaque_marker"] == pending.opaque_marker
    assert (receipt["completed_steps"], receipt["pending_steps"]) == (
        ["resolve_endpoint", "unlink_sub_issue"],
        [],
    )
    writes = len(boundary.writes)
    assert run(argv) == 0
    assert json.loads(capsys.readouterr().out)["receipt"] == receipt
    assert len(boundary.writes) == writes


def test_duplicate_link_resumes_with_a_durable_receipt(
    boundary: Boundary, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = [*LINK, "--request-id", "dup"]
    assert run(argv) == 0
    receipt = json.loads(capsys.readouterr().out)["receipt"]
    assert receipt["completed_steps"] == ["link_duplicate"]
    writes = len(boundary.writes)
    assert writes
    assert run(argv) == 0
    assert json.loads(capsys.readouterr().out)["receipt"] == receipt
    assert len(boundary.writes) == writes


def test_multi_blocker_failure_reports_the_batch_request_id(
    boundary: Boundary, capsys: pytest.CaptureFixture[str]
) -> None:
    boundary.failing = {"POST"}
    argv = ["issue", "link", "example/demo#7", "--blocked-by", "example/other#9"]
    argv += ["--blocked-by", "example/other#10", "--request-id", "batch"]
    assert run(argv) == 4
    assert capsys.readouterr().err.endswith("request ID batch\n")


def test_duplicate_removal_resumes_at_the_reopen(
    boundary: Boundary, capsys: pytest.CaptureFixture[str]
) -> None:
    boundary.failing = {"reopenIssue"}
    argv = [*LINK, "--remove", "--request-id", "undup"]
    assert run(argv) == 4
    capsys.readouterr()
    pending = IssueJournal().receipt("undup")
    assert pending is not None
    assert pending.pending_steps == ("reopen_duplicate",)

    boundary.failing = set()
    assert run(argv) == 0
    receipt = json.loads(capsys.readouterr().out)["receipt"]
    assert receipt["pending_steps"] == []
    assert boundary.unmarks == 1


def test_rejected_duplicate_removal_lets_the_operator_correct_the_target(
    boundary: Boundary, capsys: pytest.CaptureFixture[str]
) -> None:
    boundary.rejected = {"unmarkIssueAsDuplicate"}
    argv = ["issue", "link", "example/demo#7", "--remove", "--request-id", "undup"]
    assert run([*argv, "--duplicate-of", "example/other#8"]) != 0
    capsys.readouterr()
    assert IssueJournal().receipt("undup") is None

    boundary.rejected = set()
    assert run([*argv, "--duplicate-of", "example/other#9"]) == 0
