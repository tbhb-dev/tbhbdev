# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests of the merge command with fake gh, cog and gitleaks."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from tbhbdev.guard.secret_scan import REPO_RULES, without_name_rules
from tbhbdev.identity.commit.policy import AGENT_EMAIL
from tbhbdev.identity.records import sha256_64
from tbhbdev.identity.storage import user_store
from tbhbdev.merge import command
from tbhbdev.merge.command import main
from tbhbdev.merge.github import QUEUE_QUERY, VIEW_FIELDS
from tbhbdev.support.model import MANAGED_RUN_ENV
from tbhbdev.testing.builders.merge_examples import (
    ASSIST,
    GEN,
    OPENED,
    RENDERED,
    RENOVATE_AUTHOR,
    RENOVATE_BODY,
    SECTIONS,
)
from tbhbdev.testing.fakes.merge_github import (
    APPROVED_HEAD,
    OTHER_HEAD,
    TARGET,
    Tools,
    amend,
    commit,
    queue_data,
    queue_rules,
    read_back,
    repo_reads,
    run_main,
)
from tbhbdev.testing.files import read_jsonl
from tbhbdev.testing.fixtures.fake_tool import pythonpath

SRC = Path(command.__file__).parents[2]

httpx2 = command.httpx2
open_client = command.github_client

HARNESS_ENV = {"CLAUDE_CODE_SESSION_ID": "raw-session"}


AGENT_COMMITS = [
    commit(OTHER_HEAD, "human@example.com"),
    commit(APPROVED_HEAD, "other@example.com", AGENT_EMAIL),
]


def without_path(config: str) -> str:
    """A config with its ``path`` lines dropped: the scan points them at a copy."""
    return re.sub(r"^\s*path\s*=.*$", "", config, flags=re.MULTILINE)


def scan_config(tools: Tools) -> str:
    """The text of the config the one gitleaks call ran under, minus its paths."""
    (scanned,) = tools.scanned()
    return without_path(cast("str", scanned["config"]))


def full_config() -> str:
    """The private config under the test's HOME, minus its paths.

    Every scan drops the repository rules, so this is the config a scan that
    keeps the host rules runs under.
    """
    path = Path.home() / ".config" / "gitleaks" / "private.toml"
    return without_path(str(without_name_rules(path.read_text(), REPO_RULES)))


@pytest.mark.parametrize("flags", [(), ("--expect-head", APPROVED_HEAD.upper())])
def test_dry_run_prints_the_command_and_message_and_merges_nothing(
    tools: Tools, capsys: pytest.CaptureFixture[str], flags: tuple[str, ...]
) -> None:
    code = run_main("12", "--dry-run", *flags)
    out = capsys.readouterr().out
    assert code == 0
    assert out.startswith(
        "gh pr merge 12 --merge --subject 'feat(cli): add the stamp subcommand (#12)' "
        f"--body-file - --match-head-commit {APPROVED_HEAD}\n\n"
        "feat(cli): add the stamp subcommand (#12)\n\nWhy\n"
    )
    assert [call["argv"][1] for call in tools.calls()] == ["view"]  # type: ignore[index]


@pytest.mark.parametrize("flags", [(), ("--expect-head", APPROVED_HEAD)])
def test_merge_passes_subject_body_and_head(
    tools: Tools, flags: tuple[str, ...]
) -> None:
    assert run_main("12", *flags) == 0
    view, merge = tools.calls()
    assert view["argv"] == ["pr", "view", "12", "--json", VIEW_FIELDS]
    assert merge["argv"] == [
        "pr", "merge", "12", "--merge",
        "--subject", "feat(cli): add the stamp subcommand (#12)",
        "--body-file", "-", "--match-head-commit", APPROVED_HEAD,
    ]  # fmt: skip
    assert str(merge["stdin"]).startswith("Why\nRunning `tool stamp`")
    assert str(merge["stdin"]).endswith(
        "[1]: https://github.com/tbhb-dev/tbhbdev/issues/12\n"
    )


