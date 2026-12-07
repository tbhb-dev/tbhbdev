"""Run subprocesses and report how they ended."""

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


@dataclass(frozen=True)
class Options:
    """The child environment and which output streams to capture."""

    env: Mapping[str, str]
    capture: Literal["all", "stdout", "none"] = "all"


def run(
    argv: list[str],
    *,
    timeout: float,
    stdin: bytes | None = None,
    cwd: Path | None = None,
    options: Options | None = None,
) -> Result:
    """Run ``argv`` for at most ``timeout`` seconds, discarding uncaptured streams.

    A timeout, a missing program and a nonzero exit are returned as outcomes,
    never raised. Any other ``OSError``, such as a program that is not
    executable, propagates.
    """
    capture = options.capture if options is not None else "all"
    try:
        done = subprocess.run(  # nosec B603
            argv,
            input=stdin,
            stdout=subprocess.DEVNULL if capture == "none" else subprocess.PIPE,
            stderr=subprocess.PIPE if capture == "all" else subprocess.DEVNULL,
            timeout=timeout,
            cwd=cwd,
            env=options.env if options is not None else None,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        return Result(Outcome.TIMED_OUT, None, error.stdout or b"", error.stderr or b"")
    except FileNotFoundError:
        return Result(Outcome.MISSING, None, b"", b"")
    outcome = Outcome.OK if done.returncode == 0 else Outcome.FAILED
    return Result(outcome, done.returncode, done.stdout or b"", done.stderr or b"")


def git(
    *args: str, cwd: Path | None = None, executable: str = "git"
) -> tuple[int, str]:
    """Run git; return its exit code and stdout without trailing newlines.

    A `cwd` that no longer exists is exit 128, git's own status for a
    directory it can't use.
    """
    try:
        result = subprocess.run(  # nosec B603 B607
            [executable, *args],
            capture_output=True,
            text=True,
            cwd=cwd,
            check=False,
        )
    except OSError:
        return 128, ""
    return result.returncode, result.stdout.strip("\n")
