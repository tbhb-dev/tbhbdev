# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for reading merge evidence through gh."""

import json
from types import SimpleNamespace
from typing import cast
from unittest.mock import call, patch

import pytest

from tbhbdev.identity.storage import user_store
from tbhbdev.merge.github import VIEW_FIELDS, check_repository, fetch, verify_head
from tbhbdev.testing.fakes.merge_github import (
    APPROVED_HEAD,
    OTHER_HEAD,
    REVIEWS,
    REVIEWS_APP,
    TARGET,
    Tools,
    amend,
    commit,
    queue_rules,
    repo_reads,
    run_main,
)
from tbhbdev.testing.files import read_jsonl

BYPASS_URL = "https://github.com/tbhb-dev/tbhbdev/pull/12"
BRANCH_GEN = "Generated-by: LLM harness=claude-code;model=anthropic:m"
APP_REVIEW = REVIEWS[-1] | {
    "body": "Generated-by: LLM harness=gemini;model=gcp.gemini:m"
}


def test_bypass_needs_an_expected_head(tools: Tools) -> None:
    assert run_main("12", "--bypass", "--reason", "r") == (
        "not merging around the queue: --bypass needs --expect-head"
    )
    assert not (tools.bin / "gh.log").exists()


@pytest.mark.parametrize(
    ("message", "review_body", "reason"),
    [
        ("", APP_REVIEW["body"], "has no Generated-by trailer"),
        (
            BRANCH_GEN.replace("anthropic:", ""),
            APP_REVIEW["body"],
            "has no known provider",
        ),
        (
            BRANCH_GEN,
            "Generated-by: LLM harness=gemini;model=m",
            "has no known provider",
        ),
        (BRANCH_GEN, "", "names no known harness in a Generated-by trailer"),
        (
            BRANCH_GEN.replace("anthropic:", "gcp.gemini:"),
            APP_REVIEW["body"],
            "came from branch provider",
        ),
        (
            "Generated-by: tbhbdev command=pr-create",
            APP_REVIEW["body"],
            "branch has no Generated-by trailer naming a provider",
        ),
    ],
)
def test_bypass_requires_distinct_attributed_providers(
    tools: Tools, message: str, review_body: str, reason: str
) -> None:
    tools.view(
        url=BYPASS_URL,
        reviews=[{**APP_REVIEW, "body": review_body}],
        commits=[{**commit(), "messageBody": message}],
    )
    with pytest.raises(SystemExit, match=reason):
        verify_head(12, APPROVED_HEAD, bypass=True)


def test_bypass_refuses_a_provider_that_wrote_any_branch_commit(tools: Tools) -> None:
    tools.view(
        url=BYPASS_URL,
        reviews=[APP_REVIEW, {**APP_REVIEW, "commit": {"oid": OTHER_HEAD}}],
        commits=[
            {
                **commit(OTHER_HEAD),
                "messageBody": BRANCH_GEN.replace("anthropic:", "gcp.gemini:"),
            },
            {**commit(), "messageBody": BRANCH_GEN},
        ],
    )
    with pytest.raises(SystemExit, match=r"came from branch provider gcp\.gemini"):
        verify_head(12, APPROVED_HEAD, bypass=True)
    amend(tools, compare_out=APPROVED_HEAD)
    assert verify_head(12, APPROVED_HEAD, bypass=True)[0].head == APPROVED_HEAD


@pytest.mark.parametrize("conclusion", ["FAILURE", "CANCELLED"])
def test_bypass_refuses_a_failed_check_even_with_a_successful_conclusion(
    tools: Tools, conclusion: str
) -> None:
    tools.view(
        url=BYPASS_URL,
        reviews=[APP_REVIEW],
        commits=[{**commit(), "messageBody": BRANCH_GEN}],
        statusCheckRollup=[
            {"name": "conclusion", "status": "COMPLETED", "conclusion": "SUCCESS"},
            {"name": "other", "status": "COMPLETED", "conclusion": conclusion},
        ],
    )
    with pytest.raises(SystemExit, match="failing checks: other"):
        verify_head(12, APPROVED_HEAD, bypass=True)


BYPASS = ("12", "--bypass", "--reason", "stuck", "--expect-head", APPROVED_HEAD)
NOT_MERGING = "not merging around the queue: "


