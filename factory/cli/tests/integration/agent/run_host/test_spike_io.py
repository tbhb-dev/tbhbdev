"""A spike run reports into its checkout, and the host moves the report."""

import dataclasses
from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent import process_group
from tbhbdev.agent.run_host import execution, preflight
from tbhbdev.agent.run_host import harness as harness_module
from tbhbdev.testing.builders.agent_host_example import (
    constant,
    git,
    make_run,
    preparation,
    repository,
)

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["pytestmark"]
pytestmark = pytest.mark.usefixtures("host_run")


def test_a_spike_reports_into_an_ignored_folder_of_its_checkout(
    tmp_path: Path,
) -> None:
    run = make_run(tmp_path, role="spike")
    _, workspace = repository(tmp_path / "repository")
    for _ in range(2):
        execution.prepare_brief(run, workspace, "example task", preflight_only=True)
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
    monkeypatch: pytest.MonkeyPatch,
    outcome: str,
    rc: int,
) -> None:
    run = make_run(tmp_path, role="spike", expect_commit=False)
    _, workspace = repository(tmp_path / "repository")
    ready = preparation(run)
    paths = dataclasses.replace(ready.paths, worktree=str(workspace))
    ready = dataclasses.replace(ready, paths=paths)
    monkeypatch.setattr(preflight, "preflight", constant(None))
    monkeypatch.setattr(process_group, "prepare", constant(ready))

    def harness(*_args: object, **_kwargs: object) -> int:
        folder = workspace / "spike-report"
        folder.mkdir(exist_ok=True)
        (folder / "README.md").write_text("result\n")
        if outcome == "times out":
            raise TimeoutError
        return rc

    monkeypatch.setattr(harness_module, "run_harness", harness)
    assert execution.execute(run, "example") == rc
    assert (run.files.path("report") / "README.md").read_text() == "result\n"
    assert not (workspace / "spike-report").exists()
