# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for pull request command."""

import json
from subprocess import CompletedProcess
from typing import TYPE_CHECKING

import pytest
lazy from pytest_mock import MockerFixture

import tbhbdev
from tbhbdev.pull_request import command as pr_command
from tbhbdev.pull_request import draft as pr_draft
from tbhbdev.pull_request import draft_io as pr_draft_io
from tbhbdev.pull_request import publish as pr_publish
from tbhbdev.pull_request import sizing as pr_sizing
from tbhbdev.pull_request import tools as pr_tools
from tbhbdev.pull_request.draft import DRAFT
from tbhbdev.support import tools as support_tools
from tbhbdev.support.git import git
from tbhbdev.testing.builders.pr_draft_samples import replace_once
from tbhbdev.testing.fixtures import pr_test_support
from tbhbdev.testing.fixtures.fake_tool import PR_ORIGIN

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

import socket
from typing import TYPE_CHECKING

from tbhbdev import userconfig

if TYPE_CHECKING:
    from pathlib import Path

import os
import subprocess
import sys

from tbhbdev.identity.commit.policy import AGENT_EMAIL
from tbhbdev.identity.trailers import replace_trailer_fields
from tbhbdev.testing.builders.pr_draft_samples import BASE
from tbhbdev.testing.fixtures.fake_tool import PR_ORIGIN as ORIGIN
from tbhbdev.testing.fixtures.fake_tool import (
    pythonpath,
    write_fake,
)
from tbhbdev.testing.fixtures.pr_test_support import (
    OPENER,
    POSTING,
    SRC,
    World,
    ledgers,
    pin_vale,
    run_main,
    write_draft,
)

agent = pr_test_support.agent
draft_world = pr_test_support.draft_world
host_names = pr_test_support.host_names
world = pr_test_support.world


