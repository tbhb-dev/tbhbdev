# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for closing pull requests and issues, and managing issue edges."""

import json
import subprocess
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, cast
from unittest.mock import Mock

import pytest
from agent_example import settings

from tbhbdev import userconfig
from tbhbdev.content import issue_link_edges as edges
from tbhbdev.content.issue_client import IssueRef
from tbhbdev.content_model import Json, Refused
from tbhbdev.identity import trailers as identity_trailers
from tbhbdev.pull_request import attribution, close, opened, repository
from tbhbdev.support import tools

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path

    from tbhbdev.agent import model

ENV = {"CLAUDE_CODE_SESSION_ID": "raw-session"}
URL = "https://github.com/tbhb-dev/tbhbdev/pull/7"
OPENED_LINE = "Opened-by: LLM harness=claude-code;model=anthropic:m1"
POSTING = (
    "LLM harness=claude-code:2.1.0;model=anthropic:m1;"
    "session=sha-256-64:aaaaaaaaaaaaaaaa"
)
BODY = f"Why.\n\n{OPENED_LINE}\n"


@dataclass
class Gh:
    """A stub gh: canned view output, and a record of what ran."""

    view: dict[str, object] = field(
        default_factory=lambda: {
            "state": "OPEN",
            "url": URL,
            "body": BODY,
            "author": {"login": "tbhb-agent"},
            "headRefName": "feat/x y",
            "isCrossRepository": False,
        }
    )
    me: str = "tbhb-agent"
    me_rc: int = 0
    view_rc: int = 0
    close_rc: int = 0
    delete_rc: int = 0
    delete_stderr: str = "denied\n"
    list_out: str = "[]"
    list_rc: int = 0
    calls: list[list[str]] = field(default_factory=list)

    def __call__(self, argv: list[str]) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(argv))
        if argv[1] == "view":
            out = json.dumps(self.view) if self.view_rc == 0 else ""
            return subprocess.CompletedProcess(argv, self.view_rc, out, "no view")
        if argv[1] == "list":
            return subprocess.CompletedProcess(
                argv, self.list_rc, self.list_out, "no list"
            )
        if argv[:4] == ["api", "--hostname", "github.com", "user"]:
            return subprocess.CompletedProcess(
                argv, self.me_rc, f"{self.me}\n", "no me"
            )
        if argv[0] == "api":
            return subprocess.CompletedProcess(
                argv, self.delete_rc, "", self.delete_stderr
            )
        return subprocess.CompletedProcess(argv, self.close_rc, "closed\n", "warn\n")


