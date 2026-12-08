# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Bounded SSH command execution shared across CLI packages."""

import asyncio
import shlex
import shutil
import socket
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from tbhbdev.support.model import Invalid

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from tbhbdev.support.model import Host


class TransportError(OSError):
    """A failed or timed-out ssh call, whose output contains no input bytes."""


def executable(name: str) -> str:
    """Resolve a required executable from a fixed system PATH."""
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
    remote: tuple[str, ...] | str,
    *,
    find: Callable[[str], str] | None = None,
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
    command = (
        remote
        if isinstance(remote, str)
        else shlex.join((f"/bin/{host.shell}", "-c", shlex.join(remote)))
    )
    return (
        (executable if find is None else find)("ssh"),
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
        command,
    )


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


def run_args(
    host_name: str,
    args: tuple[str, ...],
    data: bytes = b"",
    *,
    timeout: float = 30,
    runner: Callable[[tuple[str, ...], bytes], Awaitable[tuple[int, bytes, bytes]]]
    | None = None,
) -> tuple[int, bytes, bytes]:
    """Run ARGS on HOST_NAME via SSH and return ``(exit_code, stdout, stderr)``."""
    fn = execute if runner is None else runner
    try:
        return asyncio.run(asyncio.wait_for(fn(args, data), max(0.001, timeout)))
    except (OSError, TimeoutError) as exc:
        message = f"{host_name}: transport failed"
        raise TransportError(message) from exc


def probe(
    host: Host,
    script: str,
    *,
    timeout: float = 30,
    runner: Callable[[tuple[str, ...], bytes], Awaitable[tuple[int, bytes, bytes]]]
    | None = None,
) -> tuple[int, bytes, bytes]:
    """Run SCRIPT on HOST through the launch ssh command and return its result."""
    return run_args(
        host.name,
        ssh_argv(host, ("/bin/sh", "-c", script)),
        timeout=timeout,
        runner=runner,
    )
