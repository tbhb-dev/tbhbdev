"""Stage the private design context before rendering a run brief."""

import json
from typing import TYPE_CHECKING

import pytest
from run_host_fixtures import HOST_FIXTURES

from tbhbdev.agent.run_host import execution as host_execution
from tbhbdev.testing.builders.agent_host_example import (
    constant,
    git,
    make_run,
    repository,
)

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = HOST_FIXTURES


@pytest.mark.parametrize("profile", ["build", "review"])
def test_prepare_brief_lists_private_designs_outside_the_worktree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, profile: str
) -> None:
    _, worktree = repository(tmp_path / "repo")
    run = make_run(
        tmp_path,
        profile=profile,
        commit=git(worktree, "rev-parse", "HEAD") if profile == "review" else None,
        expect_commit=profile == "build",
    )
    issue = "```issue\nRead [Behavior](Designs/sample#Behavior).\n```\n"
    monkeypatch.setattr(host_execution.design_report, "section", constant("report"))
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

    with pytest.raises(ValueError, match="safe paths outside the worktree"):
        host_execution.prepare_brief(run, worktree, "Example task", preflight_only=True)

    assert not (run.tmpdir / "designs").exists()
