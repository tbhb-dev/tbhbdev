# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for the receipts that issue relationship writes return."""

import argparse
import json
import subprocess
from dataclasses import dataclass, field
from typing import cast
lazy from pathlib import Path

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev import issue_link
from tbhbdev.content import issues as cw
from tbhbdev.content.issue.journal import IssueJournal
from tbhbdev.pull_request import relationship
lazy from tbhbdev.support.json import Json

DOWN = subprocess.CalledProcessError(4, "gh", stderr="down\n")
MISSING = subprocess.CalledProcessError(1, "gh", stderr="gh: Not Found (HTTP 404)\n")
UNLINK = ["unlink-sub", "example/demo#7", "example/other#9"]


@dataclass
class Boundary:
    """A GitHub boundary that answers relationship reads and records writes."""

    failing: dict[str, Exception] = field(default_factory=dict)
    writes: list[tuple[str, str]] = field(default_factory=list)
    lose_unlink_reply: bool = False
    child_linked: bool = True

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        del payload
        if path.startswith("/repos/example/") and path.count("/") == 3:
            return {"visibility": "private", "full_name": path.removeprefix("/repos/")}
        if method != "GET":
            self.writes.append((method, path))
        if method == "DELETE" and self.lose_unlink_reply:
            if not self.child_linked:
                raise MISSING
            self.child_linked = False
            raise DOWN
        if method in self.failing:
            raise self.failing[method]
        if path.endswith("per_page=100"):
            return cast("Json", cast("object", []))
        number = int(path.rsplit("/", 1)[-1]) if path[-1].isdigit() else 0
        return {
            "number": number,
            "id": 100 + number,
            "url": f"https://api.github.com{path}",
        }


@pytest.fixture
def boundary(
    mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Boundary:
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    client = Boundary()
    mocker.patch.object(cw, "GitHubClient", autospec=True, return_value=client)
    return client


def run(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    issue_link.add_arguments(parser.add_subparsers(dest="verb").add_parser, str)
    return relationship.write_relationship(parser.parse_args(argv))


def test_issue_relationship_resumes_with_a_durable_receipt(
    boundary: Boundary, capsys: pytest.CaptureFixture[str]
) -> None:
    boundary.failing = {"DELETE": DOWN}
    argv = ["unblock", "example/demo#7", "--by=example/other#9", "--request-id=retry"]
    assert run(argv) == 4
    assert capsys.readouterr().err == "down\nrequest ID retry\n"
    pending = IssueJournal().receipt("retry")
    assert pending is not None
    assert pending.completed_steps == ("resolve_endpoint",)
    assert pending.pending_steps == ("unlink_dependency",)

    boundary.failing = {}
    assert run(argv) == 0
    receipt = json.loads(capsys.readouterr().out)["receipt"]
    assert receipt["opaque_marker"] == pending.opaque_marker
    assert (receipt["completed_steps"], receipt["pending_steps"]) == (
        ["resolve_endpoint", "unlink_dependency"],
        [],
    )
    writes = len(boundary.writes)
    assert run(argv) == 0
    assert json.loads(capsys.readouterr().out)["receipt"] == receipt
    assert len(boundary.writes) == writes


def test_rejected_sub_issue_removal_releases_the_parent(boundary: Boundary) -> None:
    boundary.failing = {"DELETE": MISSING}
    with pytest.raises(subprocess.CalledProcessError):
        cw.unlink_sub_issue(
            cw.IssueRef("example", "demo", 7), cw.IssueRef("example", "other", 9)
        )

    assert run([*UNLINK, "--request-id", "fix"]) == 1
    assert IssueJournal().receipt("fix") is None

    boundary.failing = {}
    assert run([*UNLINK[:2], "example/other#8", "--request-id", "fix"]) == 0


def test_applied_unlink_releases_the_parent_after_losing_the_reply(
    boundary: Boundary,
) -> None:
    boundary.lose_unlink_reply = True
    request = [*UNLINK, "--request-id", "lost"]
    assert run(request) == 4
    assert not boundary.child_linked
    assert IssueJournal().receipt("lost") is None
    assert run(request) == 1
    assert IssueJournal().receipt("lost") is None
    boundary.lose_unlink_reply = False
    assert run([*UNLINK[:2], "example/other#8", "--request-id", "next"]) == 0


def test_duplicate_link_refuses_a_request_id(
    boundary: Boundary, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["link", "example/demo#7", "--duplicate-of", "example/other#9"]
    assert run([*argv, "--request-id", "duplicate"]) == 1
    error = capsys.readouterr().err
    assert "--request-id" in error
    assert "slice 3b of tbhb-dev/tbhbdev#3154" in error
    assert not boundary.writes


@pytest.mark.parametrize(
    ("error", "extra", "expected"),
    [
        (DOWN, ["--blocked-by=example/other#10"], (4, "down")),
        (
            cw.Refused("no App token"),
            ["--blocked-by=example/other#10"],
            (1, "no App token"),
        ),
        (cw.Refused("no App token"), [], (1, "no App token")),
    ],
)
def test_blocker_failure_reports_the_request_id(
    boundary: Boundary,
    capsys: pytest.CaptureFixture[str],
    error: Exception,
    extra: list[str],
    expected: tuple[int, str],
) -> None:
    boundary.failing = {"POST": error}
    argv = ["link", "example/demo#7", "--blocked-by=example/other#9"]
    status, message = expected
    assert run([*argv, *extra, "--request-id", "blockers"]) == status
    assert capsys.readouterr().err == f"{message}\nrequest ID blockers\n"