@pytest.fixture
def coordinator(tools: Tools, monkeypatch: pytest.MonkeyPatch) -> Tools:
    """The real identity of the one caller that may bypass; only GitHub is fake."""
    monkeypatch.delenv("TBHBDEV_AGENT_RUN", raising=False)
    monkeypatch.delenv("TBHBDEV_RUN_NAME", raising=False)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "coordinator")
    return tools


def bypass_view(tools: Tools, *checks: dict[str, str], **fields: object) -> None:
    """A bypassable PR with these checks, on a branch that requires two."""
    view: dict[str, object] = {
        "url": BYPASS_URL,
        "reviews": [APP_REVIEW],
        "commits": [{**commit(), "messageBody": BRANCH_GEN}],
        "statusCheckRollup": list(checks),
        "mergeStateStatus": "BLOCKED",
    }
    tools.view(**view | fields)
    contexts = [{"context": "conclusion"}, {"context": "lint"}]
    parameters = {"required_status_checks": contexts}
    rule = {"type": "required_status_checks", "parameters": parameters}
    amend(tools, rules_out=json.dumps([[rule]]))


def check_run(name: str, status: str, conclusion: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "conclusion": conclusion}


PASSED = check_run("conclusion", "COMPLETED", "SUCCESS")
LINTED = check_run("lint", "COMPLETED", "SUCCESS")


@pytest.mark.parametrize("repo", ["tbhb-dev/afakt", "tbhb-dev/tbhbdev"])
def test_a_bypass_dry_run_as_the_coordinator_reaches_the_provider_check(
    coordinator: Tools, capsys: pytest.CaptureFixture[str], repo: str
) -> None:
    url = f"https://github.com/{repo}/pull/12"
    same = {**commit(), "messageBody": BRANCH_GEN.replace("anthropic:", "gcp.gemini:")}
    view = {"url": url, "mergeStateStatus": "CLEAN"}
    bypass_view(coordinator, PASSED, LINTED, **view, commits=[same])
    assert run_main(*BYPASS, "--dry-run") == (
        "not merging PR #12: review review-gemini came from branch provider gcp.gemini"
    )
    bypass_view(coordinator, PASSED, LINTED, **view)
    assert run_main(*BYPASS, "--dry-run") == 0
    assert "would bypass the merge queue for PR #12" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("name", "value", "why"),
    [
        ("TBHBDEV_AGENT_RUN", "1", "a managed agent run can't bypass the merge queue"),
        ("TBHBDEV_RUN_NAME", "x", "a managed agent run can't bypass the merge queue"),
        ("CLAUDE_CODE_SESSION_ID", "", "can't establish the caller's identity"),
        (
            "CODEX_SESSION_ID",
            "x",
            "only a Claude Code session may bypass the merge queue",
        ),
    ],
)
def test_a_bypass_dry_run_refuses_every_other_caller(
    coordinator: Tools,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    value: str,
    why: str,
) -> None:
    monkeypatch.setenv(name, value)
    assert run_main(*BYPASS, "--dry-run") == NOT_MERGING + why
    assert not (coordinator.bin / "gh.log").exists()


@pytest.mark.parametrize(
    "waiting",
    [
        check_run("conclusion", "IN_PROGRESS"),
        check_run("test", "QUEUED"),
        {"context": "external", "state": "PENDING"},
    ],
)
def test_pending_checks_need_the_option_and_are_logged(
    coordinator: Tools, monkeypatch: pytest.MonkeyPatch, waiting: dict[str, str]
) -> None:
    minted = SimpleNamespace(token=APPROVED_HEAD)
    monkeypatch.setattr("tbhbdev.merge.command.secrets.read", str)
    monkeypatch.setattr("tbhbdev.merge.command.mint_token", lambda *_, **__: minted)
    monkeypatch.setattr("tbhbdev.merge.command.put_merge", lambda *_: (200, "ok"))
    bypass_view(coordinator, waiting)
    name = waiting.get("name") or waiting["context"]
    refused = (
        f"not merging PR #12: pending checks (--allow-pending merges anyway): {name};"
    )
    assert str(run_main(*BYPASS)).startswith(refused)
    assert run_main(*BYPASS, "--allow-pending") == 0
    intent = read_jsonl(user_store() / "bypass-merges.jsonl")[0]
    logged = (intent["reason"], intent["allow_pending"], intent["pending_checks"])
    assert logged == ("stuck", True, [name])