def test_agent_merge_refuses_a_missing_pre_push_hook(
    tools: Tools, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (Path.cwd() / ".git/hooks/pre-push").unlink()
    monkeypatch.setenv("CODEX_SESSION_ID", "test-session")
    assert run_main("12") == 1
    assert not (tools.bin / "gh.log").exists()
    err = capsys.readouterr().err
    assert "pre-push" in err
    assert "tbhbdev install" in err


def test_merge_scans_the_final_message(tools: Tools, tmp_path: Path) -> None:
    assert run_main("12") == 0
    merge = tools.calls()[1]
    subject = "feat(cli): add the stamp subcommand (#12)"
    (scanned,) = tools.scanned()
    assert scanned["cwd"] == str(tmp_path / "repo")
    assert scanned["stdin"] == f"{subject}\n\n{merge['stdin']}"
    assert scan_config(tools) == full_config()


@pytest.mark.parametrize("dry_run", [False, True])
def test_a_finding_in_the_current_body_stops_the_merge(
    tools: Tools,
    capsys: pytest.CaptureFixture[str],
    dry_run: bool,
) -> None:
    finding = '[{"RuleID": "some-rule", "StartLine": 3}]'
    (tools.bin / "gitleaks.spec").write_text(json.dumps([1, finding]))
    argv = ["12", "--dry-run"] if dry_run else ["12"]
    code = run_main(*argv)
    assert code == (
        "refusing the commit message for PR #12: gitleaks finds a secret: "
        "rule some-rule on line 3"
    )
    assert [call["argv"][1] for call in tools.calls()] == ["view"]  # type: ignore[index]
    assert "gh pr merge" not in capsys.readouterr().out


def test_a_missing_gitleaks_stops_the_merge(tools: Tools) -> None:
    (tools.bin / "gitleaks").unlink()
    code = run_main("12")
    assert str(code) == "gitleaks not found"
    assert [call["argv"][1] for call in tools.calls()] == ["view"]  # type: ignore[index]


def test_a_missing_private_config_stops_the_merge(tools: Tools, tmp_path: Path) -> None:
    (tmp_path / ".config" / "gitleaks" / "private.toml").unlink()
    code = run_main("12")
    assert "private.toml cannot be read" in str(code)
    assert tools.scanned() == []
    assert [call["argv"][1] for call in tools.calls()] == ["view"]  # type: ignore[index]


def test_merge_reports_gh_output_and_exit_code(
    tools: Tools, capsys: pytest.CaptureFixture[str]
) -> None:
    tools.view()
    spec = json.loads((tools.bin / "gh.spec").read_text())
    tools.gh(**{**spec, "merge_rc": 4, "merge_out": "o\n", "merge_err": "e\n"})
    assert run_main("3") == 4
    assert len(tools.calls()) == 2
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("o\n", "e\n")


def test_null_body_is_refused(tools: Tools) -> None:
    tools.view(body=None)
    assert "GitHub's default message" in str(run_main("3"))


def test_a_renovate_pr_merges_with_the_update_list(tools: Tools) -> None:
    tools.view(
        title="chore(deps): update dependency macos to v26",
        body=RENOVATE_BODY,
        author=RENOVATE_AUTHOR,
    )
    assert run_main("6") == 0
    assert tools.calls()[1]["stdin"] == "- macos 15 → 26 (major)\n"


@pytest.mark.parametrize(
    "author",
    [
        {"is_bot": False, "login": "app/tbhb-dev-renovate"},
        {"is_bot": True, "login": "app/dependabot"},
        {"login": "app/tbhb-dev-renovate"},
        "app/tbhb-dev-renovate",
        None,
    ],
)
def test_only_the_renovate_app_gets_the_short_body(
    tools: Tools, author: object
) -> None:
    tools.view(body=SECTIONS, author=author)
    assert run_main("6") == 0
    assert tools.calls()[1]["stdin"] == RENDERED


@pytest.mark.parametrize(
    "env",
    [
        HARNESS_ENV,
        {"CODEX_SESSION_ID": "s"},
        {"ANTIGRAVITY_CONVERSATION_ID": "c"},
    ],
)
def test_an_agent_environment_changes_nothing(
    tools: Tools, env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert run_main("12") == 0
    plain = tools.calls()
    (tools.bin / "gh.log").unlink()
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert run_main("12") == 0
    assert tools.calls() == plain
    assert [call["argv"][1] for call in plain] == ["view", "merge"]  # type: ignore[index]


def test_a_dry_run_is_the_same_in_an_agent_environment(
    tools: Tools, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert run_main("12", "--dry-run") == 0
    plain = capsys.readouterr().out
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "raw")
    assert run_main("12", "--dry-run") == 0
    assert capsys.readouterr().out == plain
    assert [call["argv"][1] for call in tools.calls()] == ["view", "view"]  # type: ignore[index]


def test_the_script_never_adds_human_trailers(tools: Tools) -> None:
    assert run_main("12") == 0
    stdin = str(tools.calls()[1]["stdin"])
    assert not re.search(r"Signed-off-by|Co-authored-by", stdin, re.IGNORECASE)


@pytest.mark.usefixtures("tools")
def test_runs_as_tbhbdev_merge(tmp_path: Path) -> None:
    env = {**os.environ, "PYTHONPATH": pythonpath(SRC)}
    env.pop("MUTANT_UNDER_TEST", None)
    done = subprocess.run(
        [sys.executable, "-m", "tbhbdev", "merge", "3", "--dry-run"],
        capture_output=True,
        text=True,
        check=False,
        cwd=tmp_path / "repo",
        env=env,
    )
    assert done.returncode == 0
    assert "gh pr merge 3" in done.stdout


def test_a_body_with_opened_by_merges_without_it(tools: Tools) -> None:
    tools.view(body=f"{SECTIONS}\n{OPENED}\n{GEN}\n")
    assert main(["7"]) == 0
    merge = tools.calls()[-1]
    assert cast("list[str]", merge["argv"])[:2] == ["pr", "merge"]
    assert merge["stdin"] == f"{RENDERED}\n{GEN}\n"


@pytest.mark.parametrize("argv", [("12",), ("12", "--dry-run")])
@pytest.mark.parametrize(
    ("out", "rc", "reduced"),
    [
        ("PRIVATE\n", 0, True),
        ("PUBLIC\n", 0, False),
        ("INTERNAL\n", 0, False),
        ("", 0, False),
        ("weird\n", 0, False),
        ("PRIVATE\n", 1, False),
    ],
)
def test_the_visibility_is_read_once_and_picks_the_config(
    tools: Tools, argv: tuple[str, ...], out: str, rc: int, reduced: bool
) -> None:
    spec = tools.bin / "gh.spec"
    answer = {"repo_out": out, "repo_rc": rc, "repo_err": "boom" if rc else ""}
    spec.write_text(json.dumps(json.loads(spec.read_text()) | answer))
    assert run_main(*argv) == 0
    (read,) = repo_reads(tools)
    assert read["argv"] == [
        "repo", "view", TARGET, "--json", "visibility", "--jq", ".visibility"
    ]  # fmt: skip
    assert (scan_config(tools) != full_config()) is reduced


def test_a_private_working_directory_merging_into_a_public_repo_gets_the_full_config(
    tools: Tools,
) -> None:
    other = "tbhb-dev/elsewhere"
    tools.view(url=f"https://github.com/{other}/pull/12")
    assert run_main("12") == 0
    (read,) = repo_reads(tools)
    assert read["argv"][2] == other  # type: ignore[index]
    assert scan_config(tools) == full_config()


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize(
    "case",
    [
        (AGENT_COMMITS, "## Why\n\nw\n", "missing final trailer paragraph"),
        (
            AGENT_COMMITS,
            f"## Why\n\nw\n\n{ASSIST}\n{GEN}\n",
            "Generated-by must come before Assisted-by",
        ),
        (
            [commit()],
            f"## Why\n\nw\n\n{ASSIST}\n{GEN}\n",
            "Generated-by must come before Assisted-by",
        ),
    ],
)
def test_invalid_pr_trailers_refuse_before_preview_or_merge(
    tools: Tools,
    capsys: pytest.CaptureFixture[str],
    case: tuple[list[dict[str, object]], str, str],
    dry_run: bool,
) -> None:
    commits, body, reason = case
    tools.view(commits=commits, body=body)
    args = ["12", "--dry-run"] if dry_run else ["12"]
    code = run_main(*args)
    assert isinstance(code, str)
    assert reason in code
    if reason == "missing final trailer paragraph":
        assert code == (
            "the PR body cannot be merged as is: "
            "agent PR is missing final trailer paragraph; "
            "add a valid trailer paragraph with tbhbdev pr edit"
        )
    assert "tbhbdev pr edit" in code
    assert capsys.readouterr().out == ""
    (view,) = tools.calls()
    assert cast("list[str]", view["argv"])[:2] == ["pr", "view"]
    assert tools.scanned() == []


@pytest.mark.parametrize("block", [GEN, ASSIST, f"{GEN}\n{ASSIST}"])
def test_an_agent_pr_merges_with_its_body_trailers(tools: Tools, block: str) -> None:
    tools.view(commits=AGENT_COMMITS, body=f"{SECTIONS}\n{block}\n")
    assert main(["12"]) == 0
    view, merge = tools.calls()
    assert cast("list[str]", view["argv"])[-1] == VIEW_FIELDS
    assert "commits" in VIEW_FIELDS.split(",")
    assert merge["stdin"] == f"{RENDERED}\n{block}\n"
    assert read_back(f"fix: x\n\n{merge['stdin']}") == f"{block}\n"


@pytest.mark.parametrize(
    "commits",
    [[commit()], [commit(APPROVED_HEAD, "human@example.com")]],
)
def test_a_non_agent_pr_needs_no_trailer_block(
    tools: Tools, commits: list[dict[str, object]]
) -> None:
    tools.view(commits=commits, body=SECTIONS)
    assert main(["12"]) == 0
    assert tools.calls()[1]["stdin"] == RENDERED


def test_renovate_keeps_its_path_even_with_an_agent_commit(
    tools: Tools, capsys: pytest.CaptureFixture[str]
) -> None:
    tools.view(
        commits=AGENT_COMMITS,
        author=RENOVATE_AUTHOR,
        body=RENOVATE_BODY,
    )
    assert main(["12", "--dry-run"]) == 0
    assert capsys.readouterr().out.endswith("\n\n- macos 15 → 26 (major)\n")


def test_agent_preview_keeps_legacy_trailers(
    tools: Tools, capsys: pytest.CaptureFixture[str]
) -> None:
    tools.view(commits=AGENT_COMMITS, body=f"{SECTIONS}\n{OPENED}\n{GEN}\n")
    assert main(["12", "--dry-run"]) == 0
    assert capsys.readouterr().out.endswith(f"\n\n{RENDERED}\n{GEN}\n")


def test_unfinished_preview_is_refused(
    tools: Tools, capsys: pytest.CaptureFixture[str]
) -> None:
    marker = "Unfinished rescue draft: replace this body before merging."
    tools.view(body=f"\n  {marker}\n\n{SECTIONS}")
    assert "still the rescue placeholder" in str(run_main("12", "--dry-run"))
    assert capsys.readouterr().out == ""


def test_schema_refusal_blocks_writes(
    queued_tools: Tools, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cue = tmp_path / "reject-cue"
    cue.write_text(
        "#!/bin/sh\necho 'sections.0: schema refused a section' >&2\nexit 1\n"
    )
    cue.chmod(0o755)
    monkeypatch.setattr("tbhbdev.cue_runtime.resolve", lambda: cue)
    assert "schema refused a section" in str(run_main("12"))
    assert [call["argv"][1] for call in queued_tools.calls()] == ["view"]  # type: ignore[index]


def test_git_trailer_mismatch_blocks_writes(queued_tools: Tools) -> None:
    trailer = GEN.replace(": LLM", ":\tLLM", 1)
    queued_tools.view(body=f"{SECTIONS}\n{trailer}\n", baseRefName="release/One")
    amend(queued_tools, rules_out=queue_rules("MERGE"))
    assert "the trailer block did not survive" in str(run_main("12"))
    assert [call["argv"][1] for call in queued_tools.calls()] == ["view"]  # type: ignore[index]


def test_dry_run_preview_is_exact(
    tools: Tools, capsys: pytest.CaptureFixture[str]
) -> None:
    tools.view(title="fix: x", body=SECTIONS)
    assert main(["12", "--dry-run"]) == 0
    assert capsys.readouterr().out == (
        "gh pr merge 12 --merge --subject 'fix: x (#12)' "
        f"--body-file - --match-head-commit {APPROVED_HEAD}\n\n"
        f"fix: x (#12)\n\n{RENDERED}"
    )


def test_main_reads_process_arguments_and_keeps_the_program_name(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["merge-preview", "--help"])
    with pytest.raises(SystemExit) as info:
        main(prog="custom-merge")
    assert info.value.code == 0
    out = capsys.readouterr().out
    assert out.startswith("usage: custom-merge ")
    assert "[--expect-head SHA]" in out
    assert "Merge a PR with a clean merge commit message." in out


def test_main_reports_every_refusal_before_scanning_or_printing(
    tools: Tools, capsys: pytest.CaptureFixture[str]
) -> None:
    tools.view(
        state="CLOSED",
        isDraft=True,
        mergeable="CONFLICTING",
        mergeStateStatus="BLOCKED",
    )
    with pytest.raises(SystemExit) as info:
        main(["37", "--dry-run"])
    assert str(info.value) == (
        "not merging PR #37: the PR is closed; the PR is a draft; "
        "gh reports mergeable=CONFLICTING; gh reports mergeStateStatus=BLOCKED"
    )
    assert capsys.readouterr().out == ""
    assert len(tools.calls()) == 1
    assert repo_reads(tools) == []
    assert tools.scanned() == []


@pytest.mark.parametrize("dry_run", [False, True])
def test_main_passes_the_full_message_and_target_visibility_to_the_scan(
    tools: Tools, dry_run: bool
) -> None:
    tools.view(title="fix: x", body=SECTIONS)
    amend(tools, repo_out="PRIVATE\n")
    args = ["37", "--dry-run"] if dry_run else ["37"]
    assert main(args) == 0
    (scanned,) = tools.scanned()
    assert scanned["stdin"] == f"fix: x (#37)\n\n{RENDERED}"
    assert scan_config(tools) != full_config()


def test_an_empty_body_refuses_the_merge_method(tools: Tools) -> None:
    tools.view(title="fix: x", body="")
    code = run_main("12")
    assert "GitHub's default message" in str(code)
    assert [call["argv"][1] for call in tools.calls()] == ["view"]  # type: ignore[index]


def test_a_default_form_subject_refuses_the_merge_method(tools: Tools) -> None:
    tools.view(title="Merge pull request #5 from x/y", body="## Why\n\nw\n")
    code = run_main("12")
    assert "GitHub's default message" in str(code)
    assert [call["argv"][1] for call in tools.calls()] == ["view"]  # type: ignore[index]


@pytest.mark.parametrize("method", ["MERGE", "merge"])
def test_merge_queue_dry_run_prints_the_cleaned_message(
    tools: Tools, capsys: pytest.CaptureFixture[str], method: str
) -> None:
    tools.view(title="fix: tidy", body=SECTIONS)
    amend(
        tools,
        rules_out=queue_rules(method),
        queue_out=queue_data(),
    )
    assert run_main("12", "--dry-run") == 0
    # The body already matches, so no edit is previewed.
    assert capsys.readouterr().out == (
        "gh pr merge 12 --merge --subject 'fix: tidy (#12)' "
        f"--body-file - --match-head-commit {APPROVED_HEAD}\n\n"
        f"fix: tidy (#12)\n\n{RENDERED}"
    )
    _, before = tools.calls()
    assert cast("list[str]", before["argv"])[-1] == "number=12"


def test_merge_queue_refuses_a_default_message(tools: Tools) -> None:
    tools.view(title="fix: tidy", body="")
    amend(tools, rules_out=queue_rules("MERGE"))
    assert run_main("12") == (
        "not merging PR #12: the merge commit would get "
        "GitHub's default message, not the cleaned PR body"
    )
    assert len(tools.calls()) == 1


@pytest.mark.parametrize(
    ("state", "code", "output"),
    [
        (queue_data(state="OPEN", isInMergeQueue=True), 0, "PR #12 queued\n"),
        (
            queue_data(state="MERGED", mergeCommit={"oid": "def456"}),
            0,
            "PR #12 merged as def456\n",
        ),
        (
            queue_data(state="OPEN", removal={"id": "new", "reason": "CI failed"}),
            "PR #12 dequeued: CI failed",
            "",
        ),
        (
            queue_data(state="OPEN", removal={"id": "old", "reason": "Old"}),
            "PR #12: GitHub reports no merge commit, queue entry, or new removal",
            "",
        ),
    ],
)
def test_merge_queue_reports_the_result_using_the_previous_removal(
    tools: Tools,
    capsys: pytest.CaptureFixture[str],
    state: str,
    code: int | str,
    output: str,
) -> None:
    tools.view(title="fix: tidy", body=SECTIONS)
    amend(
        tools,
        rules_out=queue_rules("MERGE"),
        queue_before_out=queue_data(removal={"id": "old", "reason": "Old"}),
        queue_out=state,
        merge_err="GitHub accepted the request.\n",
    )
    assert run_main("12") == code
    captured = capsys.readouterr()
    assert captured.out == output
    assert captured.err == "GitHub accepted the request.\n"
    _, before, merge, after = tools.calls()
    assert cast("list[str]", before["argv"])[-1] == "number=12"
    assert cast("list[str]", merge["argv"])[:4] == ["pr", "merge", "12", "--merge"]
    assert before == after


def test_merge_refuses_failed_queue_lookup(queued_tools: Tools) -> None:
    amend(queued_tools, queue_rc=1, queue_err="queue\n  unavailable\n")
    assert run_main("12") == "gh merge queue lookup failed: queue unavailable"
    _, lookup = queued_tools.calls()
    assert cast("list[str]", lookup["argv"])[:2] == ["api", "graphql"]
    assert queued_tools.scanned() == []


def test_a_queue_merge_refusal_preserves_the_gh_error(
    queued_tools: Tools, capsys: pytest.CaptureFixture[str]
) -> None:
    amend(queued_tools, merge_rc=1, merge_out="", merge_err="head changed\n")
    assert run_main("12") == 1
    assert capsys.readouterr().err == "head changed\n"
    assert len(queued_tools.calls()) == 3


def renovate_queue(tools: Tools) -> None:
    """A Renovate PR whose body differs from the composed one, queued."""
    tools.view(
        title="chore(deps): update dependency macos to v26",
        body=RENOVATE_BODY,
        author=RENOVATE_AUTHOR,
        baseRefName="release/One",
    )
    amend(
        tools,
        rules_out=queue_rules("MERGE"),
        queue_before_out=queue_data(removal={"id": "old", "reason": "Old"}),
        queue_out=queue_data(state="OPEN", isInMergeQueue=True),
    )


def test_a_failed_body_edit_stops_before_the_queue_merge(
    queued_tools: Tools, capsys: pytest.CaptureFixture[str]
) -> None:
    renovate_queue(queued_tools)
    amend(queued_tools, edit_rc=1, edit_out="out\n", edit_err="no access\n")
    assert run_main("12") == 1
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("out\n", "no access\n")
    assert len(queued_tools.calls()) == 3


def test_merge_queue_enqueues_with_the_matched_head(
    queued_tools: Tools, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_main("12") == 0
    assert capsys.readouterr().out == "PR #12 queued\n"
    rules = json.loads((queued_tools.bin / "gh.rules.log").read_text())
    assert rules["argv"] == [
        "api", "--paginate", "--slurp", f"repos/{TARGET}/rules/branches/release%2FOne",
    ]  # fmt: skip
    view, before, merge, after = queued_tools.calls()
    owner, repo = TARGET.split("/", 1)
    assert view["argv"] == ["pr", "view", "12", "--json", VIEW_FIELDS]
    assert before["argv"] == [
        "api", "graphql", "-f", f"query={QUEUE_QUERY}", "-f", f"owner={owner}",
        "-f", f"repo={repo}", "-F", "number=12",
    ]  # fmt: skip
    # The body already matches, so the edit that restarts CI is skipped.
    assert merge == {
        "argv": [
            "pr",
            "merge",
            "12",
            "--merge",
            "--subject",
            "fix: tidy (#12)",
            "--body-file",
            "-",
            "--match-head-commit",
            APPROVED_HEAD,
        ],
        "stdin": RENDERED,
    }
    assert before == after


def test_a_queued_renovate_merge_sets_the_update_list_as_the_body(
    queued_tools: Tools,
) -> None:
    renovate_queue(queued_tools)
    assert run_main("12") == 0
    edit = queued_tools.calls()[2]
    assert edit["argv"] == ["pr", "edit", "12", "--body-file", "-"]
    assert edit["stdin"] == "- macos 15 → 26 (major)\n"


def test_a_queued_merge_leaves_the_sectioned_body_as_it_is(
    queued_tools: Tools,
) -> None:
    """The body keeps its ``##`` headings: the merge posts no headingless one."""
    assert run_main("12") == 0
    assert [call["argv"][1] for call in queued_tools.calls()] == [  # type: ignore[index]
        "view", "graphql", "merge", "graphql",
    ]  # fmt: skip


def test_pending_checks_with_auto_merge_armed_exit_zero(
    queued_tools: Tools, capsys: pytest.CaptureFixture[str]
) -> None:
    amend(
        queued_tools,
        queue_out=queue_data(
            state="OPEN", isInMergeQueue=False, autoMergeRequest={"enabledAt": "t"}
        ),
    )
    assert run_main("12") == 0
    assert capsys.readouterr().out == ("PR #12: auto-merge armed, waiting on checks\n")


BYPASS_REPO = "tbhb-dev/tbhbdev"
BYPASS = ("12", "--bypass", "--reason", "queue\n stuck", "--expect-head", APPROVED_HEAD)
NOT_MERGING = "not merging around the queue: "
MINTED = "minted-app-value"
REVIEW_LAUNCH = "sha-256-64:" + "e" * 16
CALLER_SESSION = sha256_64("coordinator")
APP_REVIEW = {
    "id": "review-7",
    "author": {"login": "tbhb-dev-agent-reviews", "__typename": "Bot"},
    "body": (
        "ok\n\nGenerated-by: LLM harness=gemini;"
        f"model=gcp.gemini:m;run={REVIEW_LAUNCH}\n"
    ),
    "state": "APPROVED",
    "commit": {"oid": APPROVED_HEAD},
}


class Bypass:
    """The in-process seams of a bypass merge: secrets, token mint and merge call."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.reads: list[str] = []
        self.minted: list[dict[str, object]] = []
        self.merges: list[tuple[object, ...]] = []
        self.reply: tuple[int, str] = (200, "Pull Request successfully merged")
        monkeypatch.setattr(command.secrets, "read", self.read)
        monkeypatch.setattr(command, "mint_token", self.mint)
        monkeypatch.setattr(command, "put_merge", self.merge)

    def read(self, reference: str) -> str:
        self.reads.append(reference)
        return f"value-of-{reference.rsplit('/', 1)[1]}"

    def mint(self, _env: object, **kwargs: object) -> SimpleNamespace:
        self.minted.append(kwargs)
        return SimpleNamespace(token=MINTED)

    def merge(self, *args: object) -> tuple[int, str]:
        self.merges.append(args)
        return self.reply


@pytest.fixture
def coordinator(tools: Tools, monkeypatch: pytest.MonkeyPatch) -> Tools:
    """The real identity of the one caller that may bypass."""
    for name in MANAGED_RUN_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "coordinator")
    return tools


@pytest.fixture
def bypass(coordinator: Tools, monkeypatch: pytest.MonkeyPatch) -> Bypass:
    coordinator.view(
        url=f"https://github.com/{BYPASS_REPO}/pull/12",
        reviews=[APP_REVIEW],
        commits=[{**commit(), "messageBody": GEN}],
        statusCheckRollup=[
            {
                "name": "conclusion",
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
                "detailsUrl": f"https://github.com/{BYPASS_REPO}/actions/runs/5/job/99",
            }
        ],
    )
    return Bypass(monkeypatch)


def rows(name: str) -> list[dict[str, object]]:
    path = user_store() / name
    if not path.exists():
        return []
    return read_jsonl(path)


def test_bypass_refuses_another_repository(tools: Tools, bypass: Bypass) -> None:
    tools.view(reviews=[APP_REVIEW], commits=[{**commit(), "messageBody": GEN}])
    code = run_main(*BYPASS)
    assert code == (f"{NOT_MERGING}only tbhb-dev/afakt and tbhb-dev/tbhbdev may bypass")
    assert bypass.merges == []
    assert rows("bypass-merges.jsonl") == []


def test_bypass_refuses_a_pull_request_not_approved_at_the_head(
    tools: Tools, bypass: Bypass
) -> None:
    tools.view(url=f"https://github.com/{BYPASS_REPO}/pull/12", reviews=[])
    code = run_main(*BYPASS)
    assert str(code).startswith("not merging PR #12: 0 approvals at the head")
    assert bypass.minted == bypass.merges == []
    assert rows("bypass-merges.jsonl") == []


@pytest.mark.parametrize(
    ("field", "line"),
    [
        ("commit", GEN.replace("sha-256-64:" + "a" * 16, CALLER_SESSION)),
        ("body", f"Opened-by: LLM harness=codex;session={CALLER_SESSION}"),
    ],
)
def test_bypass_refuses_the_callers_own_pull_request(
    tools: Tools, bypass: Bypass, field: str, line: str
) -> None:
    own = {**commit(), "messageBody": line if field == "commit" else GEN}
    body = SECTIONS + f"\n{line}\n" if field == "body" else SECTIONS
    tools.view(
        url=f"https://github.com/{BYPASS_REPO}/pull/12",
        reviews=[APP_REVIEW],
        commits=[own],
        body=body,
    )
    code = run_main(*BYPASS)
    assert code == f"{NOT_MERGING}the caller's own session wrote this PR"
    assert bypass.minted == bypass.merges == []
    assert rows("bypass-merges.jsonl") == []


@pytest.mark.parametrize("repo", ["tbhb-dev/afakt", BYPASS_REPO])
@pytest.mark.usefixtures("coordinator")
def test_a_bypass_dry_run_as_the_coordinator_reaches_the_provider_check(
    tools: Tools, capsys: pytest.CaptureFixture[str], repo: str
) -> None:
    url = f"https://github.com/{repo}/pull/12"
    same = {**commit(), "messageBody": GEN.replace("anthropic:", "gcp.gemini:")}
    tools.view(url=url, reviews=[APP_REVIEW], commits=[same])
    assert run_main(*BYPASS, "--dry-run") == (
        "not merging PR #12: review review-7 came from branch provider gcp.gemini"
    )
    other = {**commit(), "messageBody": GEN}
    tools.view(url=url, reviews=[APP_REVIEW], commits=[other])
    assert run_main(*BYPASS, "--dry-run") == 0
    assert f"at {APPROVED_HEAD} pending=none" in capsys.readouterr().out


@pytest.mark.parametrize("name", MANAGED_RUN_ENV)
@pytest.mark.usefixtures("coordinator")
def test_a_bypass_dry_run_in_a_managed_run_is_refused(
    tools: Tools, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    monkeypatch.setenv(name, "managed-run")
    assert run_main(*BYPASS, "--dry-run") == (
        f"{NOT_MERGING}a managed agent run can't bypass the merge queue"
    )
    assert not (tools.bin / "gh.log").exists()


@pytest.mark.parametrize(
    ("env", "why"),
    [
        ({"CLAUDE_CODE_SESSION_ID": ""}, "can't establish the caller's identity"),
        (
            {"CODEX_SESSION_ID": "other"},
            "only a Claude Code session may bypass the merge queue",
        ),
    ],
)
@pytest.mark.usefixtures("coordinator")
def test_bypass_refuses_every_other_caller(
    tools: Tools, monkeypatch: pytest.MonkeyPatch, env: dict[str, str], why: str
) -> None:
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert run_main(*BYPASS) == NOT_MERGING + why
    assert not (tools.bin / "gh.log").exists()


def check_run(name: str, status: str, conclusion: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "conclusion": conclusion}


def waiting_view(tools: Tools, *checks: dict[str, str], **fields: object) -> None:
    """A bypassable PR with these checks, on a branch that requires two."""
    view: dict[str, object] = {
        "url": f"https://github.com/{BYPASS_REPO}/pull/12",
        "reviews": [APP_REVIEW],
        "commits": [{**commit(), "messageBody": GEN}],
        "statusCheckRollup": list(checks),
        "mergeStateStatus": "BLOCKED",
    }
    tools.view(**view | fields)
    contexts = [{"context": "conclusion"}, {"context": "lint"}]
    rule = {"type": "required_status_checks"}
    rule["parameters"] = {"required_status_checks": contexts}  # type: ignore[assignment]
    amend(tools, rules_out=json.dumps([[rule]]))


@pytest.mark.parametrize(
    "waiting",
    [
        check_run("conclusion", "IN_PROGRESS"),
        check_run("test", "QUEUED"),
        {"context": "external", "state": "PENDING"},
    ],
)
def test_pending_checks_need_the_option_and_are_logged(
    tools: Tools,
    bypass: Bypass,
    capsys: pytest.CaptureFixture[str],
    waiting: dict[str, str],
) -> None:
    waiting_view(tools, waiting)
    name = waiting.get("name") or waiting["context"]
    assert str(run_main(*BYPASS)).startswith(
        f"not merging PR #12: pending checks (--allow-pending merges anyway): {name};"
    )
    assert bypass.merges == []
    assert run_main(*BYPASS, "--allow-pending") == 0
    intent = rows("bypass-merges.jsonl")[0]
    assert (intent["allow_pending"], intent["pending_checks"]) == (True, [name])
    assert f"pending={name}; reason: queue stuck\n" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("checks", "fields", "why"),
    [
        (
            [check_run("test", "COMPLETED", "FAILURE")],
            {},
            "failing checks: test",
        ),
        ([], {"mergeable": "CONFLICTING"}, "mergeable=CONFLICTING"),
        ([], {"mergeStateStatus": "DIRTY"}, "mergeStateStatus=DIRTY"),
        (
            [check_run("conclusion", "COMPLETED", "SKIPPED")],
            {},
            "check conclusion is skipped",
        ),
        (
            [check_run("lint", "COMPLETED", "NEUTRAL")],
            {},
            "required check lint has no success",
        ),
    ],
)
def test_allow_pending_waives_only_pending_checks(
    tools: Tools,
    bypass: Bypass,
    checks: list[dict[str, str]],
    fields: dict[str, str],
    why: str,
) -> None:
    waiting_view(tools, check_run("slow", "QUEUED"), *checks, **fields)
    assert why in str(run_main(*BYPASS, "--allow-pending"))
    assert bypass.merges == []


def test_allow_pending_does_not_unblock_a_pr_with_nothing_pending(
    tools: Tools, bypass: Bypass
) -> None:
    waiting_view(tools, check_run("conclusion", "COMPLETED", "SUCCESS"))
    assert run_main(*BYPASS, "--allow-pending") == (
        "not merging PR #12: gh reports mergeStateStatus=BLOCKED"
    )
    assert bypass.merges == []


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


def test_bypass_dry_run_writes_no_row_and_mints_nothing(
    bypass: Bypass, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_main(*BYPASS, "--dry-run") == 0
    assert "would bypass the merge queue for PR #12" in capsys.readouterr().out
    assert bypass.reads == bypass.minted == bypass.merges == []
    assert rows("bypass-merges.jsonl") == rows("merge-writes.jsonl") == []


def test_bypass_merges_and_leaves_an_intent_row_and_a_result_row(
    tools: Tools, bypass: Bypass
) -> None:
    assert run_main(*BYPASS) == 0
    item = "host-0-shared/github-app-tbhb-dev-agent-bypass-merge"
    assert bypass.reads == [f"{item}/app_id", f"{item}/private_key"]
    (minted,) = bypass.minted
    assert minted["repository"] == BYPASS_REPO
    assert minted["app_id"] == "value-of-app_id"
    assert minted["pem"] == "value-of-private_key"
    (merge,) = bypass.merges
    assert merge[:3] == (MINTED, BYPASS_REPO, 12)
    assert cast("dict[str, str]", merge[3])["sha"] == APPROVED_HEAD
    assert [call["argv"][1] for call in tools.calls()] == ["view"]  # type: ignore[index]
    intent, result = rows("bypass-merges.jsonl")
    assert intent.pop("at")
    assert result.pop("at")
    assert intent == {
        "repo": BYPASS_REPO,
        "pr": 12,
        "head": APPROVED_HEAD,
        "review": "review-7",
        "review_launch": REVIEW_LAUNCH,
        "check_runs": [99],
        "caller_session": CALLER_SESSION,
        "reason": "queue stuck",
        "allow_pending": False,
        "pending_checks": [],
        "result": "intent",
    }
    assert result == intent | {"result": "merged"}
    assert (user_store() / "bypass-merges.jsonl").stat().st_mode & 0o777 == 0o600
    ledger = rows("merge-writes.jsonl")
    assert [(row["verb"], row["reason"]) for row in ledger] == [
        ("bypass-merge", "intent"),
        ("bypass-merge", "merged"),
    ]


def test_bypass_records_a_refused_merge(
    bypass: Bypass, capsys: pytest.CaptureFixture[str]
) -> None:
    bypass.reply = (405, "Head branch was modified")
    assert run_main(*BYPASS) == 1
    assert "Head branch was modified" in capsys.readouterr().err
    assert [row["result"] for row in rows("bypass-merges.jsonl")] == [
        "intent",
        "failed: 405 Head branch was modified",
    ]


def test_a_failed_intent_row_stops_the_bypass(
    bypass: Bypass, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(_row: dict[str, object]) -> None:
        message = "disk full"
        raise OSError(message)

    monkeypatch.setattr(command.write, "bypass_row", refuse)
    code = run_main(*BYPASS)
    assert str(code).startswith("not merging: the audit row was not written")
    assert bypass.reads == bypass.minted == bypass.merges == []


def test_a_failed_token_mint_is_recorded_and_merges_nothing(
    bypass: Bypass, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(_env: object, **_kwargs: object) -> SimpleNamespace:
        message = "no key"
        raise ValueError(message)

    monkeypatch.setattr(command, "mint_token", refuse)
    assert run_main(*BYPASS) == 1
    assert bypass.merges == []
    assert [row["result"] for row in rows("bypass-merges.jsonl")] == [
        "intent",
        "failed: 0 token mint ValueError",
    ]


def test_a_failed_result_row_only_warns(
    bypass: Bypass,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    written = command.write.bypass_row

    def intent_only(row: dict[str, object]) -> None:
        if row["result"] != "intent":
            message = "disk full"
            raise OSError(message)
        written(row)

    monkeypatch.setattr(command.write, "bypass_row", intent_only)
    assert run_main(*BYPASS) == 0
    captured = capsys.readouterr()
    assert "warning: the audit result was not written: disk full" in captured.err
    assert "PR #12 merged around the queue" in captured.out
    assert [row["result"] for row in rows("bypass-merges.jsonl")] == ["intent"]
    assert len(bypass.merges) == 1


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (httpx2.Response(200, json={"message": "merged"}), (200, "merged")),
        (
            httpx2.Response(405, json={"message": "Head was modified"}),
            (405, "Head was modified"),
        ),
        (httpx2.ConnectError("no route"), (0, "ConnectError")),
    ],
)
def test_put_merge_returns_the_status_and_github_message(
    monkeypatch: pytest.MonkeyPatch,
    answer: httpx2.Response | httpx2.ConnectError,
    expected: tuple[int, str],
) -> None:
    seen: list[httpx2.Request] = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        if isinstance(answer, httpx2.ConnectError):
            raise answer
        return answer

    def client(token: str) -> httpx2.Client:
        return open_client(token, transport=httpx2.MockTransport(handle))

    monkeypatch.setattr(command, "github_client", client)
    assert command.put_merge("tok", BYPASS_REPO, 12, {"sha": "s"}) == expected
    (request,) = seen
    assert request.method == "PUT"
    assert request.url.path == f"/repos/{BYPASS_REPO}/pulls/12/merge"
    assert request.headers["Authorization"] == "Bearer tok"
