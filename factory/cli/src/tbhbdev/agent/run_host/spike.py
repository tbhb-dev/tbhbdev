"""A spike writes its report into its checkout; the host moves it and checks it."""

import shutil
from typing import TYPE_CHECKING

from tbhbdev.agent import runfiles

if TYPE_CHECKING:
    from pathlib import Path

    from tbhbdev.agent.run_host.state import Run

FOLDER = "spike-report"


def prepare(workspace: Path) -> Path:
    """Create the report folder in WORKSPACE, which its own .gitignore hides."""
    folder = runfiles.private_dir(workspace / FOLDER)
    (folder / ".gitignore").write_text("*\n")
    return folder


def collect(run: Run, workspace: Path) -> None:
    """Move the report folder of WORKSPACE to the run's report path, once."""
    source = workspace / FOLDER
    target = run.files.path("report")
    if source.is_dir() and not source.is_symlink() and not target.exists():
        shutil.move(source, target)
        (target / ".gitignore").unlink(missing_ok=True)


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
