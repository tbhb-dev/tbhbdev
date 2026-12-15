# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Relationship retries through gh and a durable issue journal."""

import argparse
import json
import subprocess
from typing import TYPE_CHECKING

import pytest

from tbhbdev import issue_link
from tbhbdev.content.issue.journal import IssueJournal
from tbhbdev.pull_request import relationship

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from pytest_mock import MockerFixture

ISSUE = "/repos/example/demo/issues/7"
TARGET = "/repos/example/demo/issues/9"
BLOCKERS = f"{ISSUE}/dependencies/blocked_by"
CHILDREN = f"{ISSUE}/sub_issues"
DOWN = (4, "unexpected response", "lost reply")
MISSING = (1, None, "gh: Not Found (HTTP 404)")
UNBLOCK = ["unblock", "example/demo#7", "--by", "example/demo#9"]
UNLINK = ["unlink-sub", "example/demo#7", "example/demo#9"]
type Reply = tuple[str, object]


@pytest.fixture
def github(
    mocker: MockerFixture,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Iterator[Callable[..., None]]:
    replies: list[Reply] = []

    def gh(argv: list[str], **_kwargs: str) -> subprocess.CompletedProcess[str]:
        route, answer = replies.pop(0)
        assert route == " ".join(argv[3:5])
        status, body, error = answer if isinstance(answer, tuple) else (0, answer, "")
        return subprocess.CompletedProcess(
            argv,
            status,
            "" if body is None else json.dumps(body),
            f"{error}\n" if error else "",
        )

    mocker.patch.object(subprocess, "run", autospec=True, side_effect=gh)
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GH_TOKEN", "test-token")

    def queue(*answers: Reply) -> None:
        replies.extend(answers)

    yield queue
    assert replies == []


def run(argv: list[str], request_id: str = "retry") -> int:
    parser = argparse.ArgumentParser()
    verbs = parser.add_subparsers(dest="verb", required=True)
    issue_link.add_arguments(verbs.add_parser, str)
    return relationship.write_relationship(
        parser.parse_args([*argv, "--request-id", request_id])
    )


@pytest.mark.parametrize(
    ("argv", "delete", "listing"),
    [(UNBLOCK, f"{BLOCKERS}/109", BLOCKERS), (UNLINK, f"{ISSUE}/sub_issue", CHILDREN)],
)
def test_removal_retry_checks_github_and_keeps_the_receipt(
    argv: list[str],
    delete: str,
    listing: str,
    github: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = (f"GET {TARGET}", {"id": 109})
    delete = f"DELETE {delete}"
    listing = f"GET {listing}?per_page=100"
    first_page = f"{listing}&page=1"
    github(target, (delete, DOWN))
    assert run(argv) == 4
    assert capsys.readouterr().err.endswith("request ID retry\n")
    pending = IssueJournal().receipt("retry")
    assert pending is not None

    assert run([*argv[:-1], "example/demo#8"]) == 1
    assert IssueJournal().receipt("retry") == pending
    wrong_id = (f"GET {TARGET}", {"id": 110})
    invalid = (first_page, False)
    present = (first_page, [{"id": 109}])
    for reads in [(wrong_id,), (target, invalid), (target, present)]:
        github((delete, MISSING), *reads)
        assert run(argv) == 1
        assert capsys.readouterr().err.endswith("request ID retry\n")
        assert IssueJournal().receipt("retry") == pending

    full_page = [{"id": number} for number in range(100)]
    last_page: Reply = (f"{listing}&page=2", [])
    github((delete, MISSING), target, (first_page, full_page), last_page)
    assert run(argv) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["receipt"]["opaque_marker"] == pending.opaque_marker
    assert result["receipt"]["status"] == "completed"
    assert run(argv) == 0
    assert json.loads(capsys.readouterr().out) == result

    github(target, (delete, None))
    assert run(argv, "later") == 0


@pytest.mark.parametrize("app_refusal", [False, True])
def test_rejected_removal_releases_the_issue(
    app_refusal: bool,
    github: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = (f"GET {TARGET}", {"id": 109})
    if app_refusal:
        monkeypatch.setenv("GITHUB_ACTIONS", "false")
        github(target)
    else:
        github(target, (f"DELETE {ISSUE}/sub_issue", MISSING))
    assert run(UNLINK) == 1
    err = capsys.readouterr().err
    assert ("config cannot" if app_refusal else "HTTP 404") in err
    assert err.endswith("request ID retry\n")
    assert IssueJournal().receipt("retry") is None

    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    github(
        ("GET /repos/example/demo/issues/8", {"id": 108}),
        (f"DELETE {ISSUE}/sub_issue", None),
    )
    assert run([*UNLINK[:-1], "example/demo#8"], "corrected") == 0


def test_multi_blocker_failure_reports_the_batch_request_id(
    github: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    github((f"GET {TARGET}", {"id": 109}), (f"DELETE {BLOCKERS}/109", DOWN))
    argv = ["link", "example/demo#7", "--remove", "--blocked-by", "example/demo#9"]
    assert run([*argv, "--blocked-by", "example/demo#10"], "batch") == 4
    assert capsys.readouterr().err.endswith("request ID batch\n")


@pytest.mark.parametrize("flags", [[], ["--remove"]])
def test_duplicate_relationship_reports_request_id_on_failure(
    flags: list[str],
    github: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    github((f"GET {ISSUE}", DOWN))
    assert (
        run(["link", "example/demo#7", "--duplicate-of", "example/demo#9", *flags]) == 1
    )
    assert capsys.readouterr().err.endswith("request ID retry\n")
