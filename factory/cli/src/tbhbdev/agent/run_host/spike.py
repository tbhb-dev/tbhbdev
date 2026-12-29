"""A spike writes its report into its checkout; the host moves it and checks it."""

import shutil
from pathlib import Path
from typing import TYPE_CHECKING

from tbhbdev.agent import runfiles
from tbhbdev.agent.worktree import git as worktree_git

if TYPE_CHECKING:
    from tbhbdev.agent.run_host.state import Run

FOLDER = "spike-report"


def prepare(workspace: Path) -> Path:
    """Create the report folder in WORKSPACE and keep it out of Git."""
    exclude = Path(
        worktree_git.run(
            workspace,
            "rev-parse",
            "--path-format=absolute",
            "--git-path",
            "info/exclude",
        )
    )
    line = f"/{FOLDER}/\n"
    text = exclude.read_text() if exclude.exists() else ""
    if line not in text.splitlines(keepends=True):
        exclude.parent.mkdir(parents=True, exist_ok=True)
        exclude.write_text(
            text + ("" if text.endswith("\n") or not text else "\n") + line
        )
    return runfiles.private_dir(workspace / FOLDER)


def collect(run: Run, workspace: Path) -> None:
    """Move the report folder of WORKSPACE to the run's report path, once."""
    source = workspace / FOLDER
    target = run.files.path("report")
    if source.is_dir() and not source.is_symlink() and not target.exists():
        shutil.move(source, target)


def check(run: Run, workspace: Path, rc: int) -> int:
    """The exit code of a spike, which publishes nothing.

    A run that ended well but left no README.md in its report folder fails. The
    terminal record names the folder either way.
    """
    collect(run, workspace)
    report = run.files.path("report")
    if rc:
        run.end_reason = (rc, f"spike failed with exit {rc}; report folder {report}")
        return rc
    readme = report / "README.md"
    if readme.is_file(follow_symlinks=False) and readme.stat().st_size:
        run.end_reason = (0, f"spike report in {report}")
        return 0
    reason = f"spike report missing: no README.md in {report}"
    run.files.write("log", f"{reason}\n")
    run.end_reason = (1, reason)
    return 1
