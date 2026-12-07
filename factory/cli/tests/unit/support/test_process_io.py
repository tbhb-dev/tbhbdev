"""Tests for running a program with a time limit."""

import sys
from typing import TYPE_CHECKING

from tbhbdev.support.process import Outcome, run

if TYPE_CHECKING:
    from pathlib import Path

PYTHON = sys.executable


def test_a_zero_exit_returns_its_output() -> None:
    done = run(
        [PYTHON, "-c", "import sys; sys.stdout.write(sys.stdin.read() + '!')"],
        timeout=30,
        stdin=b"hi",
    )
    assert (done.outcome, done.returncode, done.stdout) == (Outcome.OK, 0, b"hi!")
    assert done.ok


def test_a_nonzero_exit_is_failed_and_keeps_the_output() -> None:
    script = "import sys; sys.stderr.write('bad'); sys.exit(3)"
    done = run([PYTHON, "-c", script], timeout=30)
    assert (done.outcome, done.returncode, done.stderr) == (Outcome.FAILED, 3, b"bad")
    assert not done.ok


def test_a_program_past_the_limit_is_timed_out() -> None:
    done = run([PYTHON, "-c", "import time; time.sleep(60)"], timeout=0.5)
    assert (done.outcome, done.returncode) == (Outcome.TIMED_OUT, None)
    assert not done.ok


def test_a_missing_program_is_missing() -> None:
    done = run(["tbhbdev-no-such-program"], timeout=30)
    assert (done.outcome, done.returncode, done.stdout) == (Outcome.MISSING, None, b"")


def test_the_program_runs_in_the_given_directory(tmp_path: Path) -> None:
    script = "import os; print(os.getcwd())"
    done = run([PYTHON, "-c", script], timeout=30, cwd=tmp_path)
    assert done.stdout.decode().strip() == str(tmp_path.resolve())
