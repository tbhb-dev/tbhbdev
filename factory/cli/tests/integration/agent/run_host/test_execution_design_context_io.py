"""Stage the private design context before a run, and move a spike's report after."""

import dataclasses
import json
from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent import process_group
from tbhbdev.agent.run_host import execution as host_execution
from tbhbdev.agent.run_host import harness as harness_module
from tbhbdev.agent.run_host import preflight
from tbhbdev.testing.builders.agent_host_example import (
    git,
    make_run,
    preparation,
    repository,
)

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture

pytestmark = pytest.mark.usefixtures("host_run")


@pytest.mark.parametrize("profile", ["build", "review"])
def test_prepare_brief_lists_private_designs_outside_the_worktree(
    tmp_path: Path, mocker: MockerFixture, profile: str
) -> None:
    _, worktree = repository(tmp_path / "repo")
    run = make_run(
        tmp_path,
        profile=profile,
        commit=git(worktree, "rev-parse", "HEAD") if profile == "review" else None,
        expect_commit=profile == "build",
    )
    issue = "```issue\nRead [Behavior](Designs/sample#Behavior).\n```\n"
    mocker.patch.object(
        host_execution.design_report, "section", autospec=True, return_value="report"
    )
    host_execution.prepare_brief(run, worktree, "Example task.\n", preflight_only=True)
    original = run.files.path("prompt").read_text()
    assert "Private design context" not in original
    content = {"sample/README.md": "private fixture\n", "sample/appendix.md": "notes\n"}
    run.files.write("designs.json", json.dumps(content))

    host_execution.prepare_brief(run, worktree, issue, preflight_only=True)

    prompt = run.files.path("prompt").read_text()
    assert prompt.startswith(original.replace("Example task.\n", issue))
    assert "Read the sections named in the issue" in prompt
    assert (
        "Never copy private design text or paths into commits or pull request bodies"
        in prompt
    )
    assert ("Judge the change against both the issue and the design" in prompt) == (
        profile == "review"
    )
    for name, text in content.items():
        staged = run.tmpdir / "designs" / name
        assert str(staged) in prompt
        assert not staged.is_relative_to(worktree)
        assert staged.read_text() == text
        assert staged.stat().st_mode & 0o777 == 0o400
        assert text.strip() not in prompt
    assert git(worktree, "status", "--porcelain", "--untracked-files=all") == ""
    assert not run.files.path("designs.json").exists()


@pytest.mark.parametrize("inside", [True, False])
def test_prepare_brief_refuses_design_paths_that_escape_context(
    tmp_path: Path, *, inside: bool
) -> None:
    run = make_run(tmp_path)
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    if inside:
        run.tmpdir = worktree
    name = "sample.md" if inside else "../sample.md"
    run.files.write("designs.json", json.dumps({name: "private fixture"}))

    message = "outside the worktree" if inside else "A design path is invalid"
    with pytest.raises(ValueError, match=message):
        host_execution.prepare_brief(run, worktree, "Example task", preflight_only=True)

    assert not (run.tmpdir / "designs").exists()


def test_a_spike_reports_into_an_ignored_folder_of_its_checkout(
    tmp_path: Path,
) -> None:
    run = make_run(tmp_path, role="spike")
    _, workspace = repository(tmp_path / "repository")
    for _ in range(2):
        host_execution.prepare_brief(run, workspace, "example", preflight_only=True)
    folder = workspace / "spike-report"
    prompt = run.files.path("prompt").read_text()
    assert f"name the report `README.md`: {folder}\n" in prompt
    (folder / "probe.py").write_text("print(1)\n")
    assert git(workspace, "status", "--porcelain") == ""


@pytest.mark.parametrize(
    ("outcome", "rc"),
    [("returns", 0), ("fails", 3), ("times out", 124)],
)
def test_a_spike_report_is_moved_whatever_the_harness_did(
    tmp_path: Path,
    mocker: MockerFixture,
    outcome: str,
    rc: int,
) -> None:
    run = make_run(tmp_path, role="spike", expect_commit=False)
    _, workspace = repository(tmp_path / "repository")
    ready = preparation(run)
    paths = dataclasses.replace(ready.paths, worktree=str(workspace))
    ready = dataclasses.replace(ready, paths=paths)
    mocker.patch.object(preflight, "preflight", autospec=True, return_value=None)
    mocker.patch.object(process_group, "prepare", autospec=True, return_value=ready)

    def harness(*_args: object, **_kwargs: object) -> int:
        folder = workspace / "spike-report"
        folder.mkdir(exist_ok=True)
        (folder / "README.md").write_text("result\n")
        if outcome == "times out":
            raise TimeoutError
        return rc

    mocker.patch.object(
        harness_module, "run_harness", autospec=True, side_effect=harness
    )
    assert host_execution.execute(run, "example") == rc
    assert (run.files.path("report") / "README.md").read_text() == "result\n"
    assert not (workspace / "spike-report").exists()