@pytest.mark.parametrize(
    ("check", "fields", "why"),
    [
        (check_run("test", "COMPLETED", "FAILURE"), {}, "failing checks: test"),
        (LINTED, {"mergeable": "CONFLICTING"}, "mergeable=CONFLICTING"),
        (LINTED, {"mergeStateStatus": "DIRTY"}, "mergeStateStatus=DIRTY"),
        (check_run("conclusion", "COMPLETED", "SKIPPED"), {}, "conclusion is skipped"),
        (check_run("lint", "COMPLETED", "NEUTRAL"), {}, "lint has no success"),
    ],
)
def test_allow_pending_waives_only_pending_checks(
    coordinator: Tools, check: dict[str, str], fields: dict[str, str], why: str
) -> None:
    bypass_view(coordinator, check_run("slow", "QUEUED"), check, **fields)
    assert why in str(run_main(*BYPASS, "--dry-run", "--allow-pending"))


def test_allow_pending_does_not_unblock_a_pr_with_nothing_pending(
    coordinator: Tools,
) -> None:
    bypass_view(coordinator, PASSED, LINTED)
    assert run_main(*BYPASS, "--dry-run", "--allow-pending") == (
        "not merging PR #12: gh reports mergeStateStatus=BLOCKED"
    )


@pytest.mark.parametrize(
    ("flags", "why"),
    [
        (("--bypass",), f"{NOT_MERGING}--bypass needs a --reason"),
        (("--bypass", "--reason", " "), f"{NOT_MERGING}--bypass needs a --reason"),
        (("--reason", "r"), "not merging: --reason and --allow-pending need --bypass"),
        (
            ("--allow-pending",),
            "not merging: --reason and --allow-pending need --bypass",
        ),
    ],
)
def test_the_bypass_flags_go_together(
    tools: Tools, flags: tuple[str, ...], why: str
) -> None:
    assert run_main("12", "--expect-head", APPROVED_HEAD, *flags) == why
    assert not (tools.bin / "gh.log").exists()


def settings_calls(tools: Tools) -> list[dict[str, object]]:
    log = tools.bin / "gh.settings.log"
    return read_jsonl(log)


@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({"mergeStateStatus": "UNSTABLE"}, "mergeStateStatus=UNSTABLE"),
        ({"reviewDecision": "REVIEW_REQUIRED"}, "reviewDecision=REVIEW_REQUIRED"),
        ({"reviewDecision": None}, "no reviewDecision"),
        ({"headRefOid": "short"}, "no full headRefOid"),
        ({"reviews": []}, "0 approvals at the head, need 1"),
        *(
            (
                {"reviews": [{"state": state}]},
                "0 approvals at the head, need 1",
            )
            for state in ("COMMENTED", "DISMISSED", "PENDING")
        ),
        (
            {"reviews": [REVIEWS[0] | {"author": None}]},
            "review with invalid verdict, author or commit",
        ),
        (
            {"reviews": [item | {"commit": {"oid": OTHER_HEAD}} for item in REVIEWS]},
            "0 approvals at the head, need 1",
        ),
        (
            {
                "reviews": [
                    item | {"author": {"login": REVIEWS_APP, "__typename": "User"}}
                    for item in REVIEWS
                ]
            },
            "0 approvals at the head, need 1",
        ),
        ({"statusCheckRollup": []}, "no checks to verify"),
        ({"statusCheckRollup": None}, "no usable statusCheckRollup"),
        ({"commits": {}}, "no usable commits"),
        ({"statusCheckRollup": [None]}, "invalid statusCheckRollup entry"),
        ({"commits": []}, "no commits for the current head"),
        ({"commits": [commit("short")]}, "commit with invalid SHA, message or authors"),
        ({"commits": [commit(OTHER_HEAD)]}, "commits do not end at the current head"),
        *[
            (
                {
                    "statusCheckRollup": [
                        {
                            "name": "conclusion",
                            "status": "COMPLETED",
                            "conclusion": outcome,
                        }
                    ]
                },
                f"check conclusion is {outcome.lower() or 'completed'}",
            )
            for outcome in ("SKIPPED", "NEUTRAL", "FAILURE", "")
        ],
    ],
)
def test_merge_refuses_unjudged_or_non_green_head(
    tools: Tools, fields: dict[str, object], reason: str
) -> None:
    tools.view(**fields)
    code = run_main("12")
    assert reason in str(code)
    assert len(tools.calls()) == 1


