"""Run a program with a time limit and report how it ended."""

import subprocess  # nosec B404
from dataclasses import dataclass
from enum import Enum, auto
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path
    from typing import Literal


class Outcome(Enum):
    """How a run ended."""

    OK = auto()
    """The program exited with status 0."""
    FAILED = auto()
    """The program exited with a nonzero status."""
    TIMED_OUT = auto()
    """The program was still running at the limit and was killed."""
    MISSING = auto()
    """The program does not exist, so it never started."""


@dataclass(frozen=True)
class Result:
    """What a run produced.

    ``stdout`` and ``stderr`` hold captured output. A discarded stream or a
    missing program yields empty bytes. ``returncode`` is the exit status for
    ``OK`` and ``FAILED`` and ``None`` otherwise.
    """

    outcome: Outcome
    returncode: int | None
    stdout: bytes
    stderr: bytes

    @property
    def ok(self) -> bool:
        return self.outcome is Outcome.OK


def run(  # noqa: PLR0913 -- Input, output, and process settings are independent.
    argv: list[str],
    *,
    timeout: float,
    stdin: bytes | None = None,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    capture: Literal["all", "stdout", "none"] = "all",
) -> Result:
    """Run ``argv`` for at most ``timeout`` seconds, discarding uncaptured streams.

    A timeout, a missing program and a nonzero exit are returned as outcomes,
    never raised. Any other ``OSError``, such as a program that is not
    executable, propagates.
    """
    try:
        done = subprocess.run(  # nosec B603
            argv,
            input=stdin,
            stdout=subprocess.DEVNULL if capture == "none" else subprocess.PIPE,
            stderr=subprocess.PIPE if capture == "all" else subprocess.DEVNULL,
            timeout=timeout,
            cwd=cwd,
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        return Result(Outcome.TIMED_OUT, None, error.stdout or b"", error.stderr or b"")
    except FileNotFoundError:
        return Result(Outcome.MISSING, None, b"", b"")
    outcome = Outcome.OK if done.returncode == 0 else Outcome.FAILED
    return Result(outcome, done.returncode, done.stdout or b"", done.stderr or b"")
