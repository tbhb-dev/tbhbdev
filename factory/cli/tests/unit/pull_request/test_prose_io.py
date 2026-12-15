# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for pull request prose."""

import json
import os
import shutil
import subprocess
from typing import TYPE_CHECKING, cast

import pytest
from unit.content.test_issues import RecordingClient
from unit.content.test_issues import scans as issue_scans
from unit.pull_request.test_close import ENV, root, trailer_line
from unit.pull_request.test_close import gh as close_gh

from tbhbdev.content import issues as cw
from tbhbdev.pull_request import body as pr_body
from tbhbdev.pull_request import close, opened
from tbhbdev.pull_request import draft_io as pr_draft_io
from tbhbdev.pull_request import prose as pr_prose
from tbhbdev.support import vale
from tbhbdev.testing.builders.pr_draft_samples import BASE, replace_once
from tbhbdev.testing.fixtures import pr_test_support
from tbhbdev.testing.fixtures.fake_tool import (
    write_fake,
)
from tbhbdev.testing.fixtures.pr_test_support import (
    FIXTURE,
    WORKSPACE,
    World,
    copy_pr_baseline,
)

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture, MockType
    from unit.pull_request.test_close import Gh


draft_world = pr_test_support.draft_world
gh = close_gh
scans = issue_scans
host_names = pr_test_support.host_names
world = pr_test_support.world


def test_title_goes_to_cog_on_stdin(draft_world: World) -> None:
    assert pr_prose.title_problems("feat: x") == []
    call = draft_world.calls("cog")[0]
    assert call["argv"] == ["verify", "--file", "-"]
    assert call["stdin"] == "feat: x"
    assert call["cwd"] == str(draft_world.root.resolve())


MISSING = (
    "title is not a Conventional Commit header (cog verify): Error: Missing commit type"
)


def test_title_cog_failure_is_reported(draft_world: World) -> None:
    draft_world.fake("cog", rc=1, stderr="Error: Missing\n\n  commit type\n")
    assert pr_prose.title_problems("Add thing") == [MISSING]


@pytest.mark.usefixtures("draft_world")
def test_title_length() -> None:
    assert pr_prose.MAX_TITLE == 64
    assert pr_prose.title_problems("feat: " + "x" * 58) == []
    assert pr_prose.title_problems("feat: " + "x" * 59) == [
        "title is 65 characters; the limit is 64"
    ]


def test_title_problem_lands_on_the_title_line(draft_world: World) -> None:
    draft_world.fake("cog", rc=1, stderr="bad")
    found = pr_draft_io.check_text("---\nbase: main\n---\n\n" + BASE).problems
    assert found == [(5, "title is not a Conventional Commit header (cog verify): bad")]


@pytest.mark.skipif(shutil.which("cog") is None, reason="cog is not installed")
@pytest.mark.parametrize(
    ("title", "ok"),
    [
        ("feat(cli)!: add x", True),
        ("fix: y", True),
        ("Add thing", False),
        ("wip: x", False),
    ],
)
def test_real_cog(
    title: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, ok: bool
) -> None:
    for name in [key for key in os.environ if key.startswith("GIT_")]:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "runtime"))
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Example"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "config", "user.email", "example@example.test"],
        cwd=tmp_path,
        check=True,
    )
    monkeypatch.chdir(tmp_path)
    assert (pr_prose.title_problems(title) == []) is ok


def lint_checked(world: World, text: str) -> list[pr_body.Problem]:
    del world
    return pr_draft_io.check_text(text).problems


