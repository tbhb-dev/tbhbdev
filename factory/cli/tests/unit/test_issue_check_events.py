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


@pytest.mark.usefixtures("private_issue_scans")
def test_comment_retry_after_failed_write_posts_once(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    posted: list[dict[str, object]] = []
    api = mocker.patch(
        "tbhbdev.content.issues.GitHubClient", autospec=True
    ).return_value
    api.graphql.return_value = {"data": {"viewer": {"login": "build-duty[bot]"}}}

    def rest(
        method: str, path: str, payload: dict[str, object] | None = None
    ) -> dict[str, object]:
        if method == "GET" and path == "/repos/example/demo":
            return {"full_name": "example/demo", "visibility": "private"}
        assert (method, path) == ("POST", "/repos/example/demo/issues/7/comments")
        if not posted and len(api.rest.call_args_list) == 2:
            raise GHCommandError(
                1,
                ["gh", "api"],
                "",
                "gh: Resource not accessible by integration (HTTP 403)\n",
            )
        assert payload is not None
        posted.append(payload)
        return {"id": 101}

    api.rest.side_effect = rest
    check = mocker.patch("tbhbdev.content.issues.check", autospec=True)
    check.return_value.refusals = ()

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
def test_comment_resume_when_marker_absent_posts_once(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    posted: dict[int, list[dict[str, object]]] = {7: [], 8: []}
    should_fail = True
    api = mocker.patch(
        "tbhbdev.content.issues.GitHubClient", autospec=True
    ).return_value
    api.graphql.return_value = {"data": {"viewer": {"login": "build-duty[bot]"}}}

    def rest(
        method: str, path: str, payload: dict[str, object] | None = None
    ) -> list[dict[str, object]] | dict[str, object]:
        if method == "GET" and path == "/repos/example/demo":
            return {"full_name": "example/demo", "visibility": "private"}
        for issue_num in (7, 8):
            prefix = f"/repos/example/demo/issues/{issue_num}/comments"
            if path == f"{prefix}?per_page=100&page=1":
                return posted[issue_num]
            if path == prefix:
                assert method == "POST"
                if should_fail:
                    raise GHCommandError(1, ["gh", "api"], "", "gh: HTTP 500\n")
                assert payload is not None
                comment = {"id": 100 + issue_num, **payload}
                posted[issue_num].append(comment)
                return comment
        return pytest.fail(f"unexpected call: {method} {path}")

    api.rest.side_effect = rest
    check = mocker.patch("tbhbdev.content.issues.check", autospec=True)
    check.return_value.refusals = ()

    argv7 = [
        "comment",
        "example/demo#7",
        "--body",
        "Read the report.",
        "--request-id",
        "c-resume",
    ]
    assert issue.main(argv7, "tbhbdev issue") == 2
    assert "gh: HTTP 500" in capsys.readouterr().err
    pending = IssueJournal().receipt("c-resume")
    assert pending is not None
    assert (pending.status, pending.pending_steps, pending.failed_steps) == (
        "pending",
        ("add_comment",),
        (),
    )
    assert (
        issue.main(
            ["comment", "example/demo#7", "--body", "Read the report."], "tbhbdev issue"
        )
        == 1
    )
    assert "has pending steps from c-resume" in capsys.readouterr().err

    should_fail = False
    assert issue.main(argv7, "tbhbdev issue") == 0
    done7 = json.loads(capsys.readouterr().out)
    assert (done7["id"], done7["receipt"]["status"]) == (107, "completed")
    assert done7["receipt"]["completed_steps"] == ["add_comment"]
    assert done7["receipt"]["failed_steps"] == []
    assert done7["receipt"]["pending_steps"] == []
    assert done7["receipt"]["revisions"]["current"] == 1
    assert len(posted[7]) == 1

    assert issue.main(argv7, "tbhbdev issue") == 0
    assert json.loads(capsys.readouterr().out)["id"] == 107
    assert len(posted[7]) == 1


@pytest.mark.usefixtures("private_issue_scans")
def test_comment_resume_failed_blocked_by_active_pending(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    api = mocker.patch(
        "tbhbdev.content.issues.GitHubClient", autospec=True
    ).return_value
    api.graphql.return_value = {"data": {"viewer": {"login": "build-duty[bot]"}}}
    api.rest.side_effect = [
        {"full_name": "example/demo", "visibility": "private"},
        GHCommandError(
            1,
            ["gh", "api"],
            "",
            "gh: Resource not accessible by integration (HTTP 403)\n",
        ),
        {"full_name": "example/demo", "visibility": "private"},
    ]
    check = mocker.patch("tbhbdev.content.issues.check", autospec=True)
    check.return_value.refusals = ()

    argv = [
        "comment",
        "example/demo#9",
        "--body",
        "Read the report.",
        "--request-id",
        "c-blocked",
    ]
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
    api = mocker.patch(
        "tbhbdev.content.issues.GitHubClient", autospec=True
    ).return_value
    api.graphql.return_value = {"data": {"viewer": {"login": "build-duty[bot]"}}}
    responses: list[object] = [
        {"full_name": "example/demo", "visibility": "private"},
        GHCommandError(
            1,
            ["gh", "api"],
            "",
            "gh: Resource not accessible by integration (HTTP 403)\n",
        ),
        {"full_name": "example/demo", "visibility": "private"},
        [],
        GHCommandError(1, ["gh", "api"], "", "gh: HTTP 500\n"),
        {"full_name": "example/demo", "visibility": "private"},
    ]
    api.rest.side_effect = responses
    check = mocker.patch("tbhbdev.content.issues.check", autospec=True)
    check.return_value.refusals = ()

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
    api = mocker.patch(
        "tbhbdev.content.issues.GitHubClient", autospec=True
    ).return_value
    api.graphql.return_value = {"data": {"viewer": {"login": "build-duty[bot]"}}}

    def rest(
        method: str, path: str, payload: dict[str, object] | None = None
    ) -> dict[str, object]:
        if method == "GET" and path == "/repos/example/demo":
            return {"full_name": "example/demo", "visibility": "private"}
        assert (method, path) == ("POST", "/repos/example/demo/issues/11/comments")
        assert payload is not None
        if "Read the report." in str(payload.get("body", "")):
            raise GHCommandError(
                1,
                ["gh", "api"],
                "",
                "gh: Resource not accessible by integration (HTTP 403)\n",
            )
        posted.append(payload)
        return {"id": 111}

    api.rest.side_effect = rest
    check = mocker.patch("tbhbdev.content.issues.check", autospec=True)
    check.return_value.refusals = ()

    assert (
        issue.main(
            ["comment", "example/demo#11", "--body", "Initial write."],
            "tbhbdev issue",
        )
        == 0
    )
    capsys.readouterr()
    stale_argv = [
        "comment",
        "example/demo#11",
        "--body",
        "Read the report.",
        "--request-id",
        "c-stale",
        "--if-version",
        "1",
    ]
    assert issue.main(stale_argv, "tbhbdev issue") == 2
    capsys.readouterr()
    assert (
        issue.main(
            ["comment", "example/demo#11", "--body", "Other write."],
            "tbhbdev issue",
        )
        == 0
    )
    capsys.readouterr()
    assert issue.main(stale_argv, "tbhbdev issue") == 1
    assert "revision conflict for example/demo#11: expected 1, got 2" in (
        capsys.readouterr().err
    )
    assert len(posted) == 2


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