def test_merge_refuses_a_head_that_moved_since_approval(tools: Tools) -> None:
    current = "b" * 40
    tools.view(headRefOid=current)
    code = run_main("12", "--expect-head", APPROVED_HEAD)
    assert code == (
        f"not merging PR #12: expected head {APPROVED_HEAD}, "
        f"but the current head is {current}"
    )
    assert [call["argv"] for call in tools.calls()] == [
        ["pr", "view", "12", "--json", VIEW_FIELDS]
    ]


@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({"isDraft": True}, "draft"),
        ({"state": "MERGED"}, "merged"),
        ({"mergeable": "CONFLICTING"}, "mergeable=CONFLICTING"),
        ({"mergeStateStatus": "BLOCKED"}, "mergeStateStatus=BLOCKED"),
        ({"mergeStateStatus": "BEHIND"}, "BEHIND"),
        (
            {
                "mergeStateStatus": "BLOCKED",
                "statusCheckRollup": [
                    {"name": "lint", "conclusion": "FAILURE"},
                    {"context": "ci/x", "state": "ERROR"},
                    {"name": "ok", "conclusion": "SUCCESS"},
                ],
            },
            "failing checks: lint, ci/x",
        ),
    ],
)
def test_unmergeable_prs_are_refused_with_gh_s_reason(
    tools: Tools, fields: dict[str, object], reason: str
) -> None:
    tools.view(**fields)
    code = run_main("3")
    assert isinstance(code, str)
    assert code.startswith("not merging PR #3: ")
    assert reason in code
    if "statusCheckRollup" in fields:
        assert code == (
            "not merging PR #3: gh reports mergeStateStatus=BLOCKED; "
            "failing checks: lint, ci/x"
        )
    assert len(tools.calls()) == 1


def test_merge_retries_until_github_computes_mergeability(tools: Tools) -> None:
    tools.view(mergeable="UNKNOWN", mergeStateStatus="UNKNOWN")

    def finish_computing(_: float) -> None:
        tools.view()

    with patch("time.sleep", side_effect=finish_computing) as sleep:
        assert run_main("12") == 0
    sleep.assert_called_once_with(0.5)
    first, second, merge = tools.calls()
    view = ["pr", "view", "12", "--json", VIEW_FIELDS]
    assert first["argv"] == second["argv"] == view
    assert cast("list[str]", merge["argv"])[:3] == ["pr", "merge", "12"]


def test_merge_refuses_when_mergeability_stays_unknown(tools: Tools) -> None:
    tools.view(mergeable="UNKNOWN", mergeStateStatus="UNKNOWN")
    with patch("time.sleep") as sleep:
        code = run_main("12")
    assert "GitHub is still computing mergeability" in str(code)
    assert sleep.call_args_list == [call(0.5), call(1), call(2)]
    assert [entry["argv"] for entry in tools.calls()] == [
        ["pr", "view", "12", "--json", VIEW_FIELDS]
    ] * 4


def test_gh_view_failure_is_reported(tools: Tools) -> None:
    tools.gh(view_rc=1, view_err="no\nsuch pr\n")
    assert run_main("3") == "gh pr view failed: no such pr"


def test_gh_view_garbage_is_reported(tools: Tools) -> None:
    tools.gh(view_out="<html>")
    code = run_main("3")
    assert isinstance(code, str)
    assert code.startswith("gh pr view returned something that is not JSON")


def test_gh_view_requires_a_pull_request_object(tools: Tools) -> None:
    tools.gh(view_out="[]")
    assert run_main("12") == "gh pr view returned no usable pull request"


def test_gh_view_rejects_an_invalid_commit_author(tools: Tools) -> None:
    tools.view(commits=[commit() | {"authors": [{}]}])
    assert run_main("12") == "gh pr view returned invalid commit authors"


def test_missing_fields_default_to_empty_and_refuse(tools: Tools) -> None:
    tools.gh(view_out="{}")
    code = run_main("3")
    assert isinstance(code, str)
    assert "the PR is " in code


