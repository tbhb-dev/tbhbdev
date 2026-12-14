# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for the receipts that issue relationship writes return."""

import json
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

DOWN = subprocess.CalledProcessError(4, "gh", stderr="down\n")


@dataclass
class Boundary:
    """A GitHub boundary that answers relationship reads and records writes."""

    failing: dict[str, Exception] = field(default_factory=dict)
    writes: list[tuple[str, str]] = field(default_factory=list)

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        del payload
        if path.startswith("/repos/example/") and path.count("/") == 3:
            return {"visibility": "private", "full_name": path.removeprefix("/repos/")}
        if method != "GET":
            self.writes.append((method, path))
            if method in self.failing:
                raise self.failing[method]
        if path.endswith("per_page=100"):
            return cast("Json", cast("object", []))
        number = int(path.rsplit("/", 1)[-1]) if path[-1].isdigit() else 0
        return {
            "number": number,
            "id": 100 + number,
            "node_id": f"N{number}",
            "url": f"https://api.github.com{path}",
        }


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
    boundary.failing = {"DELETE": DOWN}
    argv = ["issue", "unlink-sub", "example/demo#7", "example/other#9"]
    argv += ["--request-id", "retry"]
    assert run(argv) == 4
    assert capsys.readouterr().err == "down\nrequest ID retry\n"
    pending = IssueJournal().receipt("retry")
    assert pending is not None
    assert pending.completed_steps == ("resolve_endpoint",)
    assert pending.pending_steps == ("unlink_sub_issue",)

    boundary.failing = {}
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


def test_multi_blocker_failure_reports_the_batch_request_id(
    boundary: Boundary, capsys: pytest.CaptureFixture[str]
) -> None:
    boundary.failing = {"POST": DOWN}
    argv = ["issue", "link", "example/demo#7", "--blocked-by", "example/other#9"]
    argv += ["--blocked-by", "example/other#10", "--request-id", "batch"]
    assert run(argv) == 4
    assert capsys.readouterr().err.endswith("request ID batch\n")


def test_rejected_sub_issue_removal_lets_the_operator_correct_the_parent(
    boundary: Boundary, capsys: pytest.CaptureFixture[str]
) -> None:
    boundary.failing = {
        "DELETE": subprocess.CalledProcessError(
            1, "gh", stderr="gh: Not Found (HTTP 404)\n"
        )
    }
    argv = ["issue", "unlink-sub", "example/demo#7", "example/other#9"]
    assert run([*argv, "--request-id", "fix"]) == 1
    capsys.readouterr()
    assert IssueJournal().receipt("fix") is None

    boundary.failing = {}
    assert run([*argv[:3], "example/other#8", "--request-id", "fix"]) == 0


def test_replayed_sub_issue_removal_rejected_with_404_frees_the_parent(
    boundary: Boundary, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["issue", "unlink-sub", "example/demo#7", "example/other#9"]
    argv += ["--request-id", "lost"]
    boundary.failing = {"DELETE": DOWN}
    assert run(argv) == 4
    assert IssueJournal().receipt("lost") is not None

    boundary.failing = {
        "DELETE": subprocess.CalledProcessError(
            1, "gh", stderr="gh: Not Found (HTTP 404)\n"
        )
    }
    assert run(argv) == 1
    capsys.readouterr()
    receipt = IssueJournal().receipt("lost")
    assert receipt is not None
    assert receipt.status == "completed"

    boundary.failing = {}
    assert run([*argv[:3], "example/other#8", "--request-id", "next"]) == 0
    writes = len(boundary.writes)
    assert run(argv) == 0
    assert len(boundary.writes) == writes


def test_replayed_blocker_removal_rejected_with_404_frees_the_issue(
    boundary: Boundary, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["issue", "unblock", "example/demo#7", "--by", "example/other#9"]
    argv += ["--request-id", "lost"]
    boundary.failing = {"DELETE": DOWN}
    assert run(argv) == 4
    assert IssueJournal().receipt("lost") is not None

    boundary.failing = {
        "DELETE": subprocess.CalledProcessError(
            1, "gh", stderr="gh: Not Found (HTTP 404)\n"
        )
    }
    assert run(argv) == 1
    capsys.readouterr()
    receipt = IssueJournal().receipt("lost")
    assert receipt is not None
    assert receipt.status == "completed"

    boundary.failing = {}
    assert run([*argv[:4], "example/other#8", "--request-id", "next"]) == 0
    writes = len(boundary.writes)
    assert run(argv) == 0
    assert len(boundary.writes) == writes


def test_pending_removal_receipt_survives_a_corrected_target_with_its_id(
    boundary: Boundary, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["issue", "unlink-sub", "example/demo#7", "example/other#9"]
    argv += ["--request-id", "pending"]
    boundary.failing = {"DELETE": DOWN}
    assert run(argv) == 4
    pending = IssueJournal().receipt("pending")
    assert pending is not None
    capsys.readouterr()

    assert run([*argv[:3], "example/other#8", "--request-id", "pending"]) == 1
    assert "reused with different input" in capsys.readouterr().err
    assert IssueJournal().receipt("pending") == pending


def test_duplicate_link_refuses_a_request_id(
    boundary: Boundary, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["issue", "link", "example/demo#7", "--duplicate-of", "example/other#9"]
    assert run([*argv, "--request-id", "dup"]) == 1
    assert "--request-id does not apply" in capsys.readouterr().err
    assert boundary.writes == []


def test_multi_blocker_refusal_reports_the_batch_request_id(
    boundary: Boundary, capsys: pytest.CaptureFixture[str]
) -> None:
    boundary.failing = {"POST": cw.Refused("no App token")}
    argv = ["issue", "link", "example/demo#7", "--blocked-by", "example/other#9"]
    argv += ["--blocked-by", "example/other#10", "--request-id", "batch"]
    assert run(argv) == 1
    assert capsys.readouterr().err == "no App token\nrequest ID batch\n"


def test_single_blocker_refusal_frees_the_issue_for_a_corrected_link(
    boundary: Boundary, capsys: pytest.CaptureFixture[str]
) -> None:
    boundary.failing = {"POST": cw.Refused("no App token")}
    argv = ["issue", "link", "example/demo#7", "--blocked-by", "example/other#9"]
    assert run([*argv, "--request-id", "single"]) == 1
    assert capsys.readouterr().err == "no App token\n"
    assert IssueJournal().receipt("single") is None

    boundary.failing = {}
    argv[-1] = "example/other#8"
    assert run(argv) == 0


def test_single_blocker_client_rejection_frees_the_issue_for_a_corrected_link(
    boundary: Boundary, capsys: pytest.CaptureFixture[str]
) -> None:
    boundary.failing = {"POST": RuntimeError("GitHub refused the write")}
    argv = ["issue", "link", "example/demo#7", "--blocked-by", "example/other#9"]
    assert run([*argv, "--request-id", "single"]) == 1
    assert capsys.readouterr().err == "GitHub refused the write\n"
    assert IssueJournal().receipt("single") is None
