"""Find live Bazel servers from the host process table and Bazel metadata."""

import os
import re
import signal
import stat
import subprocess  # nosec B404
import sys
import time
from collections import defaultdict
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from tbhbdev.agent import process_group, runfiles
from tbhbdev.agent.model import Invalid
from tbhbdev.support import host_tools, polling

if TYPE_CHECKING:
    from collections.abc import Sequence

MEMORY_DISK = Path("/dev") / "shm"
_OUTPUT_BASE = re.compile(r" --output_base=(/.*?) --workspace_directory=")


@dataclass(frozen=True)
class Process:
    parent: int
    group: int
    command: str


@dataclass(frozen=True)
class Server:
    pid: int
    belongs: bool
    started: str
    # Processes below the server, each with its start identity.
    below: tuple[tuple[int, str], ...] = ()


def listing(uid: int) -> str:
    """Read numeric process IDs and argv on macOS and Linux."""
    try:
        return subprocess.check_output(  # nosec B603
            [
                host_tools.resolve("ps"),
                "-ww",
                "-u",
                str(uid),
                "-o",
                "uid=,pid=,ppid=,pgid=,args=",
            ],
            stderr=subprocess.DEVNULL,
            text=True,
            errors="replace",
            timeout=5,
        )
    except Invalid, OSError, subprocess.SubprocessError:
        return ""


def _processes(uid: int) -> dict[int, Process]:
    processes: dict[int, Process] = {}
    for line in listing(uid).splitlines():
        try:
            owner, pid, parent, group, command = line.split(maxsplit=4)
            if int(owner) == uid:
                processes[int(pid)] = Process(int(parent), int(group), command)
        except ValueError:
            continue
    return processes


def _children(processes: dict[int, Process]) -> defaultdict[int, list[int]]:
    children: defaultdict[int, list[int]] = defaultdict(list)
    for pid, process in processes.items():
        children[process.parent].append(pid)
    return children


def _descendants(children: defaultdict[int, list[int]], roots: list[int]) -> set[int]:
    pending = list(roots)
    owned = set(pending)
    while pending:
        for pid in children[pending.pop()]:
            if pid not in owned:
                owned.add(pid)
                pending.append(pid)
    return owned


def _run_pids(processes: dict[int, Process], group: int | None) -> set[int]:
    roots = [os.getpid()]
    roots.extend(pid for pid, p in processes.items() if p.group == group)
    return _descendants(_children(processes), roots)


def _below(
    children: defaultdict[int, list[int]], server: int
) -> tuple[tuple[int, str], ...]:
    tree = _descendants(children, [server]) - {server}
    starts = ((pid, process_group.leader_start(pid)) for pid in sorted(tree))
    return tuple((pid, started) for pid, started in starts if started is not None)


def pid_text(base: Path) -> str:
    return runfiles.read_owned(base / "server/server.pid.txt", 64, "Bazel PID").strip()


def matches_pid(base: Path, pid: int) -> bool:
    try:
        status = base.lstat()
        return (
            stat.S_ISDIR(status.st_mode)
            and status.st_uid == os.getuid()
            and pid_text(base) == str(pid)
        )
    except OSError, ValueError:
        return False


def _server_workspace(base: Path) -> Path | None:
    try:
        # Bazel writes NUL-separated argv here, preserving spaces in paths.
        args = runfiles.read_owned(base / "server/cmdline", 65536, "Bazel argv").split(
            "\0"
        )
    except OSError, ValueError:
        return None
    for arg in args:
        if arg.startswith("--workspace_directory=/"):
            workspace = Path(arg.removeprefix("--workspace_directory="))
            return workspace if ".." not in workspace.parts else None
    return None


def _scan(processes: dict[int, Process]) -> dict[Path, tuple[int, Path, str]]:
    servers: dict[Path, tuple[int, Path, str]] = {}
    for pid, process in processes.items():
        if not process.command.startswith("bazel("):
            continue
        match = _OUTPUT_BASE.search(process.command)
        if match is None:
            continue
        base = Path(match[1])
        if ".." in base.parts:
            continue
        if not matches_pid(base, pid):
            continue
        workspace = _server_workspace(base)
        started = process_group.leader_start(pid)
        if workspace is not None and started is not None:
            servers[base.resolve()] = (pid, workspace, started)
    return servers