@pytest.fixture
def gh(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Gh:
    stub = Gh()
    monkeypatch.setattr(close, "gh", stub)
    monkeypatch.setattr(close.content, "check_outgoing", Mock())
    monkeypatch.setattr(close.pr_publish, "scan_secrets", Mock())
    monkeypatch.setattr(close.pr_prose, "lint", Mock(return_value=[]))
    monkeypatch.setattr(repository, "origin_repository", lambda: "tbhb-dev/tbhbdev")

    def posting_value(env: Mapping[str, str]) -> str | None:
        return POSTING if env else None

    monkeypatch.setattr(attribution, "posting_value", posting_value)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    return stub


def root() -> str:
    ident = opened.opener(ENV)
    assert ident is not None
    return ident.root


def trailer_line() -> str:
    value = attribution.posting_value(ENV)
    assert value is not None
    return f"{identity_trailers.KEY_GEN}: {value}"


@pytest.fixture
def comment_client(monkeypatch: pytest.MonkeyPatch) -> Mock:
    client = Mock()
    client.rest.return_value = {"full_name": "example/demo", "visibility": "public"}
    monkeypatch.setattr(close.content, "resolve_client", Mock(return_value=client))
    monkeypatch.setattr(close.content, "resolve", Mock(return_value="gitleaks"))
    monkeypatch.setattr(
        close.pr_publish.pr_tools, "find_tool", Mock(return_value="gitleaks")
    )
    return client


def test_close_comment_refuses_a_secret_before_any_request(
    comment_client: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = "ghp_" + "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5"
    refusal = close.content.secret_scan.FindingRefusal(
        "close comment", [(1, "github-pat")]
    )
    scan = Mock(side_effect=refusal)
    monkeypatch.setattr(close.content.secret_scan, "scan", scan)
    lint = Mock()
    monkeypatch.setattr(close.pr_prose, "lint", lint)

    with pytest.raises(SystemExit, match="gitleaks finds a secret") as error:
        close.close_comment(token, "", POSTING, "example/demo")

    assert scan.call_args.args == (f"{token}\n\n{POSTING}\n", "close comment")
    assert token not in str(error.value)
    lint.assert_not_called()
    assert comment_client.mock_calls == []


def test_close_comment_refuses_a_vale_error_before_any_request(
    comment_client: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(close.content.secret_scan, "scan", Mock())
    lint = Mock(return_value=[(1, "vale ai-tells.Phrase: avoid this")])
    monkeypatch.setattr(close.pr_prose, "lint", lint)

    with pytest.raises(SystemExit, match=r"line 1: vale ai-tells\.Phrase"):
        close.close_comment("Done.", "", POSTING, "example/demo")

    assert lint.call_args.kwargs["vale_only"] is True
    assert comment_client.mock_calls == []


def test_close_comment_applies_destination_rules_after_local_checks(
    comment_client: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    checks = Mock(spec=object)
    problems: list[tuple[int, str]] = []
    scan = Mock(spec=close.content.secret_scan.scan)
    lint = Mock(spec=close.pr_prose.lint, return_value=problems)
    checks.attach_mock(scan, "scan")
    checks.attach_mock(lint, "lint")
    checks.attach_mock(comment_client, "client")
    monkeypatch.setattr(close.content.secret_scan, "scan", scan)
    monkeypatch.setattr(close.pr_prose, "lint", lint)

    assert close.close_comment("Done.", "", POSTING, "example/demo") == (
        f"Done.\n\n{POSTING}\n"
    )
    assert [call[0] for call in checks.mock_calls] == [
        "scan",
        "lint",
        "client.rest",
        "scan",
    ]
    assert [call.kwargs["visibility"] for call in scan.call_args_list] == [
        "PRIVATE",
        "PUBLIC",
    ]


def test_close_pr_it_opened_comments_the_reason_and_the_trailer(
    gh: Gh, capsys: pytest.CaptureFixture[str]
) -> None:
    opened.record_opened(root(), ["tbhb-dev/tbhbdev#7"])
    assert close.main(["pr", "close", "7", "--reason", "superseded"], env=ENV) == 0
    assert gh.calls[0][3:5] == gh.calls[-1][3:5]
    assert gh.calls[-1] == [
        "pr",
        "close",
        "7",
        "--repo",
        "github.com/tbhb-dev/tbhbdev",
        "--comment",
        f"superseded\n\n{trailer_line()}\n",
    ]
    out = capsys.readouterr()
    assert (out.out, out.err) == ("closed\n", "warn\n")


def test_close_another_sessions_pr_records_that_in_the_comment(gh: Gh) -> None:
    assert close.main(["pr", "close", "7", "--reason", "stale"], env=ENV) == 0
    assert gh.calls[-1][-1] == (
        f"Closed by a session other than the opener.\n\nstale\n\n{trailer_line()}\n"
    )


def test_a_pr_without_opened_by_by_the_agent_account_is_closed_on_that_basis(
    gh: Gh,
) -> None:
    gh.view["body"] = "Why.\n"
    assert close.main(["pr", "close", "7", "--reason", "stale"], env=ENV) == 0
    assert ["api", "--hostname", "github.com", "user", "--jq", ".login"] in gh.calls
    assert gh.calls[-1][-1] == (
        "Closed on the basis that its GitHub author is the agent account tbhb-agent"
        f" and it has no Opened-by line.\n\nstale\n\n{trailer_line()}\n"
    )


def test_a_bot_authored_pr_without_opened_by_is_closed_on_that_basis(gh: Gh) -> None:
    gh.view["body"] = "Why.\n"
    gh.view["author"] = {"is_bot": True, "login": "app/tbhb-dev-renovate"}
    assert close.main(["pr", "close", "7", "--reason", "stale"], env=ENV) == 0
    assert gh.calls[-1][-1] == (
        "Closed on the basis that its GitHub author is the bot account"
        f" app/tbhb-dev-renovate and it has no Opened-by line.\n\nstale\n\n"
        f"{trailer_line()}\n"
    )


@pytest.mark.parametrize(
    "author",
    [{"is_bot": True}, {"is_bot": True, "login": ""}, {"is_bot": "yes", "login": "x"}],
)
def test_a_bot_author_needs_a_flag_and_a_login(gh: Gh, author: object) -> None:
    gh.view["body"] = "Why.\n"
    gh.view["author"] = author
    with pytest.raises(SystemExit, match="no Opened-by line"):
        close.main(["pr", "close", "7", "--reason", "x"], env=ENV)


@pytest.mark.parametrize(
    "author", [{"login": ""}, {"login": 1}, {}, None, "tbhb-agent"]
)
def test_a_pr_with_no_readable_author_is_refused_without_asking_gh(
    gh: Gh, author: object
) -> None:
    gh.view["body"] = "Why.\n"
    gh.view["author"] = author
    with pytest.raises(SystemExit, match="no Opened-by line"):
        close.main(["pr", "close", "7", "--reason", "x"], env=ENV)
    assert [call[1] for call in gh.calls] == ["view"]


def test_a_pr_by_another_login_is_refused_after_one_account_lookup(gh: Gh) -> None:
    gh.view["body"] = "Why.\n"
    gh.view["author"] = {"login": "tbhb"}
    with pytest.raises(SystemExit, match="no Opened-by line"):
        close.main(["pr", "close", "7", "--reason", "x"], env=ENV)
    assert [call[0] for call in gh.calls] == ["pr", "api"]


def test_a_pr_without_opened_by_is_refused_when_the_account_cannot_be_read(
    gh: Gh,
) -> None:
    gh.view["body"] = "Why.\n"
    gh.me_rc = 1
    with pytest.raises(SystemExit, match="no Opened-by line"):
        close.main(["pr", "close", "7", "--reason", "x"], env=ENV)


def test_a_pr_without_opened_by_is_refused_when_the_account_differs(gh: Gh) -> None:
    gh.view["body"] = "Why.\n"
    gh.me = "someone-else"
    with pytest.raises(SystemExit, match="no Opened-by line"):
        close.main(["pr", "close", "7", "--reason", "x"], env=ENV)


def test_a_pr_that_is_not_open_is_refused(gh: Gh) -> None:
    gh.view["state"] = "MERGED"
    with pytest.raises(SystemExit, match="pr 7: it is MERGED, not OPEN"):
        close.main(["pr", "close", "7", "--reason", "x"], env=ENV)


def test_an_unreadable_pr_is_refused(gh: Gh) -> None:
    gh.view_rc = 1
    with pytest.raises(SystemExit, match="cannot read pr 7: no view"):
        close.main(["pr", "close", "7", "--reason", "x"], env=ENV)


def test_a_caller_that_is_not_an_agent_is_refused(gh: Gh) -> None:
    with pytest.raises(SystemExit, match="isn't a recognized agent session"):
        close.main(["pr", "close", "7", "--reason", "x"], env={})
    assert gh.calls == []


@pytest.mark.usefixtures("gh")
def test_an_invalid_trailer_value_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    def posting_value(_env: Mapping[str, str]) -> str | None:
        return "not llm"

    monkeypatch.setattr(attribution, "posting_value", posting_value)
    with pytest.raises(SystemExit, match="invalid LLM trailer: not llm: "):
        close.main(["pr", "close", "7", "--reason", "x"], env=ENV)


@pytest.mark.usefixtures("gh")
def test_a_corrupt_ledger_is_reported() -> None:
    path = opened.ledger_path(root())
    path.parent.mkdir(parents=True)
    path.write_text("nope")
    with pytest.raises(SystemExit, match="is not JSON"):
        close.main(["pr", "close", "7", "--reason", "x"], env=ENV)


def test_a_pr_url_that_is_not_a_pr_is_refused(gh: Gh) -> None:
    gh.view["url"] = "https://github.com/tbhb-dev/tbhbdev/issues/7"
    with pytest.raises(SystemExit, match="cannot read a pull request from"):
        close.main(["pr", "close", "7", "--reason", "x"], env=ENV)


def test_dry_run_prints_the_command_and_closes_nothing(
    gh: Gh, capsys: pytest.CaptureFixture[str]
) -> None:
    opened.record_opened(root(), ["tbhb-dev/tbhbdev#7"])
    assert close.main(["pr", "close", "7", "--reason", "r", "--dry-run"], env=ENV) == 0
    assert [call[1] for call in gh.calls] == ["view"]
    assert capsys.readouterr().out.startswith(
        "gh pr close 7 --repo github.com/tbhb-dev/tbhbdev --comment "
    )


def test_close_issue_with_a_reason_and_a_comment(gh: Gh) -> None:
    gh.view = {"state": "OPEN", "url": "https://github.com/tbhb-dev/tbhbdev/issues/3"}
    args = [
        "issue",
        "close",
        "3",
        "--reason",
        "not-planned",
        "--comment",
        "Out of scope.",
    ]
    assert close.main(args, env=ENV) == 0
    assert gh.calls[-1] == [
        "issue",
        "close",
        "3",
        "--repo",
        "github.com/tbhb-dev/tbhbdev",
        "--reason",
        "not planned",
        "--comment",
        f"Out of scope.\n\n{trailer_line()}\n",
    ]


def test_close_issue_pins_the_view_to_origin(gh: Gh) -> None:
    gh.view = {"state": "OPEN", "url": "https://github.com/tbhb-dev/tbhbdev/issues/3"}
    assert close.main(["issue", "close", "3", "--reason", "completed"], env=ENV) == 0
    assert gh.calls[0][:5] == [
        "issue",
        "view",
        "3",
        "--repo",
        "github.com/tbhb-dev/tbhbdev",
    ]


def test_close_issue_without_a_comment_uses_a_default(gh: Gh) -> None:
    gh.view = {"state": "OPEN", "url": "x"}
    assert close.main(["issue", "close", "3", "--reason", "completed"], env=ENV) == 0
    assert gh.calls[-1][-1] == f"Closed.\n\n{trailer_line()}\n"
    assert gh.calls[-1][6] == "completed"


def test_a_closed_issue_is_refused(gh: Gh) -> None:
    gh.view = {"state": "CLOSED", "url": "x"}
    with pytest.raises(SystemExit, match="issue 3: it is CLOSED, not OPEN"):
        close.main(["issue", "close", "3", "--reason", "completed"], env=ENV)


def test_an_unknown_issue_reason_is_a_usage_error(gh: Gh) -> None:
    with pytest.raises(SystemExit) as exc:
        close.main(["issue", "close", "3", "--reason", "whatever"], env=ENV)
    assert exc.value.code == 2
    assert gh.calls == []


@pytest.mark.parametrize("blank", ["", "   ", "\t\n"])
@pytest.mark.parametrize(
    "argv",
    [
        ["pr", "close", "7", "--reason"],
        ["issue", "close", "3", "--reason", "completed", "--comment"],
    ],
)
def test_a_blank_reason_or_comment_is_a_usage_error(
    gh: Gh, capsys: pytest.CaptureFixture[str], argv: list[str], blank: str
) -> None:
    with pytest.raises(SystemExit) as exc:
        close.main([*argv, blank], env=ENV)
    assert exc.value.code == 2
    last = capsys.readouterr().err.strip().splitlines()[-1]
    assert last.endswith("must not be blank")
    assert gh.calls == []


def test_a_non_blank_reason_is_kept_as_given(gh: Gh) -> None:
    assert close.main(["pr", "close", "7", "--reason", "  why  "], env=ENV) == 0
    assert "  why  \n" in gh.calls[-1][-1]


def test_the_real_gh_runs_through_shared_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[str]] = []

    def fake_run(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        seen.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")

    def find_tool(name: str) -> str:
        return f"/bin/{name}"

    monkeypatch.setattr(tools, "find_tool", find_tool)
    monkeypatch.setattr(tools, "run", fake_run)
    assert close.gh(["pr", "view"]).returncode == 0
    assert seen == [["/bin/gh", "pr", "view"]]


def test_the_parser_describes_itself_and_names_its_prog(
    capsys: pytest.CaptureFixture[str],
) -> None:
    parser = close.build_parser("p")
    assert parser.prog == "p"
    assert parser.description == "Close a PR or manage issues."
    with pytest.raises(SystemExit):
        parser.parse_args(["--help"])
    assert "Close a PR or manage issues." in capsys.readouterr().out


@pytest.mark.parametrize("kind", ["pr", "issue"])
def test_the_parser_requires_a_reason(
    kind: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exc:
        close.build_parser("p").parse_args([kind, "close", "3"])
    assert exc.value.code == 2
    assert "--reason" in capsys.readouterr().err


def test_the_parser_requires_a_kind_and_a_verb() -> None:
    cases: tuple[list[str], ...] = ([], ["pr"], ["issue"])
    for argv in cases:
        with pytest.raises(SystemExit):
            close.build_parser("p").parse_args(argv)


def test_the_parser_reads_the_pr_options() -> None:
    args = close.build_parser("p").parse_args(
        ["pr", "close", "3", "--reason", "r", "--dry-run"]
    )
    assert (args.kind, args.verb, args.number, args.reason, args.dry_run) == (
        "pr",
        "close",
        3,
        "r",
        True,
    )


def test_the_parser_reads_the_issue_options() -> None:
    args = close.build_parser("p").parse_args(
        ["issue", "close", "3", "--reason", "completed", "--comment", "c"]
    )
    assert (args.kind, args.reason, args.comment, args.dry_run) == (
        "issue",
        "completed",
        "c",
        False,
    )


def test_main_names_the_prog_in_usage(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        close.main(["--help"], prog="prog", env=ENV)
    assert capsys.readouterr().out.startswith("usage: prog ")


def test_main_reads_the_process_environment_by_default(
    gh: Gh, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    gh.view = {"state": "OPEN", "url": "x"}
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "raw-session")
    argv = ["issue", "close", "3", "--reason", "completed", "--dry-run"]
    assert close.main(argv) == 0
    assert capsys.readouterr().out.startswith("gh issue close 3 ")


def test_view_asks_gh_for_the_state_url_and_body(gh: Gh) -> None:
    close.view("issue", 7)
    assert gh.calls == [["issue", "view", "7", "--json", "state,url,body"]]


def test_view_of_a_pr_also_asks_for_the_head_branch(gh: Gh) -> None:
    close.view("pr", 7)
    fields = "state,url,body,author,headRefName,isCrossRepository"
    assert gh.calls == [["pr", "view", "7", "--json", fields]]


def test_view_pins_the_repo_when_given(gh: Gh) -> None:
    close.view("pr", 7, "tbhb-dev/tbhbdev")
    (call,) = gh.calls
    assert call[3:5] == ["--repo", "github.com/tbhb-dev/tbhbdev"]


DELETE = ["api", "-X", "DELETE", "repos/tbhb-dev/tbhbdev/git/refs/heads/feat/x%20y"]
PR_ARGS = ["pr", "close", "7", "--reason", "r", "--delete-branch"]


def test_delete_branch_deletes_the_same_repo_head_after_closing(gh: Gh) -> None:
    opened.record_opened(root(), ["tbhb-dev/tbhbdev#7"])
    assert close.main(PR_ARGS, env=ENV) == 0
    assert [call[0] for call in gh.calls] == ["pr", "pr", "pr", "api"]
    assert gh.calls[-2][:2] == ["pr", "close"]
    assert gh.calls[-1] == DELETE


def test_delete_branch_skips_a_fork_with_a_note(
    gh: Gh, capsys: pytest.CaptureFixture[str]
) -> None:
    gh.view["isCrossRepository"] = True
    assert close.main(PR_ARGS, env=ENV) == 0
    assert gh.calls[-1][:2] == ["pr", "close"]
    assert "not deleting branch feat/x y: it is on a fork" in capsys.readouterr().out


def test_dry_run_says_it_would_delete_the_branch(
    gh: Gh, capsys: pytest.CaptureFixture[str]
) -> None:
    assert close.main([*PR_ARGS, "--dry-run"], env=ENV) == 0
    assert [call[1] for call in gh.calls] == ["view", "list"]
    out = capsys.readouterr().out
    expected = "would delete branch feat/x y: gh api -X DELETE repos/tbhb-dev/tbhbdev"
    assert expected in out


def test_dry_run_says_it_would_skip_a_fork(
    gh: Gh, capsys: pytest.CaptureFixture[str]
) -> None:
    gh.view["isCrossRepository"] = True
    assert close.main([*PR_ARGS, "--dry-run"], env=ENV) == 0
    assert [call[1] for call in gh.calls] == ["view"]
    assert "not deleting branch feat/x y: it is on a fork" in capsys.readouterr().out


def test_without_the_flag_no_branch_is_deleted(gh: Gh) -> None:
    assert close.main(["pr", "close", "7", "--reason", "r"], env=ENV) == 0
    assert all(call[0] != "api" for call in gh.calls)


def test_a_failed_delete_returns_gh_exit_code(
    gh: Gh, capsys: pytest.CaptureFixture[str]
) -> None:
    gh.delete_rc = 1
    assert close.main(PR_ARGS, env=ENV) == 1
    assert "denied" in capsys.readouterr().err


@pytest.mark.parametrize("text", ["boom", "boom\n", ""])
def test_a_failed_delete_passes_gh_stderr_through_unchanged(
    gh: Gh, capsys: pytest.CaptureFixture[str], text: str
) -> None:
    gh.delete_rc = 1
    gh.delete_stderr = text
    assert close.main(PR_ARGS, env=ENV) == 1
    assert capsys.readouterr().err == "warn\n" + text


def test_a_failed_close_skips_the_delete(gh: Gh) -> None:
    gh.close_rc = 4
    assert close.main(PR_ARGS, env=ENV) == 4
    assert all(call[0] != "api" for call in gh.calls)


def test_issue_close_has_no_delete_branch_flag(gh: Gh) -> None:
    argv = ["issue", "close", "3", "--reason", "completed", "--delete-branch"]
    with pytest.raises(SystemExit) as exc:
        close.main(argv, env=ENV)
    assert exc.value.code == 2
    assert gh.calls == []


LIST = [
    "pr", "list", "--repo", "tbhb-dev/tbhbdev", "--base", "feat/x y",
    "--state", "open", "--json", "number",
]  # fmt: skip


def test_delete_branch_lists_open_prs_on_the_head_with_exact_argv(gh: Gh) -> None:
    assert close.main(PR_ARGS, env=ENV) == 0
    assert gh.calls[1] == LIST
    assert gh.calls[2][:2] == ["pr", "close"]


@pytest.mark.parametrize("dry", [[], ["--dry-run"]])
def test_open_dependents_refuse_before_anything_is_posted(
    gh: Gh, dry: list[str]
) -> None:
    gh.list_out = '[{"number": 15}, {"number": 12}]'
    with pytest.raises(SystemExit) as exc:
        close.main([*PR_ARGS, *dry], env=ENV)
    assert exc.value.code == "not closing: open PRs target branch feat/x y: #12, #15"
    assert [call[1] for call in gh.calls] == ["view", "list"]


def test_dry_run_without_dependents_reports_as_before(
    gh: Gh, capsys: pytest.CaptureFixture[str]
) -> None:
    assert close.main([*PR_ARGS, "--dry-run"], env=ENV) == 0
    assert "would delete branch feat/x y" in capsys.readouterr().out
    assert [call[1] for call in gh.calls] == ["view", "list"]


def test_a_failed_list_refuses(gh: Gh) -> None:
    gh.list_rc = 1
    with pytest.raises(SystemExit) as exc:
        close.main(PR_ARGS, env=ENV)
    assert exc.value.code == (
        "not closing: cannot list open PRs targeting feat/x y: no list"
    )
    assert [call[1] for call in gh.calls] == ["view", "list"]


@pytest.mark.parametrize(
    "out", ["not json", "{}", "[1]", '[{"id": 3}]', '[{"number": "3"}]']
)
def test_malformed_list_output_refuses(gh: Gh, out: str) -> None:
    gh.list_out = out
    with pytest.raises(SystemExit, match="cannot list open PRs"):
        close.main(PR_ARGS, env=ENV)
    assert [call[1] for call in gh.calls] == ["view", "list"]


def test_a_fork_skips_the_dependents_check(gh: Gh) -> None:
    gh.view["isCrossRepository"] = True
    gh.list_rc = 1
    assert close.main(PR_ARGS, env=ENV) == 0
    assert all(call[1] != "list" for call in gh.calls)


def test_without_the_flag_no_list_is_read(gh: Gh) -> None:
    gh.list_rc = 1
    assert close.main(["pr", "close", "7", "--reason", "r"], env=ENV) == 0
    assert all(call[1] != "list" for call in gh.calls)


def test_the_refusal_messages_are_exact(gh: Gh) -> None:
    gh.view["body"] = "Why.\n"
    gh.view["author"] = {"login": "tbhb"}
    with pytest.raises(SystemExit) as exc:
        close.main(["pr", "close", "7", "--reason", "x"], env=ENV)
    assert exc.value.code == (
        "not closing: the pull request has no Opened-by line (a human's?)"
    )
    with pytest.raises(SystemExit) as exc:
        close.main(["pr", "close", "7", "--reason", "x"], env={})
    assert exc.value.code == "not closing: the caller isn't a recognized agent session"


WORKER = "/opt/worker/bin/worker"
ISSUE = ["issue", "close", "3", "--reason", "completed", "--comment", "Done."]


@dataclass
class Worker:
    """A stub worker lookup: what it was asked, and what it answers."""

    why: str | None = None
    registered: str | None = WORKER
    asked: list[str | None] = field(default_factory=list)


@pytest.fixture
def worker(monkeypatch: pytest.MonkeyPatch, gh: Gh) -> Worker:
    stub = Worker()
    gh.view = {"state": "OPEN", "url": "https://github.com/tbhb-dev/tbhbdev/issues/3"}

    def refusal(registered: str | None) -> str | None:
        stub.asked.append(registered)
        return stub.why

    def load() -> model.Settings:
        return replace(settings(), worker_path=stub.registered)

    monkeypatch.setattr(close.worker_identity, "refusal", refusal)
    monkeypatch.setattr(close.loader, "load_agent", load)
    return stub


def test_a_matched_worker_closes_an_issue_with_a_closed_by_trailer(
    gh: Gh, worker: Worker
) -> None:
    args = [*ISSUE, "--worker-workflow", "run:7"]
    assert close.main(args, env={}) == 0
    assert gh.calls[-1] == [
        "issue",
        "close",
        "3",
        "--repo",
        "github.com/tbhb-dev/tbhbdev",
        "--reason",
        "completed",
        "--comment",
        "Done.\n\nClosed-by: worker/run:7\n",
    ]
    assert worker.asked == [WORKER]


def test_the_worker_trailer_is_never_a_generated_by_or_assisted_by(
    gh: Gh, worker: Worker
) -> None:
    close.main([*ISSUE, "--worker-workflow", "w"], env={})
    comment = gh.calls[-1][-1]
    assert "Generated-by" not in comment
    assert "Assisted-by" not in comment
    assert worker.asked == [WORKER]


def test_the_worker_dry_run_prints_the_trailer(
    gh: Gh, worker: Worker, capsys: pytest.CaptureFixture[str]
) -> None:
    assert close.main([*ISSUE, "--worker-workflow", "w", "--dry-run"], env={}) == 0
    assert "Closed-by: worker/w" in capsys.readouterr().out
    assert [call[:2] for call in gh.calls] == [["issue", "view"]]
    assert worker.asked == [WORKER]


def test_an_unmatched_worker_flag_closes_nothing(gh: Gh, worker: Worker) -> None:
    worker.why = "no ancestor process runs the registered worker /w"
    with pytest.raises(SystemExit) as caught:
        close.main([*ISSUE, "--worker-workflow", "w"], env={})
    assert str(caught.value) == (
        "not closing: --worker-workflow needs the registered worker: "
        "no ancestor process runs the registered worker /w"
    )
    assert gh.calls == []


def test_an_unregistered_worker_is_asked_with_no_path(gh: Gh, worker: Worker) -> None:
    worker.registered = None
    worker.why = "no [agent.worker] path is registered in the config"
    with pytest.raises(SystemExit, match=r"no \[agent\.worker\] path is registered"):
        close.main([*ISSUE, "--worker-workflow", "w"], env={})
    assert worker.asked == [None]
    assert gh.calls == []


def test_an_unreadable_config_closes_nothing(
    gh: Gh, worker: Worker, monkeypatch: pytest.MonkeyPatch
) -> None:
    def load() -> model.Settings:
        message = "/cfg/config.toml: [agent] table is required"
        raise userconfig.ConfigError(message)

    monkeypatch.setattr(close.loader, "load_agent", load)
    with pytest.raises(SystemExit) as caught:
        close.main([*ISSUE, "--worker-workflow", "w"], env={})
    assert str(caught.value) == "/cfg/config.toml: [agent] table is required"
    assert worker.asked == []
    assert gh.calls == []


def test_no_session_and_no_flag_is_refused_as_before(gh: Gh, worker: Worker) -> None:
    with pytest.raises(SystemExit, match="isn't a recognized agent session"):
        close.main(ISSUE, env={})
    assert worker.asked == []
    assert gh.calls == []


def test_a_harness_session_keeps_its_generated_by_trailer(
    gh: Gh, worker: Worker
) -> None:
    assert close.main([*ISSUE, "--worker-workflow", "w"], env=ENV) == 0
    assert gh.calls[-1][-1] == f"Done.\n\n{trailer_line()}\n"
    assert worker.asked == []


def test_a_harness_session_without_the_flag_is_unchanged(
    gh: Gh, worker: Worker
) -> None:
    assert close.main(ISSUE, env=ENV) == 0
    assert gh.calls[-1][-1] == f"Done.\n\n{trailer_line()}\n"
    assert worker.asked == []


def test_a_pr_close_has_no_worker_path(gh: Gh, worker: Worker) -> None:
    with pytest.raises(SystemExit) as caught:
        close.build_parser("p").parse_args(
            ["pr", "close", "7", "--reason", "r", "--worker-workflow", "w"]
        )
    assert caught.value.code == 2
    with pytest.raises(SystemExit, match="isn't a recognized agent session"):
        close.main(["pr", "close", "7", "--reason", "r"], env={})
    assert worker.asked == []
    assert gh.calls == []


def test_the_parser_reads_the_worker_workflow() -> None:
    parser = close.build_parser("p")
    assert parser.parse_args([*ISSUE, "--worker-workflow", "a:b"]).worker_workflow == (
        "a:b"
    )
    assert parser.parse_args(ISSUE).worker_workflow is None
    with pytest.raises(SystemExit):
        parser.parse_args([*ISSUE, "--worker-workflow", "a b"])


def test_issue_close_help_names_the_flag_and_the_table(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        close.main(["issue", "close", "--help"], prog="prog", env=ENV)
    text = " ".join(capsys.readouterr().out.split())
    assert (
        "--worker-workflow ID with no agent session, close as worker/ID: the "
        "caller must descend from the executable in the config's [agent.worker] "
        "table"
    ) in text


CHILD = IssueRef("example", "demo", 1)
OTHER = IssueRef("example", "demo", 2)
CLOSED_PR = IssueRef("example", "demo", 8)
MERGED_PR = IssueRef("example", "demo", 9)


def node(number: int) -> str:
    return f"I_node_{number}"


class EdgeClient:
    """Serve issue reads, record REST writes, and apply the duplicate mutations."""

    def __init__(self) -> None:
        self.writes: list[tuple[str, str, Json | None]] = []
        self.calls: list[tuple[str, Json]] = []
        self.canonical: dict[str, str] = {}
        self.closed: set[str] = set()
        self.fail = False

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        if method != "GET":
            self.writes.append((method, path, payload))
            return {}
        if path == "/repos/example/demo":
            return {"full_name": "example/demo", "visibility": "public"}
        if path.endswith("/dependencies/blocked_by?per_page=100"):
            return []  # type: ignore[return-value]
        number = int(path.rsplit("/", 1)[1])
        issue: Json = {
            "id": 1000 + number,
            "node_id": node(number),
            "url": path,
            "type": {"name": "Feature" if number == OTHER.number else "Task"},
        }
        if path.startswith("/repos/example/demo/pulls/"):
            return {"merged": number == MERGED_PR.number}
        if number >= CLOSED_PR.number:
            issue |= {"state": "closed", "pull_request": {}}
        return issue

    def graphql(self, query: str, variables: Json) -> Json:
        if self.fail:
            message = "GitHub GraphQL write failed"
            raise RuntimeError(message)
        sent = cast("dict[str, str]", variables["input"])
        record: Json = dict(sent)
        if "closeIssue(" in query:
            assert sent.keys() == {"issueId", "stateReason", "duplicateIssueId"}
            assert sent["stateReason"] == "DUPLICATE"
            self.calls.append(("closeIssue", record))
            self.closed.add(sent["issueId"])
            self.canonical[sent["issueId"]] = sent["duplicateIssueId"]
            return {"data": {"closeIssue": {"issue": {"state": "CLOSED"}}}}
        if "unmarkIssueAsDuplicate(" in query:
            assert sent.keys() == {"duplicateId", "canonicalId"}
            self.calls.append(("unmarkIssueAsDuplicate", record))
            if self.canonical.get(sent["duplicateId"]) != sent["canonicalId"]:
                message = "GitHub GraphQL write failed"
                raise RuntimeError(message)
            del self.canonical[sent["duplicateId"]]
            state = "CLOSED" if sent["duplicateId"] in self.closed else "OPEN"
            return {"data": {"unmarkIssueAsDuplicate": {"duplicate": {"state": state}}}}
        assert "reopenIssue(" in query
        assert sent.keys() == {"issueId"}
        self.calls.append(("reopenIssue", record))
        self.closed.discard(sent["issueId"])
        return {"data": {"reopenIssue": {"issue": {"state": "OPEN"}}}}


@pytest.mark.parametrize(
    ("kind", "directions", "write"),
    [
        (
            edges.Kind.PARENT,
            ("parent", "sub_issue"),
            ("POST", "/repos/example/demo/issues/2/sub_issues", {"sub_issue_id": 1001}),
        ),
        (
            edges.Kind.BLOCKER,
            ("blocked_by", "blocks"),
            (
                "POST",
                "/repos/example/demo/issues/1/dependencies/blocked_by",
                {"issue_id": 1002},
            ),
        ),
    ],
)
def test_v2_set_edge_returns_both_endpoints_and_directions(
    kind: edges.Kind, directions: tuple[str, str], write: tuple[str, str, Json]
) -> None:
    api = EdgeClient()
    edge = edges.set_edge(api, kind, CHILD, OTHER)
    assert edge == edges.Edge(kind, CHILD, OTHER, *directions)
    assert api.writes == [write]


@pytest.mark.parametrize(
    ("kind", "method", "path", "payload"),
    [
        (
            edges.Kind.PARENT,
            "DELETE",
            "/repos/example/demo/issues/2/sub_issue",
            {"sub_issue_id": 1001},
        ),
        (
            edges.Kind.BLOCKER,
            "DELETE",
            "/repos/example/demo/issues/1/dependencies/blocked_by/1002",
            None,
        ),
    ],
)
def test_v2_remove_edge_returns_both_endpoints_and_directions(
    kind: edges.Kind, method: str, path: str, payload: Json | None
) -> None:
    api = EdgeClient()
    edge = edges.remove_edge(api, kind, CHILD, OTHER)
    assert (edge.kind, edge.issue, edge.target) == (kind, CHILD, OTHER)
    assert api.writes == [(method, path, payload)]


def test_set_duplicate_closes_the_issue_against_the_canonical_node() -> None:
    api = EdgeClient()
    edge = edges.set_edge(api, edges.Kind.DUPLICATE, CHILD, OTHER)
    assert edge == edges.Edge(
        edges.Kind.DUPLICATE, CHILD, OTHER, "duplicate_of", "duplicates"
    )
    assert api.calls == [
        (
            "closeIssue",
            {
                "issueId": node(1),
                "stateReason": "DUPLICATE",
                "duplicateIssueId": node(2),
            },
        )
    ]
    assert api.canonical == {node(1): node(2)}
    assert api.writes == []


def test_remove_duplicate_clears_the_relationship_and_reopens_the_issue() -> None:
    api = EdgeClient()
    edges.set_edge(api, edges.Kind.DUPLICATE, CHILD, OTHER)
    api.calls.clear()
    edge = edges.remove_edge(api, edges.Kind.DUPLICATE, CHILD, OTHER)
    assert (edge.kind, edge.issue, edge.target) == (edges.Kind.DUPLICATE, CHILD, OTHER)
    assert api.calls == [
        ("unmarkIssueAsDuplicate", {"duplicateId": node(1), "canonicalId": node(2)}),
        ("reopenIssue", {"issueId": node(1)}),
    ]
    assert api.canonical == {}
    assert api.closed == set()
    assert api.writes == []


def test_remove_duplicate_does_not_reopen_an_issue_the_unmark_left_open() -> None:
    api = EdgeClient()
    api.canonical[node(1)] = node(2)
    edges.remove_edge(api, edges.Kind.DUPLICATE, CHILD, OTHER)
    assert [name for name, _ in api.calls] == ["unmarkIssueAsDuplicate"]


def test_remove_duplicate_of_another_canonical_raises_and_changes_nothing() -> None:
    api = EdgeClient()
    api.canonical[node(1)] = node(3)
    api.closed.add(node(1))
    with pytest.raises(RuntimeError, match="GraphQL write failed"):
        edges.remove_edge(api, edges.Kind.DUPLICATE, CHILD, OTHER)
    assert api.canonical == {node(1): node(3)}
    assert api.closed == {node(1)}


@pytest.mark.parametrize("write", [edges.set_edge, edges.remove_edge])
def test_a_failed_duplicate_write_propagates(
    write: Callable[[EdgeClient, edges.Kind, IssueRef, IssueRef], edges.Edge],
) -> None:
    api = EdgeClient()
    api.fail = True
    with pytest.raises(RuntimeError, match="GraphQL write failed"):
        write(api, edges.Kind.DUPLICATE, CHILD, OTHER)
    assert api.canonical == {}
    assert api.writes == []


def test_a_failed_check_writes_nothing() -> None:
    api = EdgeClient()
    with pytest.raises(Refused, match="cannot depend on itself"):
        edges.set_edge(api, edges.Kind.BLOCKER, CHILD, CHILD)
    with pytest.raises(Refused, match="cannot be its own duplicate"):
        edges.set_edge(api, edges.Kind.DUPLICATE, CHILD, CHILD)
    assert api.writes == []


def test_v1_only_a_merged_pull_request_satisfies_a_prerequisite() -> None:
    api = EdgeClient()
    assert not edges.satisfied(api, CLOSED_PR)
    assert edges.satisfied(api, MERGED_PR)


def test_a_closed_issue_blocker_is_satisfied_and_an_open_one_is_not() -> None:
    api = EdgeClient()
    assert not edges.satisfied(api, OTHER)


@pytest.mark.parametrize("remove", [False, True])
def test_dependency_flags_write_the_same_edge(
    monkeypatch: pytest.MonkeyPatch, remove: bool
) -> None:
    blocked, blocker = (f"/repos/example/demo/issues/{n}" for n in (7, 9))
    answers: dict[str, object] = {
        blocked: {"id": 107, "url": blocked},
        blocker: {"id": 109, "url": blocker},
        f"{blocker}/dependencies/blocked_by?per_page=100": list[object](),
    }
    verb = "unblock" if remove else "block"
    path = f"{blocked}/dependencies/blocked_by"
    expected = (
        ("DELETE", f"{path}/109") if remove else ("POST", path, {"issue_id": 109})
    )
    writes = Mock(return_value={})

    def rest(method: str, url: str, *args: object) -> object:
        return answers[url] if method == "GET" else writes(method, url, *args)

    monkeypatch.setattr("tbhbdev.content.issues.GitHubClient", lambda: Mock(rest=rest))
    monkeypatch.setattr("tbhbdev.content.issue_relationships.audit", Mock())
    first, second = "example/demo#7", "example/demo#9"
    link = ["link", first, "--blocked-by", second]
    for argv in (
        [verb, first, "--by", second],
        [verb, first, "--blocked-by", second],
        [verb, second, "--blocking", first],
        [*link, "--remove"] if remove else link,
    ):
        assert close.main(["issue", *argv]) == 0
        writes.assert_called_once_with(*expected)
        writes.reset_mock()
