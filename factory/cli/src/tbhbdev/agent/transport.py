"""Bounded calls to a run host with one private input stream; no lifecycle decisions."""

import os
import pwd
import re
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from tbhbdev.agent.decisions import runfiles_names as files
from tbhbdev.agent.decisions.remote import remote_run
from tbhbdev.agent.model import Invalid
from tbhbdev.agent.worktree import errors as worktree_errors
from tbhbdev.support import ssh
from tbhbdev.support.terminal import terminal_text

if TYPE_CHECKING:
    from tbhbdev.agent.model import Host, Settings

COLLISION = 73
MAX_RC = 255
SSH_FAILED = 255  # ssh's own exit code when it cannot connect or loses the link


@dataclass(frozen=True)
class Reading:
    phase: str
    exit_code: int | None
    launched: bool
    session: bool
    text: str


class CollisionError(OSError):
    """The remote name belongs to another invocation."""


class RemoteExitError(ssh.TransportError):
    """The host answered and its command exited nonzero."""


@dataclass(frozen=True)
class Stdin:
    """What a remote command reads: the run owner, then ``data``.

    ssh arguments reach host audit logs, so the owner travels on stdin.
    """

    owner: str
    data: bytes = b""

    def encode(self) -> bytes:
        return f"{self.owner}\n".encode() + self.data


def call(
    _settings: Settings,
    host: Host,
    command: tuple[str, ...],
    stdin: Stdin | None = None,
    *,
    timeout: float = 30,
) -> str:
    return call_bytes(host, command, stdin, timeout=timeout).decode(errors="replace")


def _local_argv(host: Host, command: tuple[str, ...]) -> tuple[str, ...]:
    """Build arguments to execute COMMAND on this machine as an SSH login would.

    The login shell starts in the home folder. Of the caller's variables it gets
    only the state folder, so that the launcher and the run share one.

    Raises:
        Invalid: HOST's account isn't the one that runs this process.
    """
    account = pwd.getpwuid(os.getuid()).pw_name
    if host.account != account:
        message = (
            f"{host.name}: a run there starts on this machine, "
            f"so account {account!r} can't start it for {host.account!r}"
        )
        raise Invalid(message)
    shell = f"/bin/{host.shell}"
    variables = {
        "HOME": str(Path.home()),
        "USER": account,
        "LOGNAME": account,
        "SHELL": shell,
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
    }
    if state := os.environ.get("XDG_STATE_HOME"):
        variables["XDG_STATE_HOME"] = state
    return (
        "/usr/bin/env",
        "-i",
        *(f"{name}={value}" for name, value in variables.items()),
        shell,
        "-c",
        f"cd && exec {shlex.join(command)}",
    )


def call_bytes(
    host: Host,
    command: tuple[str, ...],
    stdin: Stdin | None = None,
    *,
    timeout: float = 30,
) -> bytes:
    data = b"" if stdin is None else stdin.encode()
    if host.afakt is None:
        args = ssh.ssh_argv(
            host.name, command, account=host.account, login_shell=host.shell
        )
    else:
        args = _local_argv(host, command)
    code, output, stderr = ssh.run_args(host.name, args, data, timeout=timeout)
    if code == COLLISION:
        message = f"{host.name}: run name collision"
        raise CollisionError(message)
    if code:
        message = f"{host.name}: remote command failed ({code})"
        if stderr.strip():
            detail = worktree_errors.safe_stderr_detail(stderr.decode(errors="replace"))
            message = f"{message}: {detail}"
        raise (ssh.TransportError if code == SSH_FAILED else RemoteExitError)(message)
    return output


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
    designs: str | None = None


def read(  # noqa: PLR0913 -- keep the log, answer, and reason views explicit
    settings: Settings,
    host: Host,
    target: tuple[str, str],
    *,
    answer: bool = False,
    reason: bool = False,
    end_fields: bool = False,
    terminal: bool = False,
    sent: bool = False,
    timeout: float = 30,
) -> Reading:
    name, owner = target
    if terminal:
        script = remote_run.terminal(name, settings.sockets_dir)
    elif sent:
        script = remote_run.review_sent(name, settings.sockets_dir)
    else:
        script = remote_run.read(
            name,
            settings.sockets_dir,
            answer=answer,
            reason=reason,
            end_fields=end_fields,
        )
    text = shell(settings, host, script, Stdin(owner), timeout=timeout)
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


def end_fields(reading: Reading) -> dict[str, str | None]:
    """The end fields of a reading made with `end_fields`; None when unwritten."""
    values = (
        bytes.fromhex(line).decode(errors="replace").strip()
        for line in reading.text.splitlines()
    )
    return {
        field: None if value in {"", "-"} else value
        for field, value in zip(files.END_FIELDS, values, strict=True)
    }


def log_idle(settings: Settings, host: Host, target: tuple[str, str]) -> bool:
    """Whether the run's log is absent or idle past the startup deadline."""
    name, owner = target
    minutes = -(-settings.launch_wait_seconds // 60)
    answer = shell(settings, host, remote_run.log_idle(name, minutes), Stdin(owner))
    return answer.strip() == "1"
