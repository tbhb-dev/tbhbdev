# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import json
import subprocess  # nosec B404
from typing import TYPE_CHECKING

import pytest

from tbhbdev import issue_check
from tbhbdev.content import vet
from tbhbdev.content.issue.journal import IssueJournal
from tbhbdev.issue import command as issue
from tbhbdev.support.gh_command import GHCommandError

if TYPE_CHECKING:
    from pytest_mock import MockerFixture


SKIP_WRITES = ["check", "o/r#1", "--skip-other-types", "--set-readiness", "--comment"]


@pytest.mark.parametrize("plan_events", [False, True], ids=["idle", "enabled"])
def test_automated_plan_check(
    plan_events: bool,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mocker: MockerFixture,
) -> None:
    if plan_events:
        monkeypatch.setenv("TBHBDEV_PLAN_ISSUE_CHECK_EVENTS", "1")
    else:
        monkeypatch.delenv("TBHBDEV_PLAN_ISSUE_CHECK_EVENTS", raising=False)
    payload = {
        "title": "Send reports to readers",
        "type": {"name": "Plan"},
        "labels": [{"name": "area:factory"}],
    }
    client = mocker.patch.object(
        issue_check, "GitHubClient", autospec=True
    ).return_value
    client.rest.return_value = payload
    lint = mocker.patch.object(
        issue_check, "lint_draft", autospec=True, return_value=vet.CheckResult()
    )
    readiness = mocker.patch.object(
        issue_check, "_plan_readiness", autospec=True, return_value=([], None)
    )
    comment = mocker.patch.object(
        issue_check, "_prepare_comment", autospec=True, return_value=None
    )

    argv = ["check", "o/r#1", "--skip-other-types", "--set-readiness", "--comment"]
    assert issue.main(argv, "tbhbdev") == 0
    expected_calls = int(plan_events)
    assert client.rest.call_count == 1 + expected_calls
    assert lint.call_count == expected_calls
    assert readiness.call_count == expected_calls
    assert comment.call_count == expected_calls
    assert ("outcome: pass" if plan_events else "skipped") in capsys.readouterr().out


@pytest.mark.parametrize(
    "kind", ["Incident", "Problem", "Request", "Decision", "Change", None]
)
def test_skip_other_types_leaves_other_issue_types_alone(
    kind: str | None,
    capsys: pytest.CaptureFixture[str],
    mocker: MockerFixture,
) -> None:
    client = mocker.patch.object(
        issue_check, "GitHubClient", autospec=True
    ).return_value
    client.rest.return_value = {"type": {"name": kind} if kind else None}
    check = mocker.patch.object(issue_check, "run", autospec=True)

    assert issue.main(SKIP_WRITES, "tbhbdev") == 0
    client.rest.assert_called_once_with("GET", "/repos/o/r/issues/1")
    check.assert_not_called()
    assert "skipped" in capsys.readouterr().out


def test_skip_other_types_checks_the_issues_app_types(mocker: MockerFixture) -> None:
    client = mocker.patch.object(
        issue_check, "GitHubClient", autospec=True
    ).return_value
    client.rest.return_value = {"type": {"name": "Feature"}}
    check = mocker.patch.object(issue_check, "run", autospec=True, return_value=0)

    assert issue.main(SKIP_WRITES, "tbhbdev") == 0
    check.assert_called_once_with(
        "o/r#1",
        json_output=False,
        schemas=vet.SCHEMAS,
        set_readiness=True,
        comment=True,
    )


@pytest.mark.parametrize(
    "failure",
    [
        subprocess.CalledProcessError(1, "read issue"),
        OSError("no gh"),
        ValueError("bad json"),
    ],
)
def test_skip_other_types_fails_when_the_type_read_fails(
    failure: Exception,
    capsys: pytest.CaptureFixture[str],
    mocker: MockerFixture,
) -> None:
    client = mocker.patch.object(
        issue_check, "GitHubClient", autospec=True
    ).return_value
    client.rest.side_effect = failure
    check = mocker.patch.object(issue_check, "run", autospec=True)

    assert issue.main(["check", "o/r#1", "--skip-other-types"], "tbhbdev") == 2
    check.assert_not_called()
    assert "cannot read the issue type" in capsys.readouterr().err


