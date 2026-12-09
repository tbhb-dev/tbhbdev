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

from tbhbdev.identity.records import as_dict, sha256_64
from tbhbdev.run_telemetry import records
from tbhbdev.support.hook_input import read_hook_stdin
lazy from tbhbdev.support.json import JSON

if TYPE_CHECKING:
    from collections.abc import Sequence

# Programs whose second word is a subcommand rather than an argument value.
_SUBCOMMAND_PROGRAMS = frozenset(
    {"bazel", "bazelisk", "cargo", "docker", "gh", "git", "go", "npm", "tbhbdev", "uv"}
)
_ENV_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
_SUBCOMMAND = re.compile(r"[a-z][a-z0-9-]*")
_FAILURE_STATUS = re.compile(
    r"^(?:Exit code|Command exited with non-zero status code) (\d+)[^\n]*\n?",
    re.IGNORECASE,
)


def _head(command: str) -> str:
    try:
        words = shlex.split(command)
    except ValueError:
        words = command.split()
    while words and _ENV_ASSIGNMENT.match(words[0]):
        words.pop(0)
    program = PurePath(*words[:1]).name  # "" when no word is left
    if (
        program in _SUBCOMMAND_PROGRAMS
        and len(words) > 1
        and _SUBCOMMAND.fullmatch(words[1])
    ):
        return f"{program} {words[1]}"
    return program


def _output_bytes(response: JSON) -> int:
    texts = (response.get(key) for key in ("stdout", "stderr", "output"))
    return sum(len(text.encode()) for text in texts if isinstance(text, str))


def _failure(error: str) -> tuple[int | None, int]:
    match = _FAILURE_STATUS.match(error)
    if match is None:
        return None, len(error.encode())
    return int(match[1]), len(error[match.end() :].encode())


def line(data: JSON) -> str:
    """The record line for the shell call the hook payload DATA describes."""
    command = str((as_dict(data.get("tool_input")) or {}).get("command", ""))
    response = as_dict(data.get("tool_response")) or {}
    response_status = response.get("exit_code")
    exit_code = response_status if isinstance(response_status, int) else None
    output_bytes = _output_bytes(response)
    error = data.get("error")
    if isinstance(error, str):
        failure_status, failure_bytes = _failure(error)
        if exit_code is None:
            exit_code = failure_status
        output_bytes += failure_bytes
    return json.dumps(
        {
            "head": _head(command),
            "command_length": len(command),
            "command_hash": sha256_64(command),
            "exit_code": exit_code,
            "output_bytes": output_bytes,
            "cut": bool(
                response.get("truncated")
                or response.get("interrupted")
                or data.get("is_interrupt")
            ),
        }
    )


def main(_argv: Sequence[str], _prog: str) -> int:
    """Send the line for the shell call on stdin to the run's log endpoint."""
    data = read_hook_stdin()
    if as_dict(data.get("tool_input")) is not None:
        endpoint, keys = records.from_environment()
        records.send(endpoint, keys, line(data))
    return 0
