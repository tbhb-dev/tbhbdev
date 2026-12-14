# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for the receipts that issue relationship writes return."""

import json
import subprocess
from typing import override

import pytest
import unit.content.test_issues as issue_support
from unit.content.test_issues import RecordingClient
lazy from pytest_mock import MockerFixture

from tbhbdev.content import issues as cw
from tbhbdev.content.issue.journal import IssueJournal
from tbhbdev.pull_request import close
lazy from tbhbdev.support.json import Json

scans = issue_support.scans


@pytest.mark.usefixtures("scans")
def test_issue_relationship_resumes_with_a_durable_receipt(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    class Failing(RecordingClient):
        down: bool = True

        @override
        def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
            if method == "DELETE" and self.down:
                raise subprocess.CalledProcessError(4, "gh", stderr="down\n")
            return super().rest(method, path, payload)

    client = Failing()
    mocker.patch.object(cw, "GitHubClient", autospec=True, return_value=client)
    argv = ["issue", "unlink-sub", "example/demo#7", "example/other#9"]
    argv += ["--request-id", "retry"]
    assert close.main(argv, prog="tbhbdev issue") == 4
    assert capsys.readouterr().err == "down\nrequest ID retry\n"
    pending = IssueJournal().receipt("retry")
    assert pending is not None
    assert pending.completed_steps == ("resolve_endpoint",)
    assert pending.pending_steps == ("unlink_sub_issue",)

    client.down = False
    assert close.main(argv, prog="tbhbdev issue") == 0
    receipt = json.loads(capsys.readouterr().out)["receipt"]
    assert receipt["opaque_marker"] == pending.opaque_marker
    assert (receipt["completed_steps"], receipt["pending_steps"]) == (
        ["resolve_endpoint", "unlink_sub_issue"],
        [],
    )
    writes = len(client.calls)
    assert close.main(argv, prog="tbhbdev issue") == 0
    assert json.loads(capsys.readouterr().out)["receipt"] == receipt
    assert len(client.calls) == writes


@pytest.mark.usefixtures("scans")
def test_duplicate_link_resumes_with_a_durable_receipt(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    client = RecordingClient()
    mocker.patch.object(cw, "GitHubClient", autospec=True, return_value=client)
    argv = ["issue", "link", "example/demo#7", "--duplicate-of", "example/other#9"]
    argv += ["--request-id", "dup"]
    assert close.main(argv, prog="tbhbdev issue") == 0
    receipt = json.loads(capsys.readouterr().out)["receipt"]
    assert receipt["completed_steps"] == ["link_duplicate"]
    writes = len(client.calls)
    assert writes
    assert close.main(argv, prog="tbhbdev issue") == 0
    assert json.loads(capsys.readouterr().out)["receipt"] == receipt
    assert len(client.calls) == writes


@pytest.mark.usefixtures("scans")
def test_multi_blocker_failure_reports_the_batch_request_id(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    class Failing(RecordingClient):
        @override
        def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
            if method == "POST" and path.endswith("/dependencies/blocked_by"):
                raise subprocess.CalledProcessError(4, "gh", stderr="down\n")
            return super().rest(method, path, payload)

    client = Failing()
    mocker.patch.object(cw, "GitHubClient", autospec=True, return_value=client)
    argv = ["issue", "link", "example/demo#7", "--blocked-by", "example/other#9"]
    argv += ["--blocked-by", "example/other#10", "--request-id", "batch"]
    assert close.main(argv, prog="tbhbdev issue") == 4
    assert capsys.readouterr().err.endswith("request ID batch\n")