def test_lint_runs_each_tool_in_a_mirrored_tree(draft_world: World) -> None:
    text = "---\nbase: main\n---\n\n" + BASE
    assert lint_checked(draft_world, text) == []
    rendered = text.split("---\n\n", 1)[1]
    for name, argv in (
        ("vale", ["--output=JSON", ".github/PULL_REQUEST_DRAFT.md"]),
        (
            "cspell",
            [
                "--config",
                ".cspell.jsonc",
                "--no-summary",
                "--no-progress",
                ".github/PULL_REQUEST_DRAFT.md",
            ],
        ),
        ("rumdl", ["check", ".github/PULL_REQUEST_DRAFT.md"]),
    ):
        (call,) = draft_world.calls(name)
        assert call["argv"] == argv
        assert call["draft"] == rendered
        assert call["stdin"] == ""
        assert call["links"] == {
            config: str(draft_world.root / config) for config in pr_prose.CONFIGS
        }
        assert call["cwd"] != str(draft_world.root)


def test_lint_maps_lines_back_to_the_draft(draft_world: World) -> None:
    draft_world.fake(
        "vale",
        rc=1,
        stdout=json.dumps(
            {
                "f": [
                    {"Check": "Google.We", "Message": "no we", "Line": 3},
                    {
                        "Check": "project.HeadingTitleCase",
                        "Message": "Title",
                        "Line": 1,
                    },
                    {
                        "Check": "project.HeadingTitleCase",
                        "Message": "Title",
                        "Line": 7,
                    },
                ]
            }
        ),
    )
    draft_world.fake(
        "cspell",
        rc=1,
        stdout=".github/PULL_REQUEST_DRAFT.md:5:2 - Unknown word (zzz)\n",
    )
    draft_world.fake(
        "rumdl",
        rc=1,
        stdout=(
            ".github/PULL_REQUEST_DRAFT.md:9:1: [MD022] spacing [*]\n\n"
            "Issues: Found 1 issue\n"
        ),
    )
    found = lint_checked(draft_world, "---\nbase: main\n---\n\n" + BASE)
    assert found == [
        (7, "vale Google.We: no we"),
        (9, "cspell: Unknown word (zzz)"),
        (11, "vale project.HeadingTitleCase: Title"),
        (13, "rumdl: [MD022] spacing [*]"),
    ]


@pytest.mark.parametrize(
    ("rc", "stdout", "stderr"),
    [
        (2, "", "Configuration Error: bad"),
        (1, "{}", ""),
        (3, "", "killed"),
    ],
)
def test_lint_tool_failure_is_a_problem(
    draft_world: World, rc: int, stdout: str, stderr: str
) -> None:
    draft_world.fake("vale", rc=rc, stdout=stdout, stderr=stderr)
    found = lint_checked(draft_world, BASE)
    message = stderr or stdout
    assert found == [(1, f"vale failed (exit {rc}): {message}")]


def test_lint_failure_message_prefers_stderr(draft_world: World) -> None:
    draft_world.fake("cspell", rc=2, stdout="out", stderr="err  text")
    assert lint_checked(draft_world, BASE) == [(1, "cspell failed (exit 2): err text")]


@pytest.mark.parametrize("rc", [0, 1])
def test_lint_refuses_invalid_vale_json_on_success(draft_world: World, rc: int) -> None:
    draft_world.fake("vale", rc=rc, stdout="{")
    assert lint_checked(draft_world, BASE) == [
        (1, f"vale failed (exit {rc}): invalid JSON")
    ]


def test_lint_failure_with_findings_reports_the_failure_only(
    draft_world: World,
) -> None:
    draft_world.fake("rumdl", rc=2, stdout="a.md:3:1: [MD001] x\n", stderr="boom")
    assert lint_checked(draft_world, BASE) == [(1, "rumdl failed (exit 2): boom")]


def test_lint_needs_every_tool_and_config(draft_world: World) -> None:
    (draft_world.bin / "rumdl").unlink()
    with pytest.raises(SystemExit, match="rumdl not found"):
        lint_checked(draft_world, BASE)
    draft_world.fake("rumdl")
    (draft_world.root / ".rumdl.toml").unlink()
    with pytest.raises(SystemExit, match=r"missing lint config \.rumdl\.toml in "):
        lint_checked(draft_world, BASE)