def running() -> tuple[dict[Path, tuple[Server, Path]], tuple[str, ...]]:
    processes = _processes(os.getuid())
    found = _scan(processes).items()
    children = _children(processes)
    servers = {
        b: (Server(p, belongs=True, started=s, below=_below(children, p)), w)
        for b, (p, w, s) in found
    }
    return servers, tuple(p.command for p in processes.values())


def busy(base: Path, pid: int) -> bool:
    """Return whether a client is connected to the server; true if unreadable.

    A running command holds a connection to the server's command port for its
    whole length, while Bazel's lock file is only held as the command starts.
    """
    try:
        text = runfiles.read_owned(base / "server/command_port", 64, "Bazel port")
        port = int(text.strip().rsplit(":", 1)[-1])
        out = subprocess.run(  # nosec B603
            [
                host_tools.resolve("lsof"),
                *("-nP", "-a", "-p", str(pid), "-iTCP", "-sTCP:ESTABLISHED", "-Fn"),
            ],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=5,
            check=False,
        )
    except Invalid, OSError, ValueError, subprocess.SubprocessError:
        return True
    # lsof exits 1 when it finds nothing; any other failure leaves the server be.
    if out.returncode not in {0, 1}:
        return True
    return any(
        line.startswith("n") and line.split("->")[0].endswith(f":{port}")
        for line in out.stdout.splitlines()
        if "->" in line
    )


def names_output_base(commands: Sequence[str], base: Path) -> bool:
    """Return whether any process command line names BASE as its output base."""
    targets = dict.fromkeys((str(base), str(base.resolve())))
    patterns = tuple(
        re.compile(rf"(?:^|\s)--output_base(?:=|\s+){re.escape(p)}(?:/|\s|$)")
        for p in targets
    )
    return any(pat.search(cmd) for cmd in commands for pat in patterns)


def find(worktree: Path, group: int | None = None) -> dict[Path, Server]:
    processes = _processes(os.getuid())
    owned = _run_pids(processes, group)
    children = _children(processes)
    return {
        b: Server(
            pid,
            pid in owned or ws.is_relative_to(worktree),
            started,
            _below(children, pid),
        )
        for b, (pid, ws, started) in _scan(processes).items()
    }


def stop_tree(base: Path, server: Server, grace: float) -> tuple[str, int]:
    """Stop the server, then end the processes it started; count those ended."""
    running = process_group.leader_start(server.pid) == server.started
    result = stop(base, server)
    if not running or result != "exit_code=0":
        return result, 0
    live = _alive(list(server.below))
    total = len(live)

    def stopped() -> bool:
        nonlocal live
        live = _alive(live)
        return not live

    for number, delay in ((signal.SIGTERM, grace), (signal.SIGKILL, 0.2)):
        for pid, started in live:
            with suppress(OSError):
                _send(pid, started, number)
        polling.until(stopped, deadline=time.monotonic() + delay, interval=0.02)
    return result, total - len(live)


def stop(base: Path, server: Server) -> str:
    """Stop the identified process even when the server cannot handle RPCs."""
    if not matches_pid(base, server.pid):
        return "server changed"
    started = process_group.leader_start(server.pid)
    if started != server.started:
        return "exit_code=0" if started is None else "server changed"
    try:
        _send(server.pid, server.started, signal.SIGKILL)
    except ProcessLookupError:
        return "exit_code=0"
    except PermissionError:
        return "permission denied"
    for _ in range(10):
        if process_group.leader_start(server.pid) != server.started:
            return "exit_code=0"
        time.sleep(0.02)
    return "server alive"


def _alive(procs: list[tuple[int, str]]) -> list[tuple[int, str]]:
    return [(p, s) for p, s in procs if process_group.leader_start(p) == s]


def _send(pid: int, started: str, number: signal.Signals) -> None:
    if sys.platform != "linux":
        if process_group.leader_start(pid) == started:
            os.kill(pid, number)
        return
    fd = os.pidfd_open(pid)
    try:
        if process_group.leader_start(pid) == started:
            signal.pidfd_send_signal(fd, number)
    finally:
        os.close(fd)
