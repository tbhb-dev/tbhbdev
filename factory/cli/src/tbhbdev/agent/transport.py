"""Bounded ssh calls and one private input stream; no lifecycle decisions."""

import asyncio
import io
import re
import shutil
import socket
import sys
import tarfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from tbhbdev.agent import worktree_errors
from tbhbdev.agent.decisions import argv, remote_run
from tbhbdev.agent.decisions import runfiles_names as files
from tbhbdev.agent.model import Invalid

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


class TransportError(OSError):
    """A failed or timed-out ssh call, whose output contains no input bytes."""


@dataclass(frozen=True)
class Stdin:
    """What a remote command reads: the run owner, then ``data``.

    ssh arguments reach host audit logs, so the owner travels on stdin.
    """

    owner: str
    data: bytes = b""

    def encode(self) -> bytes:
        return f"{self.owner}\n".encode() + self.data


def executable(name: str) -> str:
    path = "/usr/bin:/bin:/usr/sbin:/sbin"
    if sys.platform == "darwin":
        path += ":/opt/homebrew/bin:/usr/local/bin"
    found = shutil.which(name, path=path)
    if found is None:
        message = f"required executable {name!r} missing from fixed PATH"
        raise Invalid(message)
    return found


def ssh_argv(
    host: Host,
    remote: tuple[str, ...],
) -> tuple[str, ...]:
    """The driver's call to HOST, which runs REMOTE in the host's shell.

    It never prompts, gives up connecting after 15 seconds and probes the
    connection every 30 seconds. When present, the local
    machine's session key is the only identity offered, without an SSH agent.
    """
    key = (
        Path.home()
        / ".ssh"
        / "sessions"
        / f"{socket.gethostname().split('.')[0]}_ed25519"
    )
    identity = (
        ("-i", str(key), "-o", "IdentityAgent=none", "-o", "IdentitiesOnly=yes")
        if key.is_file()
        else ()
    )
    return (
        executable("ssh"),
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=15",
        "-o",
        "ServerAliveInterval=30",
        "-o",
        "ServerAliveCountMax=3",
        *identity,
        "-l",
        host.account,
        host.name,
        argv.ssh_command(host.shell, remote),
    )


def call(
    _settings: Settings,
    host: Host,
    command: tuple[str, ...],
    stdin: Stdin | None = None,
    *,
    timeout: float = 30,
) -> str:
    return call_bytes(host, command, stdin, timeout=timeout).decode(errors="replace")


def _run(
    host: Host,
    command: tuple[str, ...],
    data: bytes = b"",
    *,
    timeout: float = 30,
) -> tuple[int, bytes, bytes]:
    args = ssh_argv(host, command)
    try:
        return asyncio.run(asyncio.wait_for(execute(args, data), max(0.001, timeout)))
    except (OSError, TimeoutError) as exc:
        message = f"{host.name}: transport failed"
        raise TransportError(message) from exc


def call_bytes(
    host: Host,
    command: tuple[str, ...],
    stdin: Stdin | None = None,
    *,
    timeout: float = 30,
) -> bytes:
    data = b"" if stdin is None else stdin.encode()
    code, output, stderr = _run(host, command, data, timeout=timeout)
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
    return _run(host, ("/bin/sh", "-c", script), timeout=timeout)


async def execute(args: tuple[str, ...], data: bytes) -> tuple[int, bytes, bytes]:
    """Execute argv directly and reap the owned ssh process on a deadline."""
    process = await asyncio.create_subprocess_exec(
        *args,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        output, stderr = await process.communicate(data)
    except asyncio.CancelledError:
        process.kill()
        await process.wait()
        raise
    return process.returncode or 0, output, stderr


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
