"""Sweep this machine before a run is admitted."""

import io
import time
from contextlib import redirect_stderr, redirect_stdout, suppress
from typing import TYPE_CHECKING

from tbhbdev.agent import sweep
from tbhbdev.agent.run_host.state import RunInterruptedError

if TYPE_CHECKING:
    from tbhbdev.agent.run_host.state import Run


def run_sweep(run: Run) -> None:
    """Sweep in process, logging failures and extending the run's deadline."""
    started = time.monotonic()
    out = io.StringIO()
    try:
        with redirect_stdout(out), redirect_stderr(out):
            rc = sweep.main([], "tbhbdev agent sweep")
    except Exception as exc:
        if isinstance(exc, RunInterruptedError):
            raise
        failure = f"failed ({type(exc).__name__})"
    else:
        failure = f"exited {rc}" if rc else ""
    finally:
        run.deadline += time.monotonic() - started
    # The counts line is noise on every run; the lines above it say what changed.
    lines = [ln for ln in out.getvalue().splitlines() if not ln.startswith("summary:")]
    text = "".join(f"sweep: {ln}\n" for ln in lines)
    if failure:
        text += f"sweep: {failure}; the launch goes on\n"
    if text:
        with suppress(OSError):
            run.files.write("log", text)
