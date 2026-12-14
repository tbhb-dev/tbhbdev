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

from tbhbdev.content import issue_client
from tbhbdev.content import issues as cw
from tbhbdev.content.issue import journal as issue_journal
from tbhbdev.content.issue.journal import IssueJournal
from tbhbdev.pull_request import close
from tbhbdev.support import gh_command
lazy from tbhbdev.support.json import Json

LINK = ["issue", "link", "example/demo#7", "--duplicate-of", "example/other#9"]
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

    def graphql(self, query: str, variables: Json) -> Json:
        del variables
        name = cast("re.Match[str]", re.search(r"\{\s*(\w+)\(", query))[1]
        self.writes.append(("graphql", name))
        if name in self.failing:
            raise self.failing[name]
        if name == "unmarkIssueAsDuplicate":
            return {"data": {name: {"duplicate": {"state": "CLOSED"}}}}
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
    boundary.failing = {"POST": DOWN}
    argv = ["issue", "link", "example/demo#7", "--blocked-by", "example/other#9"]
    argv += ["--blocked-by", "example/other#10", "--request-id", "batch"]
    assert run(argv) == 4
    assert capsys.readouterr().err.endswith("request ID batch\n")


def test_duplicate_removal_resumes_at_the_reopen(
    boundary: Boundary, capsys: pytest.CaptureFixture[str]
) -> None:
    boundary.failing = {"reopenIssue": DOWN}
    argv = [*LINK, "--remove", "--request-id", "undup"]
    assert run(argv) == 4
    capsys.readouterr()
    pending = IssueJournal().receipt("undup")
    assert pending is not None
    assert pending.pending_steps == ("reopen_duplicate",)

    boundary.failing = {}
    assert run(argv) == 0
    receipt = json.loads(capsys.readouterr().out)["receipt"]
    assert receipt["pending_steps"] == []
    assert boundary.writes.count(("graphql", "unmarkIssueAsDuplicate")) == 1


def test_rejected_duplicate_removal_lets_the_operator_correct_the_target(
    boundary: Boundary, capsys: pytest.CaptureFixture[str]
) -> None:
    boundary.failing = {
        "unmarkIssueAsDuplicate": subprocess.CalledProcessError(
            1, "gh", stderr="gh: Not Found (HTTP 404)\n"
        )
    }
    argv = ["issue", "link", "example/demo#7", "--remove", "--request-id", "undup"]
    assert run([*argv, "--duplicate-of", "example/other#8"]) != 0
    capsys.readouterr()
    assert IssueJournal().receipt("undup") is None

    boundary.failing = {}
    assert run([*argv, "--duplicate-of", "example/other#9"]) == 0


def test_lost_duplicate_removal_reply_keeps_the_pending_reopen(
    boundary: Boundary, capsys: pytest.CaptureFixture[str]
) -> None:
    boundary.failing = {"unmarkIssueAsDuplicate": DOWN}
    argv = [*LINK, "--remove", "--request-id", "undup"]
    assert run(argv) == 4
    capsys.readouterr()
    pending = IssueJournal().receipt("undup")
    assert pending is not None
    assert pending.pending_steps == ("unlink_duplicate", "reopen_duplicate")

    boundary.failing = {
        "unmarkIssueAsDuplicate": subprocess.CalledProcessError(
            1, "gh", stderr="gh: Not Found (HTTP 404)\n"
        )
    }
    assert run(argv) != 0
    capsys.readouterr()
    retained = IssueJournal().receipt("undup")
    assert retained is not None
    assert retained.pending_steps == ("unlink_duplicate", "reopen_duplicate")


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


def test_multi_blocker_refusal_reports_the_batch_request_id(
    boundary: Boundary, capsys: pytest.CaptureFixture[str]
) -> None:
    boundary.failing = {"POST": cw.Refused("no App token")}
    argv = ["issue", "link", "example/demo#7", "--blocked-by", "example/other#9"]
    argv += ["--blocked-by", "example/other#10", "--request-id", "batch"]
    assert run(argv) == 1
    assert capsys.readouterr().err == "no App token\nrequest ID batch\n"


def test_rate_limited_reopen_keeps_the_completed_unmark(
    boundary: Boundary, capsys: pytest.CaptureFixture[str]
) -> None:
    boundary.failing = {
        "reopenIssue": subprocess.CalledProcessError(
            1, "gh", stderr="gh: API rate limit exceeded (HTTP 429)\n"
        )
    }
    argv = [*LINK, "--remove", "--request-id", "undup"]
    assert run(argv) == 1
    capsys.readouterr()
    pending = IssueJournal().receipt("undup")
    assert pending is not None
    assert pending.completed_steps == ("unlink_duplicate",)
    assert pending.pending_steps == ("reopen_duplicate",)

    boundary.failing = {}
    assert run(argv) == 0
    assert boundary.writes.count(("graphql", "unmarkIssueAsDuplicate")) == 1


def test_graphql_errors_sent_with_http_200_are_a_rejection(
    mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GH_TOKEN", "job-token")
    body = json.dumps({"errors": [{"message": "Could not resolve to an Issue"}]})
    mocker.patch.object(
        issue_client.gh_command,
        "run",
        autospec=True,
        side_effect=gh_command.GHCommandError(1, ["gh"], body, "gh: Could not resolve"),
    )
    client = issue_client.GitHubClient()
    client.configure("example/demo")
    with pytest.raises(RuntimeError, match="GraphQL write failed") as caught:
        client.graphql("mutation { closeIssue(input: {}) { clientMutationId } }", {})
    assert issue_client.rejected(caught.value)


def test_single_blocker_refusal_reports_the_generated_request_id(
    boundary: Boundary, capsys: pytest.CaptureFixture[str]
) -> None:
    boundary.failing = {"POST": cw.Refused("no App token")}
    argv = ["issue", "link", "example/demo#7", "--blocked-by", "example/other#9"]
    assert run([*argv, "--request-id", "single"]) == 1
    assert capsys.readouterr().err == "no App token\nrequest ID single\n"


def test_wrapped_graphql_rejection_adopts_the_existing_project_item(
    mocker: MockerFixture,
) -> None:
    wrapped = RuntimeError("GitHub GraphQL write failed")
    wrapped.__cause__ = subprocess.CalledProcessError(
        1, "gh", output='{"errors":[{"type":"UNPROCESSABLE"}]}'
    )
    page: Json = {"nodes": [{"id": "ITEM", "project": {"id": "P"}}], "pageInfo": {}}
    client = mocker.create_autospec(issue_client.Client, instance=True)
    client.rest.return_value = {"node_id": "ISSUE"}
    client.graphql.side_effect = [wrapped, {"data": {"node": {"projectItems": page}}}]
    audit = mocker.create_autospec(issue_client.audit)
    ref = issue_client.IssueRef("example", "demo", 7)

    issue_journal.write_project(ref, "P", None, (client, "tbhbdev", audit))

    assert client.graphql.call_count == 2
    audit.assert_called_once_with(ref, "add_to_project", caller="tbhbdev")
