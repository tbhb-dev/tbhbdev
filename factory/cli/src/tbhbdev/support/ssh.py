# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Bounded SSH command execution shared across CLI packages."""

import asyncio
import shlex
import shutil
import socket
import sys
from pathlib import Path

from tbhbdev.support.model import Invalid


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
    destination: str,
    remote: tuple[str, ...],
    *,
    account: str,
    login_shell: str,
) -> tuple[str, ...]:
    """Build SSH arguments to execute REMOTE in the specified login shell.

    It never prompts, gives up connecting after 15 seconds and probes the
    connection every 30 seconds. When present, the local
    machine's session key is the only identity offered, without an SSH agent.
    """
    machine = socket.gethostname().split(".")[0]
    key = Path.home() / ".ssh" / "sessions" / f"{machine}_ed25519"
    identity = (
        ("-i", str(key), "-o", "IdentityAgent=none", "-o", "IdentitiesOnly=yes")
        if key.is_file()
        else ()
    )
    command = shlex.join((f"/bin/{login_shell}", "-c", shlex.join(remote)))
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
        account,
        destination,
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
    destination: str,
    args: tuple[str, ...],
    data: bytes = b"",
    *,
    timeout: float = 30,
) -> tuple[int, bytes, bytes]:
    """Run an SSH argv and return ``(exit_code, stdout, stderr)``."""
    try:
        return asyncio.run(asyncio.wait_for(execute(args, data), max(0.001, timeout)))
    except (OSError, TimeoutError) as exc:
        message = f"{destination}: transport failed"
        raise TransportError(message) from exc


def probe(
    destination: str,
    script: str,
    *,
    account: str,
    login_shell: str,
    timeout: float = 30,
) -> tuple[int, bytes, bytes]:
    """Execute SCRIPT via SSH and return its exit code, stdout, and stderr."""
    remote = ("/bin/sh", "-c", script)
    args = ssh_argv(destination, remote, account=account, login_shell=login_shell)
    return run_args(destination, args, timeout=timeout)
