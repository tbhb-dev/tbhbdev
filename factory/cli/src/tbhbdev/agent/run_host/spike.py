"""The end check of a spike: its report folder must hold a README.md."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tbhbdev.agent.run_host.state import Run


def check(run: Run, rc: int) -> int:
    """The exit code of a spike, which publishes nothing.

    A run that ended well but left no README.md in its report folder fails. The
    terminal record names the folder either way.
    """
    if rc:
        return rc
    report = run.files.path("report")
    readme = report / "README.md"
    if readme.is_file(follow_symlinks=False) and readme.stat().st_size:
        run.end_reason = (0, f"spike report in {report}")
        return 0
    reason = f"spike report missing: no README.md in {report}"
    run.files.write("log", f"{reason}\n")
    run.end_reason = (1, reason)
    return 1
