"""Scratch run files and shell execution for remote script tests."""

import os
import shlex
import subprocess  # nosec B404
lazy from pathlib import Path

from tbhbdev.testing.builders.agent_driver_example import write_standalone_fake
from tbhbdev.testing.builders.agent_example import settings


def with_test_paths(script: str) -> str:
    return (
        script.replace(
            "PATH=/usr/bin:/bin:/usr/sbin:/sbin", "PATH=" + os.environ["PATH"]
        )
        .replace('PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"', 'PATH="$PATH"')
        .replace(settings().sockets_dir, os.environ["HOME"] + "/sockets")
    )


def execute(script: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(  # nosec B603
        ["/bin/sh", "-c", with_test_paths(script)],
        input=b"example-owner\n",
        capture_output=True,
        check=False,
    )


async def execute_ssh(args: tuple[str, ...], _data: bytes) -> tuple[int, bytes, bytes]:
    command = shlex.split(shlex.split(args[-1])[2])
    result = execute(command[2])
    return result.returncode, result.stdout, result.stderr


def no_session(host: Path) -> None:
    write_standalone_fake(
        host / "bin/tmux",
        'import sys\nsys.stderr.write("no server running on example")\nsys.exit(1)\n',
    )


def clone_in(host: Path) -> Path:
    clone = host / "Code/github.com/example-org/example-repo"
    tree = clone / ".worktrees/agent-sample"
    (tree / ".git").mkdir(parents=True)
    (tree / "agent-file").write_text("preserve")
    return clone
