"""Bounded ssh calls and one private input stream; no lifecycle decisions."""

import asyncio  # noqa: F401 -- keep transport.asyncio patchable in tests
import io
import re
import shutil  # noqa: F401 -- keep transport.shutil patchable in tests
import sys  # noqa: F401 -- keep transport.sys patchable in tests
import tarfile
from dataclasses import dataclass
from typing import TYPE_CHECKING

from tbhbdev.agent import worktree_errors
from tbhbdev.agent.decisions import argv, remote_run
from tbhbdev.agent.decisions import runfiles_names as files
from tbhbdev.agent.model import Invalid
from tbhbdev.support import ssh
from tbhbdev.support.ssh import (
    TransportError as TransportError,  # noqa: PLC0414
)
from tbhbdev.support.ssh import (
    executable as executable,  # noqa: PLC0414
)
from tbhbdev.support.ssh import (
    execute as execute,  # noqa: PLC0414
)

# Keep the transport's existing terminal_text export.
from tbhbdev.support.terminal import terminal_text as terminal_text  # noqa: PLC0414

if TYPE_CHECKING:
    from tbhbdev.agent.model import Host, Settings


COLLISION = 73
MAX_RC = 255


@dataclass(frozen=True)
class Reading:
    phase: str
    exit_code: int | None
    launched: bool
    session: bool
    text: str


class CollisionError(OSError):
    """The remote name belongs to another invocation."""


@dataclass(frozen=True)
class Stdin:
    """What a remote command reads: the run owner, then ``data``.

    ssh arguments reach host audit logs, so the owner travels on stdin.
    """

    owner: str
    data: bytes = b""

    def encode(self) -> bytes:
        return f"{self.owner}\n".encode() + self.data


def ssh_argv(
    host: Host,
    remote: tuple[str, ...],
) -> tuple[str, ...]:
    """The driver's call to HOST, which runs REMOTE in the host's shell."""
    return ssh.ssh_argv(host, argv.ssh_command(host.shell, remote), find=executable)


def call(
    _settings: Settings,
    host: Host,
    command: tuple[str, ...],
    stdin: Stdin | None = None,
    *,
    timeout: float = 30,
) -> str:
    return call_bytes(host, command, stdin, timeout=timeout).decode(errors="replace")


def call_bytes(
    host: Host,
    command: tuple[str, ...],
    stdin: Stdin | None = None,
    *,
    timeout: float = 30,
) -> bytes:
    data = b"" if stdin is None else stdin.encode()
    code, output, stderr = ssh.run_args(
        host.name, ssh_argv(host, command), data, timeout=timeout, runner=execute
    )
    if code == COLLISION:
        message = f"{host.name}: run name collision"
        raise CollisionError(message)
    if code:
        message = f"{host.name}: remote command failed ({code})"
        if stderr.strip():
            detail = worktree_errors.safe_stderr_detail(stderr.decode(errors="replace"))
            message = f"{message}: {detail}"
        raise TransportError(message)
    return output


def probe(
    host: Host,
    script: str,
    *,
    timeout: float = 30,
) -> tuple[int, bytes, bytes]:
    """Run SCRIPT on HOST through the launch ssh command and return its result."""
    return ssh.probe(host, script, timeout=timeout, runner=execute)


def shell(
    settings: Settings,
    host: Host,
    script: str,
    stdin: Stdin | None = None,
    *,
    timeout: float = 30,
) -> str:
    return call(settings, host, ("/bin/sh", "-c", script), stdin, timeout=timeout)


@dataclass(frozen=True)
class Inputs:
    request: str
    prompt: str
    schema: str | None
    owner: str


def stream(
    settings: Settings,
    host: Host,
    name: str,
    *,
    inputs: Inputs,
    timeout: float,
) -> None:
    entries = {files.REQUEST: inputs.request, files.PROMPT: inputs.prompt}
    if inputs.schema is not None:
        entries[files.SCHEMA] = inputs.schema
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for suffix, text in entries.items():
            content = text.encode()
            info = tarfile.TarInfo(name + suffix)
            info.mode = 0o600
            info.size = len(content)
            archive.addfile(info, io.BytesIO(content))
    shell(
        settings,
        host,
        remote_run.transfer(name, settings.sockets_dir),
        Stdin(inputs.owner, buffer.getvalue()),
        timeout=timeout,
    )


def read(  # noqa: PLR0913 -- keep the log, answer, and reason views explicit
    settings: Settings,
    host: Host,
    target: tuple[str, str],
    *,
    answer: bool = False,
    reason: bool = False,
    timeout: float = 30,
) -> Reading:
    name, owner = target
    text = shell(
        settings,
        host,
        remote_run.read(name, settings.sockets_dir, answer=answer, reason=reason),
        Stdin(owner),
        timeout=timeout,
    )
    phase, rc, launched, session, tail = text.split("\n", 4)
    phase = bytes.fromhex(phase).decode(errors="replace").removesuffix("\n")
    if re.fullmatch(r"[a-z-]{1,32}", phase) is None:
        message = f"{name}: phase=invalid"
        raise Invalid(message)
    value = None
    if rc != "-":
        rc = bytes.fromhex(rc).decode(errors="replace").removesuffix("\n")
        if re.fullmatch(r"[0-9]{1,3}", rc) is None or int(rc) > MAX_RC:
            message = f"{name}: exit_code=invalid"
            raise Invalid(message)
        value = int(rc)
    return Reading(phase, value, launched == "1", session == "1", terminal_text(tail))