def test_pr_check_runs_the_pinned_vale(
    world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pinned = pin_vale(world, monkeypatch, tmp_path)
    log = tmp_path / "pinned-vale.log"
    record = f"open({str(log)!r}, 'a').write(sys.argv[0] + '\\n')"
    write_fake(pinned, f"import sys\n{record}\nprint('{{}}')")
    write_fake(world.bin / "vale", "raise SystemExit('the older vale on PATH ran')")
    write_draft(world)
    assert run_main("check") == 0
    assert str(pinned) in log.read_text()


@pytest.mark.parametrize("verb", ["check", "create"])
def test_pr_stops_at_the_first_missing_tool_before_reading_the_draft(
    world: World, verb: str
) -> None:
    (world.bin / "cog").unlink()
    (world.bin / "cspell").unlink()
    with pytest.raises(SystemExit) as error:
        run_main(verb)
    assert str(error.value) == "cog not found"


@pytest.mark.parametrize("verb", ["check", "create"])
def test_pr_refuses_to_run_without_scc(world: World, verb: str) -> None:
    (world.bin / "scc").unlink()
    write_draft(world)
    args = ("create", "--dry-run") if verb == "create" else ("check",)
    with pytest.raises(SystemExit, match="scc not found"):
        run_main(*args)


def test_create_reuses_the_tools_resolved_at_startup(world: World) -> None:
    gh = world.bin / "gh"
    installed_gh = gh.with_name("installed-gh")
    gh.rename(installed_gh)
    git = world.root.parent / "git_dir" / "git"
    installed_git = world.root.parent / "installed" / git.name
    installed_git.parent.mkdir()
    git.rename(installed_git)
    world.fake(
        "mise",
        cases={
            "which gh": {"rc": 0, "stdout": f"{installed_gh}\n", "stderr": ""},
            "which git": {"rc": 0, "stdout": f"{installed_git}\n", "stderr": ""},
        },
    )
    write_draft(world)
    assert run_main("create", "--dry-run") == 0
    assert [call["argv"] for call in world.calls("mise")] == [
        ["which", "git"],
        ["which", "gh"],
    ]
    installed_gh.rename(gh)
    assert pr_tools.find_tool("gh") == str(gh)


def test_create_needs_gh(world: World) -> None:
    (world.bin / "gh").unlink()
    write_draft(world)
    with pytest.raises(SystemExit) as error:
        run_main("create")
    assert str(error.value) == (
        "gh not found in .bazel_env, on PATH or through `mise which`; "
        "run `bazelisk run //:bazel_env` or `mise install`"
    )


def test_check_prints_ok(
    draft_world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    write_draft(draft_world)
    assert run_main("check") == 0
    assert capsys.readouterr().out == (
        "0 code lines, limit 400\n0 raw lines, limit 1500\nOK: the draft conforms\n"
    )


def test_check_prints_problems_with_paths(
    draft_world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    path = write_draft(draft_world, replace_once(BASE, "\nw\n", "\nw <!-- c -->\n"))
    assert run_main("check", str(path)) == 1
    assert capsys.readouterr().out == (
        f"{path}:5: HTML comment left in the description\n"
        "0 code lines, limit 400\n0 raw lines, limit 1500\n"
    )


def test_check_defaults_to_the_draft_path(
    draft_world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    del draft_world
    assert run_main("check") == 1
    out = capsys.readouterr().out
    assert out == (
        ".github/PULL_REQUEST_DRAFT.md:1: "
        "cannot read the draft: No such file or directory\n"
        "0 code lines, limit 400\n0 raw lines, limit 1500\n"
    )


def test_create_runs_gh_with_the_frontmatter(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    meta = (
        "---\nbase: dev\ndraft: true\nlabels: [bug, good first issue]\n"
        "reviewers: [tbhb, org/team]\nassignees: ['@me']\nmilestone: v1\n---\n"
    )
    world.git("update-ref", "refs/remotes/origin/dev", "HEAD")
    write_draft(world, meta + BASE)
    assert run_main("create") == 0
    _, call = world.calls("gh")
    assert call["argv"] == [
        "pr", "create", "--title", "fix: x", "--body-file", "-",
        "--base", "dev", "--draft",
        "--label", "bug", "--label", "good first issue",
        "--reviewer", "tbhb", "--reviewer", "org/team",
        "--assignee", "@me", "--milestone", "v1",
    ]  # fmt: skip
    assert (
        call["stdin"]
        == "## Why\n\nw\n\n## Behavior change\n\nb\n\n## Verification\n\nv\n"
    )
    assert call["stdin_tty"] is False
    assert capsys.readouterr().out == "https://github.com/tbhb-dev/tbhbdev/pull/1\n"


def test_create_defaults(world: World) -> None:
    write_draft(world)
    assert run_main("create") == 0
    _, call = world.calls("gh")
    assert call["argv"] == [
        "pr",
        "create",
        "--title",
        "fix: x",
        "--body-file",
        "-",
        "--base",
        "main",
    ]


@pytest.fixture
def shipped_config(tmp_path: Path, mocker: MockerFixture) -> Path:
    runs = tmp_path / "agent-runs"
    runs.mkdir()
    module = runs / "sample.cli" / "lib" / "tbhbdev" / "__init__.py"
    mocker.patch.object(tbhbdev, "__file__", new=str(module), autospec=None)
    return runs / "sample.scan.toml"


def test_create_refuses_a_public_bundle_despite_the_private_home_config(
    world: World, shipped_config: Path
) -> None:
    shipped_config.write_text('[extend]\npath = ".gitleaks.toml"\n')
    write_draft(world)

    with pytest.raises(SystemExit, match=r"sample\.scan\.toml has no rule .*canary"):
        run_main("create")

    assert world.calls("gitleaks") == []
    assert world.calls("gh") == []


def test_create_scans_under_the_private_bundle_and_calls_gh(
    world: World, shipped_config: Path
) -> None:
    shipped_config.write_text(pr_test_support.PRIVATE_CONFIG)
    write_draft(world)

    assert run_main("create") == 0

    (scan,) = world.calls("gitleaks")
    assert 'id = "tbhb-private-canary"' in str(scan["config"])
    assert "tailnet-host-1" not in str(scan["config"])
    _, create = world.calls("gh")
    assert create["argv"] == [
        "pr", "create", "--title", "fix: x", "--body-file", "-", "--base", "main",
    ]  # fmt: skip


def test_create_logs_a_secret_scan_refusal(
    world: World,
    shipped_config: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    log = tmp_path / "run.log"
    monkeypatch.setenv("TBHBDEV_RUN_LOG", str(log))
    shipped_config.write_text('[extend]\npath = ".gitleaks.toml"\n')
    write_draft(world)

    with pytest.raises(SystemExit, match="canary"):
        run_main("create")

    (line,) = log.read_text(encoding="utf-8").splitlines()
    assert line.startswith("refusal: pr create: ")
    assert "sample.scan.toml has no rule" in line


@pytest.mark.parametrize("context", ["session", "account"])
def test_agent_create_refuses_when_hooks_are_disabled(
    world: World,
    agent: dict[str, str],
    capsys: pytest.CaptureFixture[str],
    context: str,
) -> None:
    write_draft(world)
    world.git("config", "core.hooksPath", "/dev/null")
    env = agent if context == "session" else {}
    if context == "account":
        world.git("config", "user.email", AGENT_EMAIL)
    assert run_main("create", env=env) == 1
    assert world.calls("gh") == []
    assert "/dev/null/" in capsys.readouterr().err


def test_agent_create_refuses_before_contacting_github(
    world: World,
    agent: dict[str, str],
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    write_draft(world)
    source = world.root / "lib/rules/lint/preflight/preflight.py"
    source.parent.mkdir(parents=True)
    source.touch()
    world.git("add", str(source))
    world.git("commit", "-qm", "Add preflight")
    sha = world.git("rev-parse", "HEAD").strip()
    mocker.patch.object(pr_command.preflight_gate, "REFUSE", new=True, autospec=None)

    assert run_main("create", env=agent) == 1
    assert world.calls("gh") == world.calls("gh.repo") == []
    assert capsys.readouterr().err == (
        f"push-gate: refused {sha}: no preflight result for {sha}: "
        "stages without a pass: affected-tests gazelle prose lint-baselines; "
        "CI is the full check\n"
    )


def test_create_refusals_go_to_the_run_log(
    world: World,
    agent: dict[str, str],
    mocker: MockerFixture,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    log = tmp_path / "run.log"
    monkeypatch.setenv("TBHBDEV_RUN_LOG", str(log))
    write_draft(world, "## Why\n\nw\n")
    assert run_main("create", env=agent) == 1
    source = world.root / "lib/rules/lint/preflight/preflight.py"
    source.parent.mkdir(parents=True)
    source.touch()
    world.git("add", str(source))
    world.git("commit", "-qm", "Add preflight")
    sha = world.git("rev-parse", "HEAD").strip()
    mocker.patch.object(pr_command.preflight_gate, "REFUSE", new=True, autospec=None)
    write_draft(world)
    assert run_main("create", env=agent) == 1

    lines = log.read_text(encoding="utf-8").splitlines()
    draft, gate = (line for line in lines if line.startswith("refusal: "))
    assert draft.startswith("refusal: pr create: ")
    assert ":1: the first line" in draft
    assert gate.startswith(f"refusal: pr create: no preflight result for {sha}")


@pytest.mark.parametrize("ending", ["", "\n", "\n\n"])
def test_create_passes_gh_errors_through(
    world: World, capsys: pytest.CaptureFixture[str], ending: str
) -> None:
    message = "aborted: you must first push the current branch to a remote" + ending
    world.fake("gh", rc=1, stderr=message)
    write_draft(world)
    assert run_main("create") == 1
    captured = capsys.readouterr()
    assert captured.err == message.rstrip("\n") + "\n"
    assert captured.out == ""
    assert len(world.calls("gh")) == 2
    assert world.git("status", "--porcelain", "--ignored").count("push") == 0


def test_create_stops_on_problems(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    write_draft(world, "## Why\n\nw\n")
    assert run_main("create") == 1
    assert world.calls("gh") == []
    assert ":1: the first line" in capsys.readouterr().out


def built(value: str) -> str:
    """The value as the body shows it for a build session."""
    return replace_trailer_fields(value, {"part": "build"})


def test_dry_run_prints_argv_and_body(
    world: World, capsys: pytest.CaptureFixture[str], agent: dict[str, str]
) -> None:
    write_draft(world, "---\nlabels: [bug]\n---\n" + BASE)
    assert run_main("create", "--dry-run", env=agent) == 0
    out = capsys.readouterr().out
    assert out == (
        "gh pr create --title 'fix: x' --body-file - --base main --label bug\n\n"
        "## Why\n\nw\n\n## Behavior change\n\nb\n\n## Verification\n\nv\n\n"
        f"{OPENER}\nAssisted-by: {built(POSTING)}\n"
    )
    assert not ledgers(world).exists()


@pytest.mark.parametrize("flag", [(), ("--issue", "Owner/repo.name#42")])
def test_create_appends_issue_after_attribution(
    world: World,
    capsys: pytest.CaptureFixture[str],
    agent: dict[str, str],
    flag: tuple[str, ...],
) -> None:
    write_draft(world)
    env = {**agent, "TBHBDEV_ISSUE": "other/repo#7"}
    assert run_main("create", "--dry-run", *flag, env=env) == 0
    issue = "Owner/repo.name#42" if flag else "other/repo#7"
    assert capsys.readouterr().out.endswith(
        f"{OPENER}\nAssisted-by: {built(POSTING)}\nIssue: {issue}\n"
    )


def test_create_writes_a_trailer_paragraph_without_attribution(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    write_draft(world)
    assert run_main("create", "--dry-run", "--issue", "owner/repo#42") == 0
    assert capsys.readouterr().out.endswith(
        "## Verification\n\nv\n\nIssue: owner/repo#42\n"
    )


@pytest.mark.parametrize(
    ("flag", "env"),
    [
        (("--issue", "#42"), {"TBHBDEV_ISSUE": "owner/repo#42"}),
        ((), {"TBHBDEV_ISSUE": "owner/repo#0"}),
        (("--issue", "owner/..#42"), {}),
        (("--issue", "owner/repo#42\nInjected: true"), {}),
    ],
)
def test_create_rejects_invalid_issue(
    world: World,
    capsys: pytest.CaptureFixture[str],
    flag: tuple[str, ...],
    env: dict[str, str],
) -> None:
    write_draft(world)
    assert run_main("create", *flag, env=env) == 1
    assert "--issue or TBHBDEV_ISSUE must be OWNER/REPO#N" in capsys.readouterr().err
    assert world.calls("gh") == []


@pytest.mark.parametrize("verb", ["check", "create"])
@pytest.mark.parametrize(
    "closing",
    [
        "fIXes #42",
        "RESOLVED: Owner/repo.name#7",
        "Closes https://github.com/a/b/issues/1",
    ],
)
def test_pr_reports_the_closing_reference_line(
    world: World, capsys: pytest.CaptureFixture[str], verb: str, closing: str
) -> None:
    path = write_draft(
        world, "---\nbase: main\n---\n" + replace_once(BASE, "\nw\n", f"\n{closing}\n")
    )
    assert run_main(verb, str(path)) == 1
    assert (
        f"{path}:8: GitHub closing references are forbidden" in capsys.readouterr().out
    )
    assert world.calls("gh") == []


def test_edit(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    write_draft(
        world, "---\nlabels: [bug, docs]\ndraft: true\nbase: main\n---\n" + BASE
    )
    assert run_main("edit", str(DRAFT), "--pr", "7") == 0
    _, _, call = world.calls("gh")
    assert call["argv"] == [
        "pr", "edit", "7", "--title", "fix: x", "--body-file", "-",
        "--add-label", "bug", "--add-label", "docs",
    ]  # fmt: skip
    assert (
        call["stdin"]
        == "## Why\n\nw\n\n## Behavior change\n\nb\n\n## Verification\n\nv\n"
    )
    assert capsys.readouterr().out == "https://github.com/tbhb-dev/tbhbdev/pull/1\n"


def test_edit_without_labels_and_with_agent(
    world: World, agent: dict[str, str]
) -> None:
    write_draft(world)
    assert run_main("edit", str(DRAFT), "--pr", "7", env=agent) == 0
    _, _, call = world.calls("gh")
    assert call["argv"] == ["pr", "edit", "7", "--title", "fix: x", "--body-file", "-"]
    assert str(call["stdin"]).endswith(f"v\n\nAssisted-by: {built(POSTING)}\n")


def test_edit_adds_the_issue_before_the_trailer_paragraph(
    world: World, agent: dict[str, str]
) -> None:
    write_draft(world)
    assert run_main("edit", str(DRAFT), "--pr", "7", "--issue", "o/r#5", env=agent) == 0
    _, _, call = world.calls("gh")
    assert call["stdin"] == (
        "## Why\n\nw\n\n## Behavior change\n\nb\n\n## Verification\n\nv\n\n"
        f"Issue: o/r#5\n\nAssisted-by: {built(POSTING)}\n"
    )


@pytest.mark.parametrize("note_in_draft", [False, True])
def test_edit_places_the_issue_after_the_preserved_note(
    world: World, agent: dict[str, str], note_in_draft: bool
) -> None:
    note = "Issue note `example.md`"
    answer = pr_test_support.view_case(
        pr_test_support.pr_page(pr_test_support.TARGET), f"## Why\n\nw\n\n{note}\n"
    )
    world.fake("gh", cases={"pr view": answer})
    write_draft(world, f"{BASE}\n{note}\n" if note_in_draft else BASE)
    assert run_main("edit", str(DRAFT), "--pr", "7", "--issue", "o/r#5", env=agent) == 0
    _, _, call = world.calls("gh")
    body = str(call["stdin"])
    assert body.endswith(
        f"v\n\n{note}\n\nIssue: o/r#5\n\nAssisted-by: {built(POSTING)}\n"
    )
    assert body.count(note) == 1


@pytest.mark.parametrize("separator", [" ", "\t", ""])
def test_edit_keeps_one_issue_line_with_the_new_value(
    world: World, separator: str
) -> None:
    write_draft(world, "---\nbase: main\n---\n" + BASE + f"\nIssue:{separator}o/r#1\n")
    edit = ("edit", str(DRAFT), "--pr", "7", "--issue")
    assert run_main(*edit, "o/r#2") == 0
    _, _, call = world.calls("gh")
    assert str(call["stdin"]).endswith("v\n\nIssue: o/r#2\n")
    answer = pr_test_support.view_case(
        pr_test_support.pr_page(pr_test_support.TARGET), call["stdin"]
    )
    world.fake("gh", cases={"pr view": answer})
    assert run_main(*edit, "o/r#3") == 0
    body = str(world.calls("gh")[-1]["stdin"])
    assert [line for line in body.splitlines() if line.startswith("Issue:")] == [
        "Issue: o/r#3"
    ]


@pytest.mark.parametrize("separator", [" ", "\t", ""])
def test_edit_keeps_the_live_issue_line_without_the_flag(
    world: World, separator: str
) -> None:
    live = f"## Why\n\nw\n\nIssue:{separator}o/r#9\n\nAssisted-by: x\n"
    answer = pr_test_support.view_case(
        pr_test_support.pr_page(pr_test_support.TARGET), live
    )
    world.fake("gh", cases={"pr view": answer})
    write_draft(world)
    assert run_main("edit", str(DRAFT), "--pr", "7") == 0
    call = world.calls("gh")[-1]
    assert str(call["stdin"]).endswith("v\n\nIssue: o/r#9\n")
    assert str(call["stdin"]).count("Issue:") == 1


@pytest.mark.parametrize("issue", ["#42", "owner/repo#0", "owner/repo#4\nX: y"])
def test_edit_rejects_invalid_issue_before_any_write(
    world: World, capsys: pytest.CaptureFixture[str], issue: str
) -> None:
    write_draft(world)
    assert run_main("edit", str(DRAFT), "--pr", "7", "--issue", issue) == 1
    assert "--issue must be OWNER/REPO#N" in capsys.readouterr().err
    assert world.calls("gh") == []


def test_edit_requires_a_draft(world: World) -> None:
    write_draft(world)
    with pytest.raises(SystemExit) as info:
        run_main("edit", "--pr", "7")
    assert info.value.code == 2


def test_edit_requires_a_pr_number(world: World) -> None:
    del world
    with pytest.raises(SystemExit) as info:
        run_main("edit", str(DRAFT))
    assert info.value.code == 2


def test_a_command_is_required() -> None:
    with pytest.raises(SystemExit) as info:
        run_main()
    assert info.value.code == 2


def test_main_defaults_to_the_process_environment(
    world: World, monkeypatch: pytest.MonkeyPatch, agent: dict[str, str]
) -> None:
    write_draft(world)
    for key, val in agent.items():
        monkeypatch.setenv(key, val)
    assert pr_command.main(["create", "--dry-run"]) == 0
    assert pr_command.main(["check"]) == 0


def test_runs_as_tbhbdev_pr(world: World) -> None:
    write_draft(world)
    (world.bin / "bazelisk").unlink()
    world.fake("bash", rc=1, stderr="missing counter")
    bare = world.root.parent / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    world.git("push", "-q", str(bare), "HEAD:refs/heads/main")
    env = {
        **os.environ,
        "PYTHONPATH": pythonpath(SRC),
        # The fetch of the base branch reaches this local repository.
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": f"url.{bare}.insteadOf",
        "GIT_CONFIG_VALUE_0": ORIGIN,
    }
    env.pop("MUTANT_UNDER_TEST", None)
    done = subprocess.run(
        [sys.executable, "-m", "tbhbdev", "pr", "check"],
        cwd=world.root,
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert (done.returncode, done.stderr) == (
        1,
        "size count unavailable: missing counter\n",
    )


def test_help_describes_the_script(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        run_main("--help")
    assert "\n\nCheck a PR draft and open the PR.\n\n" in capsys.readouterr().out


@pytest.mark.parametrize("command", ["edit"])
def test_pr_number_must_be_an_integer(command: str) -> None:
    with pytest.raises(SystemExit) as info:
        run_main(command, str(DRAFT), "--pr", "seven")
    assert info.value.code == 2


def test_pr_help_lists_rebase_and_close(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as info:
        run_main("--help")
    assert info.value.code == 0
    out = capsys.readouterr().out
    assert "ready,rebase,rerun" in out
    assert "close N --reason TEXT: close a pull request" in out


def test_help_uses_the_program_name(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        pr_command.main(["--help"], {}, prog="tbhbdev pr")
    assert capsys.readouterr().out.startswith("usage: tbhbdev pr ")


def test_help_lists_close(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        pr_command.main(["--help"], {}, prog="tbhbdev pr")
    assert "close N --reason TEXT: close a pull request" in capsys.readouterr().out


@pytest.mark.parametrize(
    "case",
    [
        ((0, "agent/prepare-EXAMPLEHOST01"), b"", "branch name contains a host name"),
        ((0, ""), b"", "cannot read the current branch"),
        ((128, ""), b"", "cannot read the current branch"),
        (
            (0, "agent/topic"),
            b'[agent]\nhost = "invalid"\n',
            "cannot read known host names",
        ),
        ((0, "agent/topic"), b"\xff", "cannot read known host names"),
    ],
)
def test_create_checks_the_branch_for_host_names(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
    case: tuple[tuple[int, str], bytes, str],
) -> None:
    git_result, config_bytes, message = case
    mocker.patch.object(
        socket, "gethostname", autospec=True, return_value="examplehost01.example.test"
    )
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    config = userconfig.path()
    config.parent.mkdir()
    config.write_bytes(config_bytes)
    mocker.patch.object(
        pr_command, "require_git_hooks", autospec=True, return_value=True
    )
    mocker.patch.object(support_tools, "find_tools", autospec=True, return_value={})
    git = mocker.patch.object(pr_tools, "git", autospec=True, return_value=git_result)
    read_checked = mocker.patch.object(pr_draft_io, "read_checked", autospec=True)

    assert pr_command.main(["create"], env={}) == 1
    assert capsys.readouterr().err == f"tbhbdev pr: {message}\n"
    git.assert_called_once_with("branch", "--show-current")
    read_checked.assert_not_called()


def post_text_stub(action: str, text: str) -> None:
    """Stand in for the posted action and its text."""
    raise NotImplementedError(action, text)


@pytest.mark.usefixtures("isolated_home", "pr_checkout")
@pytest.mark.parametrize("verb", ["create", "edit"])
def test_pr_keeps_earliest_start(verb: str, mocker: MockerFixture) -> None:
    early = "LLM harness=codex;model=openai:m;started_at=2026-11-14T00:02:41Z"
    late = early.replace("00:02:41", "00:09:00")
    other = late.replace("openai:m", "openai:other")
    messages = [
        f"one\n\nGenerated-by: {late}\nAssisted-by: {other}",
        f"two\n\nAssisted-by: {early}",
    ]
    if verb == "create":
        for message in messages:
            assert git("commit", "--allow-empty", "-qm", message)[0] == 0

    remote = PR_ORIGIN.removeprefix("git@").removesuffix(".git").replace(":", "/")
    pages = [[{"commit": {"message": message}}] for message in messages]
    actual_run = pr_tools.run
    posted = mocker.create_autospec(post_text_stub)

    def run(
        argv: Sequence[str], *, cwd: Path | None = None, stdin: str = ""
    ) -> CompletedProcess[str]:
        if argv[0] != "gh":
            return actual_run(argv, cwd=cwd, stdin=stdin)
        match list(argv[1:3]):
            case ["pr", "view"] if verb == "create":
                return CompletedProcess(argv, 1, "", "No Pull Requests Found")
            case ["pr", "view"]:
                return CompletedProcess(
                    argv, 0, json.dumps({"url": f"https://{remote}/pull/40"}), ""
                )
            case ["api", _]:
                return CompletedProcess(argv, 0, json.dumps(pages), "")
            case ["pr", action]:
                posted(action, stdin)
            case _:
                pass
        return CompletedProcess(argv, 0, "{}", "")

    draft = pr_draft.Checked(
        [], "fix: x", ["# fix: x", "", "Example."], {"base": "main"}
    )
    mocker.patch.object(pr_draft_io, "read_checked", autospec=True, return_value=draft)
    mocker.patch.object(pr_sizing, "check_size", autospec=True)
    mocker.patch.object(pr_publish, "post_text", autospec=True)
    mocker.patch.object(support_tools, "find_tools", autospec=True, return_value={})
    mocker.patch.object(pr_tools, "find_tool", autospec=True, side_effect=str)
    mocker.patch.object(pr_tools, "run", autospec=True, side_effect=run)
    args = ["create"] if verb == "create" else ["edit", str(DRAFT), "--pr", "40"]
    assert pr_command.main(args, env={}) == 0
    posted.assert_called_once_with(
        verb,
        f"Example.\n\nGenerated-by: {built(early)}\nAssisted-by: {built(other)}\n",
    )


@pytest.mark.parametrize("rc", [0, 3])
def test_reopen_reopens_the_closed_pull_request(
    world: World, capsys: pytest.CaptureFixture[str], rc: int
) -> None:
    world.fake("gh", rc=rc, stdout="out\n", stderr="err\n")
    assert run_main("reopen", "45") == rc
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("out\n", "err\n")
    calls = world.calls("gh")
    assert [call["argv"] for call in calls] == [["pr", "reopen", "45"]]
    assert all(call["stdin"] == "" for call in calls)


@pytest.mark.parametrize("rc", [0, 3])
def test_update_branch_updates_the_branch_through_gh(
    world: World, capsys: pytest.CaptureFixture[str], rc: int
) -> None:
    world.fake("gh", rc=rc, stdout="out\n", stderr="err\n")
    assert run_main("update-branch", "45") == rc
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("out\n", "err\n")
    calls = world.calls("gh")
    assert [call["argv"] for call in calls] == [["pr", "update-branch", "45"]]
    assert all(call["stdin"] == "" for call in calls)


def test_help_lists_the_reopen_command(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        run_main("--help")
    assert "reopen" in capsys.readouterr().out