def test_skip_other_types_needs_a_reference(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert issue.main(["check", "nope", "--skip-other-types"], "tbhbdev") == 2
    assert "owner/repo#N" in capsys.readouterr().err


def test_lint_draft_strips_trailing_receipt_markers_for_change(
    mocker: MockerFixture,
) -> None:
    spy = mocker.patch.object(
        vet, "lint", autospec=True, return_value=vet.CheckResult()
    )
    body = (
        "# Rotate edge certificate on proxy\n\n"
        "## Change\n\nInstall the new certificate and reload the proxy.\n\n"
        "## Rollback\n\nRestore the previous certificate and reload.\n\n"
        "## Approver\n\nThe operations lead approved this rotation.\n"
    )
    marked = (
        f"{body}\n"
        "<!-- tbhbdev-issue-id:019b1234-5678-7000-8000-000000000001 -->\n\n"
        "<!-- tbhbdev-issue:0123456789abcdef0123456789abcdef -->\n"
    )
    assert issue_check.lint_draft(marked, "change", vet.SCHEMAS).refusals == ()
    assert spy.call_args.args[0] == body.rstrip()

    with_html = f"{body}\n<!-- custom html comment -->\n"
    issue_check.lint_draft(with_html, "change", vet.SCHEMAS)
    assert spy.call_args.args[0] == with_html


_FORBIDDEN = GHCommandError(
    1,
    ["gh", "api"],
    "",
    "gh: Resource not accessible by integration (HTTP 403)\n",
)
_PRIVATE_REPO: dict[str, object] = {
    "full_name": "example/demo",
    "visibility": "private",
}


def _comment(num: int, req: str = "", *extra: str) -> list[str]:
    argv = ["comment", f"example/demo#{num}", "--body", "Read the report."]
    return [*argv, *(["--request-id", req] if req else ()), *extra]


def _comment_api(mocker: MockerFixture, side_effect: object) -> None:
    api = mocker.patch(
        "tbhbdev.content.issues.GitHubClient", autospec=True
    ).return_value
    api.graphql.return_value = {"data": {"viewer": {"login": "build-duty[bot]"}}}
    api.rest.side_effect = side_effect
    mocker.patch(
        "tbhbdev.content.issues.check", autospec=True
    ).return_value.refusals = ()


@pytest.mark.usefixtures("private_issue_scans")
def test_comment_retry_after_failed_write_posts_once(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    posted: list[dict[str, object]] = []
    failed_once = False

    def rest(
        method: str, path: str, payload: dict[str, object] | None = None
    ) -> dict[str, object]:
        nonlocal failed_once
        if method == "GET" and path == "/repos/example/demo":
            return _PRIVATE_REPO
        assert (method, path) == ("POST", "/repos/example/demo/issues/7/comments")
        if not failed_once:
            failed_once = True
            raise _FORBIDDEN
        assert payload is not None
        posted.append(payload)
        return {"id": 101}

    _comment_api(mocker, rest)

    argv = ["comment", "example/demo#7", "--body", "Read the report."]
    assert issue.main([*argv, "--request-id", "c-fail"], "tbhbdev issue") == 2
    err = capsys.readouterr().err
    assert "gh: Resource not accessible by integration (HTTP 403)" in err
    assert "c-fail" in err
    failed = IssueJournal().receipt("c-fail")
    assert failed is not None
    assert (failed.status, failed.failed_steps, failed.pending_steps) == (
        "failed",
        ("add_comment",),
        (),
    )

    assert issue.main(argv, "tbhbdev issue") == 0
    result = json.loads(capsys.readouterr().out)
    assert (result["id"], result["receipt"]["status"]) == (101, "completed")
    assert result["receipt"]["completed_steps"] == ["add_comment"]
    assert result["receipt"]["failed_steps"] == []
    assert result["receipt"]["pending_steps"] == []
    assert len(posted) == 1


@pytest.mark.usefixtures("private_issue_scans")
def test_comment_resume_when_marker_absent_stays_pending(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    posted: list[dict[str, object]] = []
    attempted: list[dict[str, object]] = []

    def rest(
        method: str, path: str, payload: dict[str, object] | None = None
    ) -> list[dict[str, object]] | dict[str, object]:
        if method == "GET" and path == "/repos/example/demo":
            return _PRIVATE_REPO
        prefix = "/repos/example/demo/issues/7/comments"
        if path == f"{prefix}?per_page=100&page=1":
            return posted
        if path == prefix:
            assert method == "POST"
            assert payload is not None
            attempted.append(payload)
            raise GHCommandError(1, ["gh", "api"], "", "gh: HTTP 500\n")
        return pytest.fail(f"unexpected call: {method} {path}")

    _comment_api(mocker, rest)

    argv7 = _comment(7, "c-resume")
    assert issue.main(argv7, "tbhbdev issue") == 2
    assert "gh: HTTP 500" in capsys.readouterr().err
    pending = IssueJournal().receipt("c-resume")
    assert pending is not None
    assert (pending.status, pending.pending_steps, pending.failed_steps) == (
        "pending",
        ("add_comment",),
        (),
    )
    assert issue.main(_comment(7), "tbhbdev issue") == 1
    assert "has pending steps from c-resume" in capsys.readouterr().err

    assert issue.main(argv7, "tbhbdev issue") == 2
    assert (
        "work note outcome is uncertain because its marker was not found"
        in capsys.readouterr().err
    )
    assert posted == []
    still = IssueJournal().receipt("c-resume")
    assert still is not None
    assert still.status == "pending"
    assert (still.pending_steps, still.failed_steps) == (("add_comment",), ())

    assert len(attempted) == 1
    posted.append({"id": 107, **attempted[0]})
    assert issue.main(argv7, "tbhbdev issue") == 0
    done7 = json.loads(capsys.readouterr().out)
    assert (done7["id"], done7["receipt"]["status"]) == (107, "completed")
    assert done7["receipt"]["completed_steps"] == ["add_comment"]
    assert done7["receipt"]["failed_steps"] == []
    assert done7["receipt"]["pending_steps"] == []
    assert done7["receipt"]["revisions"]["current"] == 1
    assert len(posted) == 1

    assert issue.main(argv7, "tbhbdev issue") == 0
    assert json.loads(capsys.readouterr().out)["id"] == 107
    assert len(posted) == 1


@pytest.mark.usefixtures("private_issue_scans")
def test_comment_resume_failed_blocked_by_active_pending(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    _comment_api(mocker, [_PRIVATE_REPO, _FORBIDDEN, _PRIVATE_REPO])

    argv = _comment(9, "c-blocked")
    assert issue.main(argv, "tbhbdev issue") == 2
    capsys.readouterr()
    journal = IssueJournal()
    with journal.request("other"):
        journal.reserve("other-digest", ("update_issue",), "example/demo#9")
    failed = journal.receipt("c-blocked")
    assert failed is not None
    journal.fail(failed, "add_comment", "example/demo#9")
    assert issue.main(argv, "tbhbdev issue") == 1
    assert "has pending steps from other" in capsys.readouterr().err


@pytest.mark.usefixtures("private_issue_scans")
def test_comment_resume_failed_then_uncertain_stays_pending(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    _comment_api(
        mocker,
        [
            _PRIVATE_REPO,
            _FORBIDDEN,
            _PRIVATE_REPO,
            [],
            GHCommandError(1, ["gh", "api"], "", "gh: HTTP 500\n"),
            _PRIVATE_REPO,
        ],
    )

    argv = ["comment", "example/demo#10", "--body", "Read the report."]
    assert issue.main([*argv, "--request-id", "c-reopen"], "tbhbdev issue") == 2
    capsys.readouterr()
    assert issue.main([*argv, "--request-id", "c-reopen"], "tbhbdev issue") == 2
    capsys.readouterr()
    reopened = IssueJournal().receipt("c-reopen")
    assert reopened is not None
    assert (reopened.status, reopened.pending_steps, reopened.failed_steps) == (
        "pending",
        ("add_comment",),
        (),
    )
    assert issue.main(argv, "tbhbdev issue") == 1
    assert "has pending steps from c-reopen" in capsys.readouterr().err


@pytest.mark.usefixtures("private_issue_scans")
def test_comment_resume_failed_rejects_stale_if_version(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    posted: list[dict[str, object]] = []
    failed_once = False

    def rest(
        method: str, path: str, payload: dict[str, object] | None = None
    ) -> list[dict[str, object]] | dict[str, object]:
        nonlocal failed_once
        if method == "GET":
            return _PRIVATE_REPO if path == "/repos/example/demo" else posted
        assert (method, path) == ("POST", "/repos/example/demo/issues/11/comments")
        assert payload is not None
        if not failed_once and "Read the report." in str(payload.get("body", "")):
            failed_once = True
            raise _FORBIDDEN
        posted.append(payload)
        return {"id": 111}

    _comment_api(mocker, rest)

    base = ["comment", "example/demo#11"]
    assert issue.main([*base, "--body", "Initial write."], "tbhbdev issue") == 0
    capsys.readouterr()
    stale_argv = _comment(11, "c-stale", "--if-version", "1")
    assert issue.main(stale_argv, "tbhbdev issue") == 2
    capsys.readouterr()
    assert issue.main([*base, "--body", "Other write."], "tbhbdev issue") == 0
    capsys.readouterr()
    assert issue.main(stale_argv, "tbhbdev issue") == 1
    err = capsys.readouterr().err
    assert "revision conflict for example/demo#11: expected 1, got 2" in err
    assert (
        issue.main(_comment(11, "c-stale", "--if-version", "2"), "tbhbdev issue") == 0
    )
    assert len(posted) == 3


@pytest.mark.usefixtures("private_issue_scans")
def test_comment_resume_failed_lookup_error_stays_failed_and_unlocked(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    posted: list[dict[str, object]] = []
    _comment_api(
        mocker,
        [
            _PRIVATE_REPO,
            _FORBIDDEN,
            _PRIVATE_REPO,
            GHCommandError(1, ["gh", "api"], "", "gh: HTTP 500\n"),
            _PRIVATE_REPO,
            {"id": 111},
            _PRIVATE_REPO,
            posted,
            {"id": 112},
        ],
    )

    argv = _comment(12, "c-lookup")
    assert issue.main(argv, "tbhbdev issue") == 2
    capsys.readouterr()
    assert issue.main(argv, "tbhbdev issue") == 2
    assert "gh: HTTP 500" in capsys.readouterr().err

    still_failed = IssueJournal().receipt("c-lookup")
    assert still_failed is not None
    assert (
        still_failed.status,
        still_failed.failed_steps,
        still_failed.pending_steps,
    ) == ("failed", ("add_comment",), ())

    other = ["comment", "example/demo#12", "--body", "Other write."]
    assert issue.main(other, "tbhbdev issue") == 0
    assert json.loads(capsys.readouterr().out)["id"] == 111

    assert issue.main(argv, "tbhbdev issue") == 0
    done = json.loads(capsys.readouterr().out)
    assert (done["id"], done["receipt"]["status"]) == (112, "completed")
    assert done["receipt"]["failed_steps"] == []


def test_run_accepts_published_titled_change_issue(
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    title = "Rotate edge certificate on proxy"
    prose = (
        f"# {title}\n\n"
        "## Change\n\nInstall the new certificate and reload the proxy.\n\n"
        "## Rollback\n\nRestore the previous certificate and reload.\n\n"
        "## Approver\n\nThe operations lead approved this rotation."
    )
    marker = "<!-- tbhbdev-issue-id:019b1234-5678-7000-8000-000000000001 -->"
    body = f"{prose}\n\n{marker}\n"

    def _rest(_method: str, _path: str) -> dict[str, object]:
        return {
            "title": title,
            "body": body,
            "type": {"name": "Change"},
            "labels": [{"name": "area:factory"}],
        }

    client = mocker.patch.object(
        issue_check, "GitHubClient", autospec=True
    ).return_value
    client.rest.side_effect = _rest
    spy = mocker.patch.object(
        vet, "lint", autospec=True, return_value=vet.CheckResult()
    )
    assert issue_check.run("o/r#1", json_output=True) == 0
    assert '"outcome": "pass"' in capsys.readouterr().out
    assert spy.call_args.args[0] == prose

    body = prose.replace(f"# {title}", "# Different heading")
    assert issue_check.run("o/r#1", json_output=True) == 0
    assert spy.call_args.args[0] == prose


def test_lint_draft_reads_frontmatter_of_a_crlf_issue_body(
    mocker: MockerFixture,
) -> None:
    spy = mocker.patch.object(
        vet, "lint", autospec=True, return_value=vet.CheckResult()
    )
    text = (
        "---\r\ntype: Change\r\nfields: {reversibility: Irreversible}\r\n---\r\n\r\n"
        "# Rotate edge certificate on proxy\r\n\r\n"
        "## Change\r\n\r\nInstall the new certificate.\r\n"
    )
    issue_check.lint_draft(
        text, "change", vet.SCHEMAS, title="Rotate edge certificate on proxy"
    )
    assert spy.call_args.kwargs["metadata"] == {
        "type": "Change",
        "fields": {"reversibility": "Irreversible"},
    }
    assert spy.call_args.args[0].startswith("# Rotate edge certificate on proxy\n")
