# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Run non-interactive GitHub CLI commands with captured output."""

import os
import subprocess  # nosec B404
from typing import TYPE_CHECKING, cast, override

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

GH = "gh"


class GhCommandError(subprocess.CalledProcessError):
    """GitHub CLI exited unsuccessfully, with its output and status captured."""

    @override
    def __str__(self) -> str:
        return f"gh failed (exit {self.returncode})"


def run[T: (str, bytes)](
    argv: Sequence[str],
    *,
    stdin: T,
    env: Mapping[str, str] | None = None,
    cwd: Path | None = None,
    timeout: float | None = None,
) -> subprocess.CompletedProcess[T]:
    """Run gh with its executable in argv and the supplied or inherited environment.

    The child cannot prompt. The type of stdin also selects the output type.
    A nonzero exit raises GhCommandError.
    """
    child_env = dict(os.environ if env is None else env)
    child_env["GH_PROMPT_DISABLED"] = "1"
    command = list(argv)
    done = subprocess.run(  # nosec B603
        command,
        input=stdin,
        capture_output=True,
        text=isinstance(stdin, str),
        check=False,
        env=child_env,
        cwd=cwd,
        timeout=timeout,
    )
    if done.returncode != 0:
        raise GhCommandError(done.returncode, command, done.stdout, done.stderr)
    return cast("subprocess.CompletedProcess[T]", done)
