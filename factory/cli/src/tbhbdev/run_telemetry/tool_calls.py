# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Record one line per shell call: its head, size, exit code and output size.

The line never carries argument values, environment values or output text.
"""

import json
import re
import shlex
from pathlib import PurePath
from typing import TYPE_CHECKING

from tbhbdev.identity.records import Json, as_dict, sha256_64
from tbhbdev.repo.location import read_hook_stdin
from tbhbdev.run_telemetry import records

if TYPE_CHECKING:
    from collections.abc import Sequence

# Programs whose second word is a subcommand rather than an argument value.
_SUBCOMMAND_PROGRAMS = frozenset(
    {"bazel", "bazelisk", "cargo", "docker", "gh", "git", "go", "npm", "tbhbdev", "uv"}
)
_ENV_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
_SUBCOMMAND = re.compile(r"[a-z][a-z0-9-]*")


def _head(command: str) -> str:
    try:
        words = shlex.split(command)
    except ValueError:
        words = command.split()
    while words and _ENV_ASSIGNMENT.match(words[0]):
        words.pop(0)
    if not words:
        return ""
    program = PurePath(words[0]).name
    if (
        program in _SUBCOMMAND_PROGRAMS
        and len(words) > 1
        and _SUBCOMMAND.fullmatch(words[1])
    ):
        return f"{program} {words[1]}"
    return program


def _output_bytes(response: Json) -> int:
    texts = (response.get(key) for key in ("stdout", "stderr", "output"))
    return sum(len(text.encode()) for text in texts if isinstance(text, str))


def line(data: Json) -> str:
    """The record line for the shell call the hook payload DATA describes."""
    command = str((as_dict(data.get("tool_input")) or {}).get("command", ""))
    response = as_dict(data.get("tool_response")) or {}
    exit_code = response.get("exit_code")
    return json.dumps(
        {
            "head": _head(command),
            "command_length": len(command),
            "command_hash": sha256_64(command),
            "exit_code": exit_code if isinstance(exit_code, int) else None,
            "output_bytes": _output_bytes(response),
            "cut": bool(response.get("truncated") or response.get("interrupted")),
        }
    )


def main(argv: Sequence[str], prog: str) -> int:  # noqa: ARG001 -- tool signature
    """Send the line for the shell call on stdin to the run's log endpoint."""
    data = read_hook_stdin()
    if as_dict(data.get("tool_input")) is not None:
        endpoint, keys = records.from_environment()
        records.send(endpoint, keys, line(data))
    return 0