VALE_INI = """StylesPath = .vale
Packages = https://example.com/Google.zip, \\
  https://example.com/write-good.zip

[*.md]
BasedOnStyles = Vale, Google,  write-good, project

[tmp/**]
BasedOnStyles =

[*.txt]
BasedOnStyles = Google, extra
"""


def styled(world: World, *present: str) -> None:
    """A .vale.ini naming four styles, with only ``present`` synced."""
    (world.root / "MODULE.bazel").touch()
    (world.root / ".vale.ini").write_text(VALE_INI)
    (world.root / ".vale").unlink()
    for name in present:
        (world.root / ".vale" / name).mkdir(parents=True)


SYNCED = '("Google", "write-good", "extra")'
SYNCS = """import os, sys
open(os.path.join(os.path.dirname(__file__), "bazelisk.log"), "a").write(
    " ".join(sys.argv[1:]) + "|" + os.getcwd() + "\\n"
)
if sys.argv[1:] == ["query", "//:vale_sync"]:
    print("//:vale_sync")
    sys.exit(0)
for name in SYNCED:
    os.makedirs(os.path.join(".vale", name), exist_ok=True)
"""


def test_vale_styles_names_each_style_once(draft_world: World) -> None:
    styled(draft_world)
    assert vale.vale_styles(draft_world.root) == [
        "Google",
        "extra",
        "project",
        "write-good",
    ]


def test_vale_styles_split_at_the_first_equals(draft_world: World) -> None:
    # Vale's ini parser splits a key from its value at the first "=".
    (draft_world.root / ".vale.ini").write_text("BasedOnStyles = odd=name\n")
    assert vale.vale_styles(draft_world.root) == ["odd=name"]


def test_synced_styles_need_no_sync(draft_world: World) -> None:
    styled(draft_world, "Google", "extra", "project", "write-good")
    assert lint_checked(draft_world, BASE) == []
    assert not (draft_world.bin / "bazelisk.log").exists()
    assert len(draft_world.calls("vale")) == 1