def test_gh_is_asked_for_the_author() -> None:
    assert "author" in VIEW_FIELDS.split(",")


@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"url": ""},
        {"url": 7},
        {"url": "not a url"},
        {"url": "https://github.com/o/n/pull/x"},
        {"url": "http://github.com/o/n/pull/12"},
        {"url": "https://gitlab.com/o/n/pull/12"},
        {"url": "https://github.com/o/n/issues/12"},
    ],
)
def test_an_unresolved_target_refuses_before_any_read_or_scan(
    tools: Tools, fields: dict[str, object]
) -> None:
    data = json.loads(json.loads((tools.bin / "gh.spec").read_text())["view_out"])
    data.pop("url")
    tools.gh(view_out=json.dumps(data | fields), repo_out="PRIVATE\n")
    assert "can't tell which repository" in str(run_main("12"))
    assert repo_reads(tools) == []
    assert tools.scanned() == []


def test_the_view_reads_the_url() -> None:
    assert "url" in VIEW_FIELDS.split(",")


@pytest.mark.parametrize("returncode", [2, -15])
def test_fetch_reports_every_nonzero_exit_with_normalized_stderr(
    tools: Tools, returncode: int
) -> None:
    tools.gh(view_rc=returncode, view_out="{}", view_err=" \tno\n such\r\npr  \t")
    with pytest.raises(SystemExit) as info:
        fetch(12)
    assert info.value.code == "gh pr view failed: no such pr"


def test_fetch_includes_the_json_decode_error(tools: Tools) -> None:
    tools.gh(view_out="{")
    with pytest.raises(SystemExit) as info:
        fetch(12)
    assert info.value.code == (
        "gh pr view returned something that is not JSON: "
        "Expecting property name enclosed in double quotes: line 1 column 2 (char 1)"
    )


def test_merge_requires_success_for_a_named_required_check(tools: Tools) -> None:
    contexts = [{"context": "lint"}]
    required = {
        "type": "required_status_checks",
        "parameters": {"required_status_checks": contexts},
    }
    amend(tools, rules_out=json.dumps([[required]]))
    code = run_main("12")
    assert "required check lint has no success at the head" in str(code)
    assert len(tools.calls()) == 1
    tools.view(
        statusCheckRollup=[
            {"context": "conclusion", "state": "SUCCESS"},
            {"context": "lint", "state": "SUCCESS"},
        ]
    )
    amend(tools, rules_out=json.dumps([[required]]))
    assert run_main("12") == 0


@pytest.mark.parametrize(
    ("checks", "reason"),
    [
        ([], "no usable required status checks"),
        ([{"context": ""}], "invalid required status check"),
    ],
)
def test_merge_refuses_invalid_required_checks(
    tools: Tools, checks: list[dict[str, str]], reason: str
) -> None:
    rule = {
        "type": "required_status_checks",
        "parameters": {"required_status_checks": checks},
    }
    amend(tools, rules_out=json.dumps([[rule]]))
    assert reason in str(run_main("12"))
    assert len(tools.calls()) == 1


@pytest.mark.parametrize(
    ("spec", "reason"),
    [
        (
            {"reviews_rc": 1, "reviews_err": "forbidden"},
            "gh review lookup failed: forbidden",
        ),
        ({"reviews_out": "<html>"}, "gh review lookup returned invalid JSON"),
        ({"reviews_out": "{}"}, "no usable pull request review data"),
        ({"reviews_out": '{"data": {}}'}, "no usable pull request review data"),
    ],
)
def test_merge_refuses_when_reviews_cannot_be_read(
    tools: Tools, spec: dict[str, object], reason: str
) -> None:
    amend(tools, **spec)
    assert reason in str(run_main("12"))
    assert len(tools.calls()) == 1


@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({"headRefOid": OTHER_HEAD}, "PR head changed"),
        ({"reviewDecision": "CHANGES_REQUESTED"}, "no longer reports reviewDecision"),
        (
            {"reviews": {"pageInfo": {"hasNextPage": True}, "nodes": REVIEWS}},
            "missing or incomplete review list",
        ),
    ],
)
def test_merge_refuses_when_review_evidence_changes(
    tools: Tools, fields: dict[str, object], reason: str
) -> None:
    path = tools.bin / "gh.spec"
    review = json.loads(json.loads(path.read_text())["reviews_out"])
    review["data"]["repository"]["pullRequest"].update(fields)
    amend(tools, reviews_out=json.dumps(review))
    assert reason in str(run_main("12"))
    assert len(tools.calls()) == 1