def test_missing_styles_sync_once_then_lint(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    styled(world, "project")
    write_fake(world.bin / "bazelisk", SYNCS.replace("SYNCED", SYNCED))
    (world.root / "sub").mkdir()
    monkeypatch.chdir(world.root / "sub")  # the sync runs at the top, not here
    assert lint_checked(world, BASE) == []
    log = (world.bin / "bazelisk.log").read_text().splitlines()
    assert log == [
        f"query //:vale_sync|{world.root.resolve()}",
        f"run //:vale_sync|{world.root.resolve()}",
    ]
    assert len(world.calls("vale")) == 1


@pytest.mark.parametrize(
    ("rc", "stdout"), [(0, ""), (0, "//:vale_sync_other\n"), (7, "//:vale_sync\n")]
)
def test_missing_sync_target_is_one_problem(
    draft_world: World, rc: int, stdout: str
) -> None:
    styled(draft_world, "project", "extra")
    draft_world.fake("bazelisk", rc=rc, stdout=stdout)
    assert lint_checked(draft_world, BASE) == [
        (
            1,
            (
                "vale: vale styles missing from .vale/: Google, write-good; "
                "missing Bazel target //:vale_sync"
            ),
        )
    ]
    (call,) = draft_world.calls("bazelisk")
    assert call["argv"] == ["query", "//:vale_sync"]
    assert call["cwd"] == str(draft_world.root.resolve())
    assert draft_world.calls("vale") == []
    assert len(draft_world.calls("cspell")) == 1


@pytest.mark.parametrize(
    ("stdout", "stderr", "why"),
    [("out", "no  such target", "no such target"), ("out  text", "", "out text")],
)
def test_failed_sync_is_one_problem(
    draft_world: World, stdout: str, stderr: str, why: str
) -> None:
    styled(draft_world, "project", "extra")
    draft_world.fake(
        "bazelisk",
        rc=3,
        stdout=stdout,
        stderr=stderr,
        cases={"query": {"rc": 0, "stdout": "//:vale_sync\n", "stderr": ""}},
    )
    found = lint_checked(draft_world, BASE)
    assert found == [
        (
            1,
            (
                "vale: vale styles missing from .vale/: Google, write-good; "
                f"`bazelisk run //:vale_sync` exited 3: {why}"
            ),
        )
    ]
    query, call = draft_world.calls("bazelisk")
    assert query["argv"] == ["query", "//:vale_sync"]
    assert call["argv"] == ["run", "//:vale_sync"]
    assert draft_world.calls("vale") == []
    assert len(draft_world.calls("cspell")) == 1


def test_sync_that_leaves_styles_missing_is_a_problem(draft_world: World) -> None:
    styled(draft_world, "project")
    # Exit 0, but it only syncs Google.
    write_fake(draft_world.bin / "bazelisk", SYNCS.replace("SYNCED", '("Google",)'))
    found = lint_checked(draft_world, BASE)
    assert found == [
        (
            1,
            (
                "vale: vale styles missing from .vale/: extra, write-good; "
                "`bazelisk run //:vale_sync` exited 0: "
            ),
        )
    ]


def test_missing_bazelisk_stops_the_check(draft_world: World) -> None:
    styled(draft_world, "project")
    (draft_world.bin / "bazelisk").unlink()
    with pytest.raises(SystemExit, match="bazelisk not found"):
        lint_checked(draft_world, BASE)


def real_lint_ready() -> bool:
    names = ("vale", "cspell", "rumdl", "cog")
    configs = all((WORKSPACE / name).exists() for name in pr_prose.CONFIGS)
    styles = (WORKSPACE / ".vale" / "Google").is_dir()
    return configs and styles and all(shutil.which(name) for name in names)


@pytest.mark.skipif(
    not real_lint_ready(), reason="linters or their configs are missing"
)
class TestRealLinters:
    @pytest.fixture(autouse=True)
    def _real_root(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        root = tmp_path / "lint-repo"
        root.mkdir()
        for name in [key for key in os.environ if key.startswith("GIT_")]:
            monkeypatch.delenv(name, raising=False)
        for variable in (
            "XDG_CONFIG_HOME",
            "XDG_STATE_HOME",
            "XDG_DATA_HOME",
            "XDG_CACHE_HOME",
            "XDG_RUNTIME_DIR",
        ):
            monkeypatch.setenv(variable, str(tmp_path / variable.lower()))
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        subprocess.run(["git", "config", "user.name", "Example"], cwd=root, check=True)
        subprocess.run(
            ["git", "config", "user.email", "example@example.test"],
            cwd=root,
            check=True,
        )
        for name in pr_prose.CONFIGS:
            source = WORKSPACE / name
            target = root / name
            if source.is_dir():
                shutil.copytree(source, target)
            else:
                shutil.copy(source, target)
        copy_pr_baseline(root)
        monkeypatch.chdir(root)

    def test_fixture_passes(self) -> None:
        # The title is a lowercase Conventional Commit header, which the
        # sentence-case rule would flag if it were not filtered.
        assert pr_draft_io.check_text(FIXTURE.read_text()).problems == []

    def test_findings_map_to_draft_lines(self) -> None:
        # cspell:ignore recieve
        text = FIXTURE.read_text()
        text = replace_once(text, "Running `tool stamp`", "Running tool recieve")
        text = replace_once(text, "## Why\n\n", "## Why\n")
        found = pr_draft_io.check_text(text).problems
        assert any(line == 15 and "recieve" in why for line, why in found)
        assert any(line == 14 and "rumdl" in why for line, why in found)


def test_cog_runs_in_the_worktree_top_from_a_subdirectory(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    (world.root / "sub").mkdir()
    monkeypatch.chdir(world.root / "sub")
    assert pr_prose.title_problems("fix: x") == []
    assert world.calls("cog")[-1]["cwd"] == str(world.root.resolve())


def test_rumdl_line_length_is_off_for_drafts() -> None:
    assert (
        "MD013"
        in (WORKSPACE / ".rumdl.toml").read_text().split("disable")[1].split("]")[0]
    )


@pytest.mark.skipif(shutil.which("vale") is None, reason="vale is not installed")
def test_a_bot_close_note_passes_vales_terms_check(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    vocab = tmp_path / ".vale/config/vocabularies/project"
    vocab.mkdir(parents=True)
    (vocab / "accept.txt").write_text("Renovate\n")
    (tmp_path / ".vale.ini").write_text(
        "StylesPath = .vale\nVocab = project\nIgnoredScopes = code, tt\n"
        "[*.md]\nBasedOnStyles = Vale\nVale.Spelling = NO\n"
    )
    mocker.patch.object(pr_prose.pr_tools, "root", autospec=True, return_value=tmp_path)
    mocker.patch.object(
        pr_prose.pr_tools, "find_tool", autospec=True, return_value="vale"
    )
    mocker.patch.object(close, "agent_author", autospec=True, return_value=None)
    data = {"author": {"is_bot": True, "login": "tbhb-dev-renovate[bot]"}}
    note = close.opener_note(data, ENV)

    assert (
        pr_prose.lint(
            f"{note}Conflicts with main.".splitlines(),
            1,
            path=close.CLOSE_COMMENT_PATH,
            vale_only=True,
            drop=frozenset(),
        )
        == []
    )


def test_a_failing_close_returns_gh_exit_code(gh: Gh) -> None:
    opened.record_opened(root(), ["tbhb-dev/tbhbdev#7"])
    gh.close_rc = 4
    assert close.main(["pr", "close", "7", "--reason", "r"], env=ENV) == 4


def test_check_outgoing_scans_and_refuses(scans: list[tuple[str, str]]) -> None:
    client = RecordingClient()
    cw.check_outgoing(client, "Fine", "close comment", "example/demo")
    with pytest.raises(cw.Refused):
        cw.check_outgoing(client, "refuse", "close comment", "example/demo")
    assert scans == [("Fine", "close comment"), ("refuse", "close comment")]
    assert client.calls == []


def outgoing_check() -> MockType:
    """Return the check the gh fixture put in place of the content guard."""
    return cast("MockType", close.content.check_outgoing)


def vale_lint() -> MockType:
    """Return the lint the gh fixture put in place of the prose check."""
    return cast("MockType", pr_prose.lint)


REPO = "example/demo"
TRAILER = "Closed-by: worker/example"


@pytest.fixture
def destination(tmp_path: Path, mocker: MockerFixture) -> MockType:
    tool = shutil.which("gitleaks")
    assert tool is not None
    (tmp_path / ".gitleaks.toml").write_text("[extend]\nuseDefault = true\n")
    config = tmp_path / "private.toml"
    config.write_text(
        '[extend]\npath = ".gitleaks.toml"\n'
        '[[rules]]\nid = "tbhb-private-canary"\nregex = "test-canary"\n'
        '[[rules]]\nid = "tailnet-host"\nregex = "test-release-note-only"\n'
    )
    mocker.patch.object(
        close.content.secret_scan, "private_config", autospec=True, return_value=config
    )
    mocker.patch.object(
        close.pr_publish.pr_tools, "root", autospec=True, return_value=tmp_path
    )
    mocker.patch.object(
        close.pr_publish.pr_tools, "find_tool", autospec=True, return_value=tool
    )
    mocker.patch.object(
        close.content, "git", autospec=True, return_value=(0, str(tmp_path))
    )
    mocker.patch.object(close.content, "resolve", autospec=True, return_value=tool)
    client = mocker.create_autospec(close.content.Client, instance=True)
    client.rest.return_value = {"full_name": REPO, "visibility": "public"}
    mocker.patch.object(
        close.content, "resolve_client", autospec=True, return_value=client
    )
    return client


def test_close_comment_refuses_a_secret_before_any_request(
    destination: MockType, mocker: MockerFixture
) -> None:
    token = "ghp_" + "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5"
    lint = mocker.patch.object(close.pr_prose, "lint", autospec=True)

    with pytest.raises(SystemExit, match="rule github-pat on line 1") as error:
        close.close_comment(token, "", TRAILER, REPO)

    assert token not in str(error.value)
    lint.assert_not_called()
    assert destination.mock_calls == []


def test_close_comment_refuses_a_vale_error_before_any_request(
    destination: MockType, mocker: MockerFixture
) -> None:
    lint = mocker.patch.object(
        close.pr_prose,
        "lint",
        autospec=True,
        return_value=[(1, "vale ai-tells.Phrase: avoid this")],
    )

    with pytest.raises(SystemExit, match=r"line 1: vale ai-tells\.Phrase"):
        close.close_comment("Done.", "", TRAILER, REPO)

    assert lint.call_args.kwargs["vale_only"] is True
    assert destination.mock_calls == []


def test_close_comment_applies_public_scan_rules_after_lookup(
    destination: MockType, mocker: MockerFixture
) -> None:
    problems: list[tuple[int, str]] = []
    lint = mocker.patch.object(
        close.pr_prose, "lint", autospec=True, return_value=problems
    )

    with pytest.raises(SystemExit, match="rule tailnet-host on line 1"):
        close.close_comment("test-release-note-only", "", TRAILER, REPO)

    lint.assert_called_once()
    assert [(call[0], call.args) for call in destination.mock_calls] == [
        ("rest", ("GET", f"/repos/{REPO}"))
    ]


def test_close_refuses_a_flagged_comment_without_closing(gh: Gh) -> None:
    outgoing_check().side_effect = cw.Refused("secret")
    with pytest.raises(SystemExit, match="secret"):
        close.main(["issue", "close", "3", "--reason", "completed"], env=ENV)
    assert [call[1] for call in gh.calls] == ["view"]


def test_close_issue_accepts_a_hash_number_for_the_named_repo(gh: Gh) -> None:
    gh.view = {"state": "OPEN", "url": "x"}
    argv = ["issue", "close", "#3", "--repo", "example/other", "--reason", "completed"]
    assert close.main(argv, env=ENV) == 0
    pin = ["3", "--repo", "github.com/example/other"]
    assert gh.calls[-1][:5] == ["issue", "close", *pin]


def test_close_issue_sets_the_native_status_to_done_after_closing(gh: Gh) -> None:
    argv = ["issue", "close", "3", "--repo", "example/other", "--reason", "completed"]
    assert close.main(argv, env=ENV) == 0
    done = cast("MockType", close.close_status.set_closed_done)
    assert done.call_args.args[1] == cw.IssueRef("example", "other", 3)
    assert done.call_args.kwargs == {"reason": "completed"}
    assert gh.calls[-1][:2] == ["issue", "close"]


def test_close_issue_not_planned_passes_reason_to_native_status(
    gh: Gh, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["issue", "close", "3", "--repo", "example/other", "--reason", "not-planned"]
    assert close.main(argv, env=ENV) == 0
    done = cast("MockType", close.close_status.set_closed_done)
    assert done.call_args.args[1] == cw.IssueRef("example", "other", 3)
    assert done.call_args.kwargs == {"reason": "not-planned"}

    gh.view = {"state": "CLOSED", "url": "x"}
    assert close.main(argv, env=ENV) == 0
    assert "setting its status to Not planned" in capsys.readouterr().out

    done.side_effect = RuntimeError("read-back failed")
    with pytest.raises(SystemExit, match="could not set its status to Not planned"):
        close.main(argv, env=ENV)


def test_close_issue_that_is_already_closed_only_sets_the_status(gh: Gh) -> None:
    gh.view = {"state": "CLOSED", "url": "x"}
    argv = ["issue", "close", "3", "--repo", "example/other", "--reason", "completed"]
    assert close.main(argv, env=ENV) == 0
    done = cast("MockType", close.close_status.set_closed_done)
    assert done.call_args.args[1] == cw.IssueRef("example", "other", 3)
    assert [call[1] for call in gh.calls] == ["view"]


def test_close_issue_already_closed_preserves_existing_state_reason(
    gh: Gh, capsys: pytest.CaptureFixture[str]
) -> None:
    gh.view = {"state": "CLOSED", "url": "x", "stateReason": "DUPLICATE"}
    argv = ["issue", "close", "3", "--repo", "example/other", "--reason", "not-planned"]
    assert close.main(argv, env=ENV) == 0
    done = cast("MockType", close.close_status.set_closed_done)
    assert done.call_args.kwargs == {"reason": "duplicate"}
    assert "setting its status to Duplicate" in capsys.readouterr().out


def test_close_issue_reports_a_stale_done_status(gh: Gh) -> None:
    done = cast("MockType", close.close_status.set_closed_done)
    done.side_effect = RuntimeError("read-back failed (retry with request ID r1)")
    argv = ["issue", "close", "3", "--reason", "completed"]
    with pytest.raises(SystemExit, match="could not set its status to Done"):
        close.main(argv, env=ENV)
    assert gh.calls[-1][:2] == ["issue", "close"]


def test_close_issue_dry_run_and_pr_close_leave_the_status_alone(gh: Gh) -> None:
    done = cast("MockType", close.close_status.set_closed_done)
    assert (
        close.main(
            ["issue", "close", "3", "--reason", "completed", "--dry-run"], env=ENV
        )
        == 0
    )
    assert close.main(["pr", "close", "7", "--reason", "stale"], env=ENV) == 0
    done.assert_not_called()
    assert gh.calls


def test_close_comment_refuses_when_the_secret_scan_cannot_run(
    mocker: MockerFixture,
) -> None:
    mocker.patch.object(
        close.pr_publish, "scan_secrets", autospec=True, side_effect=OSError
    )
    lint = mocker.patch.object(pr_prose, "lint", autospec=True)
    resolve = mocker.patch.object(close.content, "resolve_client", autospec=True)

    with pytest.raises(SystemExit, match="cannot scan close comment for secrets"):
        close.close_comment("Done.", "", TRAILER, REPO)

    lint.assert_not_called()
    resolve.assert_not_called()


def test_close_comment_refuses_when_vale_cannot_run(gh: Gh) -> None:
    vale_lint().side_effect = OSError("no vale")
    with pytest.raises(SystemExit, match="Vale could not run: no vale"):
        close.close_comment("Done.", "", trailer_line(), "tbhb-dev/tbhbdev")
    assert gh.calls == []


CLOSE_COMMANDS = [
    pytest.param(
        ["pr", "close", "7", "--reason", "stale"],
        "Closed by a caller other than the opener.\n\nstale",
        id="pr",
    ),
    pytest.param(
        ["issue", "close", "3", "--reason", "completed", "--comment", "Done."],
        "Done.",
        id="issue",
    ),
]


@pytest.mark.parametrize(("argv", "prose"), CLOSE_COMMANDS)
def test_close_sends_vale_the_prose_and_everything_else_the_full_text(
    gh: Gh, argv: list[str], prose: str
) -> None:
    line = trailer_line()
    assert ";" in line
    outgoing = outgoing_check()
    lint = vale_lint()
    assert close.main(argv, env=ENV) == 0
    full = f"{prose}\n\n{line}\n"
    assert lint.call_args.args[:2] == (prose.splitlines(), 1)
    assert lint.call_args.kwargs["vale_only"] is True
    assert outgoing.call_args.args[1:] == (full, "close comment", "tbhb-dev/tbhbdev")
    assert gh.calls[-1][-1] == full


@pytest.mark.parametrize(("argv", "prose"), CLOSE_COMMANDS)
def test_a_vale_finding_on_the_prose_stops_the_close(
    gh: Gh, argv: list[str], prose: str
) -> None:
    del prose
    vale_lint().return_value = [(1, "vale x.Y: bad")]
    with pytest.raises(SystemExit, match=r"line 1: vale x\.Y: bad"):
        close.main(argv, env=ENV)
    assert [call[1] for call in gh.calls] == ["view"]