def test_the_merge_setting_is_read_from_the_pull_requests_repository(
    tools: Tools,
) -> None:
    check_repository(TARGET)
    (call,) = settings_calls(tools)
    assert call["argv"] == ["repo", "view", TARGET, "--json", "mergeCommitAllowed"]


@pytest.mark.parametrize(
    ("spec", "reason"),
    [
        (
            {"settings_out": '{"mergeCommitAllowed": false}'},
            "does not allow merge commits",
        ),
        ({"settings_rc": 1, "settings_err": "boom"}, "gh repo view failed: boom"),
        ({"settings_out": "not json"}, "no usable merge settings"),
        ({"settings_out": "[1]"}, "no usable merge settings"),
        ({"settings_out": "{}"}, "no usable merge settings"),
        (
            {"settings_out": '{"mergeCommitAllowed": "yes"}'},
            "no usable merge settings",
        ),
    ],
)
def test_unknown_or_disabled_merge_setting_refuses(
    tools: Tools, spec: dict[str, object], reason: str
) -> None:
    amend(tools, **spec)
    code = run_main("12")
    assert reason in str(code)
    assert [call["argv"][1] for call in tools.calls()] == ["view"]  # type: ignore[index]


@pytest.mark.parametrize(
    ("spec", "error"),
    [
        (
            {"rules_rc": 1, "rules_err": "forbidden"},
            "gh branch rules lookup failed: forbidden",
        ),
        ({"rules_out": "not JSON"}, "gh returned no usable branch rules"),
        ({"rules_out": "{}"}, "gh returned no usable branch rules"),
        ({"rules_out": "[]"}, "gh returned no usable branch rules"),
        ({"rules_out": "[{}]"}, "gh returned no usable branch rules"),
        ({"rules_out": "[[{}]]"}, "gh returned no usable branch rules"),
        ({"rules_out": "[[null]]"}, "gh returned no usable branch rules"),
        (
            {"rules_out": queue_rules("squash")},
            "not merging: unsupported branch merge queue method SQUASH",
        ),
        (
            {"rules_out": queue_rules("rebase")},
            "not merging: unsupported branch merge queue method REBASE",
        ),
        (
            {"rules_out": '[[{"type":"merge_queue"}]]'},
            "not merging: unsupported branch merge queue method (MISSING)",
        ),
    ],
)
def test_invalid_queue_rules_refuse(
    tools: Tools, spec: dict[str, object], error: str
) -> None:
    amend(tools, **spec)
    assert run_main("12") == error
    assert len(tools.calls()) == 1


def test_no_base_branch_refuses(tools: Tools) -> None:
    tools.view(baseRefName=None)
    assert run_main("12") == "not merging: gh pr view returned no base branch"
    assert len(tools.calls()) == 1


BAD_TRAILER = "Generated-by: LLM harness=mystery;model=m\n"


def test_an_own_commit_titled_with_a_pull_suffix_fails_the_gate(tools: Tools) -> None:
    own = commit() | {"messageHeadline": "fix: tidy (#1)", "messageBody": BAD_TRAILER}
    tools.view(commits=[own])
    code = run_main("12")
    assert isinstance(code, str)
    assert "a Generated-by trailer names unknown harness mystery" in code


def test_a_commit_main_holds_passes_whatever_it_says(tools: Tools) -> None:
    held = commit(OTHER_HEAD) | {"messageBody": BAD_TRAILER}
    tools.view(commits=[held, commit()])
    amend(tools, compare_out=f"{APPROVED_HEAD}\n")
    code = run_main("12")
    assert not (isinstance(code, str) and "unknown harness" in code)
    asked = json.loads((tools.bin / "gh.compare.log").read_text())
    assert asked["argv"] == [
        "api", "--paginate", f"repos/{TARGET}/compare/main...{APPROVED_HEAD}",
        "--jq", ".commits[].sha",
    ]  # fmt: skip


def test_the_ancestry_lookup_failure_is_reported(tools: Tools) -> None:
    tools.view()
    amend(tools, compare_rc=1, compare_err="no\nbase\n")
    assert run_main("12") == "gh commit ancestry lookup failed: no base"


def test_a_pr_with_108_checks_passes_the_dry_run(tools: Tools) -> None:
    skipped = {"name": "job", "status": "COMPLETED", "conclusion": "SKIPPED"}
    passed = {"name": "conclusion", "status": "COMPLETED", "conclusion": "SUCCESS"}
    tools.view(statusCheckRollup=[passed, *[skipped] * 107])
    assert run_main("12", "--dry-run") == 0


def test_a_cancelled_earlier_run_beside_a_newer_green_run_allows_the_merge(
    tools: Tools,
) -> None:
    run = {"name": "conclusion", "status": "COMPLETED"}
    old = {**run, "conclusion": "CANCELLED", "startedAt": "2026-01-01T10:00:00Z"}
    new = {**run, "conclusion": "SUCCESS", "startedAt": "2026-01-01T10:05:00Z"}
    tools.view(statusCheckRollup=[new, old])
    assert run_main("12", "--dry-run") == 0


def test_a_rollup_github_cut_off_refuses_the_merge(tools: Tools) -> None:
    skipped = {"name": "job", "status": "COMPLETED", "conclusion": "SKIPPED"}
    tools.view(statusCheckRollup=[skipped] * 100, rollup_total=108)
    assert run_main("12", "--dry-run") == (
        "not merging PR #12: gh pr view returned no usable statusCheckRollup "
        "or cut it off"
    )


def many_commits(count: int) -> list[dict[str, object]]:
    """The view's first 100 commits, ending at a head the view can't hold."""
    return [commit(f"{index:040x}", "a@b.c") for index in range(count)]


def test_a_pr_with_over_100_commits_is_read_in_full(tools: Tools) -> None:
    tools.view(commits=many_commits(100))
    rows = [*many_commits(109), commit(APPROVED_HEAD, "a@b.c")]
    amend(
        tools,
        commits_out="".join(f"{json.dumps(row)}\n" for row in rows),
        compare_out=APPROVED_HEAD,
    )
    assert run_main("12") == 0
    asked = json.loads((tools.bin / "gh.commits.log").read_text())
    assert asked["argv"][:3] == [
        "api",
        "--paginate",
        f"repos/{TARGET}/pulls/12/commits",
    ]


def test_a_commit_list_it_cannot_read_in_full_names_the_count_and_limit(
    tools: Tools,
) -> None:
    tools.view(commits=many_commits(100))
    rows = [*many_commits(249), commit(APPROVED_HEAD, "a@b.c")]
    amend(tools, commits_out="".join(f"{json.dumps(row)}\n" for row in rows))
    assert run_main("12") == (
        "not merging PR #12: the PR has at least 250 commits, "
        "and GitHub lists at most 250"
    )


def test_the_commit_list_lookup_failure_is_reported(tools: Tools) -> None:
    tools.view(commits=many_commits(100))
    amend(tools, commits_rc=1, commits_err="no\nlist\n")
    assert run_main("12") == "gh commit list lookup failed: no list"


def test_rearm_turns_auto_merge_off_before_queueing_again(
    queued_tools: Tools, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_main("12", "--rearm") == 0
    assert capsys.readouterr().out == "PR #12 queued\n"
    argvs = [cast("list[str]", call["argv"]) for call in queued_tools.calls()]
    assert [argv[:4] for argv in argvs if argv[:2] == ["pr", "merge"]] == [
        ["pr", "merge", "12", "--disable-auto"],
        ["pr", "merge", "12", "--merge"],
    ]


def test_rearm_stops_when_auto_merge_cannot_be_turned_off(
    queued_tools: Tools,
) -> None:
    amend(queued_tools, merge_rc=1, merge_out="", merge_err="no auto-merge\n")
    assert run_main("12", "--rearm") == 1
    merges = [c for c in queued_tools.calls() if c["argv"][:2] == ["pr", "merge"]]  # type: ignore[index]
    assert len(merges) == 1


def test_rearm_refuses_a_bypass_merge() -> None:
    assert run_main("12", "--rearm", "--bypass", "--expect-head", APPROVED_HEAD) == (
        "not merging around the queue: --rearm cannot go with --bypass"
    )
