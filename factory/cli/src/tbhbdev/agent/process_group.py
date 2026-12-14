"""Launch and stop only groups created by this supervisor."""

import ctypes
import json
import multiprocessing
import os
import signal
import struct
import subprocess  # nosec B404
import sys
import time
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, cast

from tbhbdev.agent import runfiles
from tbhbdev.agent.decisions.run_state import Group, owns
from tbhbdev.agent.model import Invalid
from tbhbdev.agent.worktree import errors as worktree_errors
from tbhbdev.support import host_tools, polling

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from multiprocessing.connection import Connection
    from multiprocessing.process import BaseProcess
    from types import FrameType
    from typing import IO

    from tbhbdev.agent.runfiles import RunFiles

# proc_bsdinfo in Apple's sys/proc_info.h: two uint64 start fields at byte 120.
_BSD_SIZE = 136
_BSD_START = 120
_PROC_PIDTBSDINFO = 3
_ZOMBIE = 5
_MAX_PGID = 2**31 - 1


def boot_id() -> str:
    if sys.platform == "linux":
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    return subprocess.check_output(  # nosec B603 B607
        [host_tools.resolve("sysctl"), "-n", "kern.boottime"], text=True, timeout=5
    ).strip()


def _mac_start(pid: int) -> str | None:
    library = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
    buffer = ctypes.create_string_buffer(_BSD_SIZE)
    size = library.proc_pidinfo(pid, _PROC_PIDTBSDINFO, 0, buffer, _BSD_SIZE)
    if size != _BSD_SIZE or int.from_bytes(buffer[4:8], sys.byteorder) == _ZOMBIE:
        return None
    seconds, micros = struct.unpack_from("=QQ", buffer, _BSD_START)
    return f"{seconds}:{micros}"


def leader_start(pid: int) -> str | None:
    if sys.platform != "linux":
        return _mac_start(pid)
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    except FileNotFoundError:
        return None
    # The command may contain spaces and parentheses. Field 3 follows its last ).
    else:
        return None if fields[0] == "Z" else fields[19]


def identity(pgid: int) -> Group | None:
    start = leader_start(pgid)
    return None if start is None else Group(pgid, boot_id(), start)


def record(files: RunFiles, pgid: int) -> None:
    group = identity(pgid)
    if group is None:
        message = "run group leader exited before it could be recorded"
        raise Invalid(message)
    files.write("pgid", json.dumps(asdict(group)) + "\n")


def read_record(files: RunFiles) -> Group:
    data = runfiles.read_owned(files.path("pgid"), 4096, "run group record")
    try:
        group = Group(**json.loads(data))
    except TypeError, ValueError, RecursionError:
        message = "invalid command or run data"
        raise Invalid(message) from None
    if type(group.pgid) is not int or not 1 < group.pgid <= _MAX_PGID:
        message = "invalid run group ID"
        raise Invalid(message)
    return group


class StaleGroupError(Invalid):
    """The recorded process group no longer matches a live leader."""


def kill_recorded(files: RunFiles, recorded: Group) -> int:
    if not owns(recorded, identity(recorded.pgid)):
        message = "run group identity no longer matches"
        raise StaleGroupError(message)
    # Signal the owned group so the supervisor can record completion.
    if not stop_owned(files, recorded.pgid, 0):
        message = "cannot signal run group"
        raise Invalid(message)
    return 0


def alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _signal(pgid: int, number: signal.Signals) -> bool:
    """Return whether signalling was permitted; ESRCH is already stopped."""
    try:
        os.killpg(pgid, number)
    except ProcessLookupError:
        pass
    except PermissionError:
        return False
    return True


def stop_started(
    pgid: int,
    grace: float,
    reap: Callable[[], object] | None = None,
    report: Callable[[str], None] | None = None,
) -> bool:
    """Reap the leader and prove ESRCH, escalating even after an EPERM."""

    def stopped() -> bool:
        if reap is not None:
            reap()
        return not alive(pgid)

    for number, delay in ((signal.SIGTERM, grace), (signal.SIGKILL, 0.2)):
        try:
            if not _signal(pgid, number) and report is not None:
                report(f"permission denied sending {number.name} to run group\n")
            if polling.until(stopped, deadline=time.monotonic() + delay, interval=0.02):
                return True
        except OSError:
            continue
    return False


def unknown(files: RunFiles) -> None:
    files.uncertain = True
    for suffix, text in (
        ("phase", "unknown"),
        ("log", "run group stop unproven; phase unknown\n"),
    ):
        with suppress(OSError):
            files.write(suffix, text)


def stop_owned(
    files: RunFiles,
    pgid: int,
    grace: float,
    reap: Callable[[], object] | None = None,
) -> bool:
    try:
        stopped = (
            stop_started(pgid, grace, reap, lambda text: files.write("log", text))
            is not False
        )
    except OSError, Invalid:
        stopped = False
    if not stopped:
        unknown(files)
    return stopped


INTERRUPTS = (signal.SIGHUP, signal.SIGTERM, signal.SIGINT)


_CLEANUP: list[None] = []


def cleaning() -> bool:
    return bool(_CLEANUP)


@contextmanager
def ignore_signals() -> Generator[None]:
    # Mark cleanup before changing handlers: another thread can receive a signal.
    _CLEANUP.append(None)
    try:
        previous = {s: signal.signal(s, signal.SIG_IGN) for s in INTERRUPTS}
        try:
            yield
        finally:
            for number, handler in previous.items():
                signal.signal(number, handler)
    finally:
        _CLEANUP.pop()


@contextmanager
def defer_signals() -> Generator[None]:
    """Finish acquiring a child before delivering a supervisor interrupt.

    Caught handlers reset on exec, so the child inherits no blocked signals.
    """
    received: list[tuple[int, FrameType | None]] = []

    def receive(number: int, frame: FrameType | None) -> None:
        received.append((number, frame))

    previous = {s: signal.signal(s, receive) for s in INTERRUPTS}
    try:
        yield
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
        if received:
            number, frame = received[0]
            handler = previous[signal.Signals(number)]
            if callable(handler):
                handler(number, frame)


@dataclass(frozen=True)
class Launch:
    command: tuple[str, ...]
    env: dict[str, str]
    cwd: str
    streams: tuple[IO[str] | int | None, IO[str] | int | None, IO[str] | int | None]


def launch(
    command: tuple[str, ...],
    *,
    env: dict[str, str],
    cwd: str,
    streams: tuple[IO[str] | int | None, IO[str] | int | None, IO[str] | int | None],
) -> subprocess.Popen[str]:
    """Pass the exact policy environment and give the harness its own group."""
    return launch_owned(Launch(command, env, cwd, streams))


def launch_owned(
    spec: Launch, *, started: Callable[[subprocess.Popen[str]], None] | None = None
) -> subprocess.Popen[str]:
    """Transfer cleanup ownership as soon as a child starts."""
    stdin, stdout, stderr = spec.streams
    child = None
    try:
        with defer_signals():
            child = subprocess.Popen(  # nosec B603 -- argv builder fixes the harness name
                spec.command,
                env=spec.env,
                cwd=spec.cwd,
                stdin=stdin,
                stdout=stdout,
                stderr=stderr,
                text=True,
                start_new_session=True,
            )
            if started is not None:
                started(child)
    except BaseException:
        if child is not None and started is None:
            with ignore_signals():
                if stop_started(child.pid, 0, child.poll) is not False:
                    child.wait()
        raise
    else:
        return child


_FAILURE_TYPES: dict[str, type[OSError | ValueError | subprocess.SubprocessError]] = {
    "invalid": Invalid,
    "os": OSError,
    "value": ValueError,
    "subprocess": subprocess.SubprocessError,
}


def prepare_child(connection: Connection, operation: Callable[[], object]) -> None:
    os.setpgid(0, 0)
    signal.signal(signal.SIGHUP, signal.SIG_DFL)
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    connection.send(None)
    connection.recv()
    try:
        connection.send((True, operation()))
    except Invalid as exc:
        connection.send((False, (worktree_errors.preparation_category(exc), str(exc))))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        # Third-party errors can contain credentials. Send no exception text.
        connection.send((False, (worktree_errors.preparation_category(exc), None)))
    finally:
        connection.close()


def worker_pid(worker: BaseProcess) -> int:
    pid = worker.pid
    if pid is None:
        message = "setup worker has not started"
        raise Invalid(message)
    return pid


def prepare[Result](
    operation: Callable[[], Result],
    files: RunFiles,
    deadline: float,
    grace: float,
    *,
    clock: Callable[[], float] = time.monotonic,
) -> Result:
    """Bound all setup, including blocking library reads, by one deadline.

    A setup worker leads the recorded group so stopping a hung library read
    leaves the supervisor alive to write rc. A pipe carries results in memory.
    """
    context = multiprocessing.get_context("fork")
    parent, child = context.Pipe()
    worker = context.Process(target=prepare_child, args=(child, operation))
    worker.start()
    pid = worker_pid(worker)
    child.close()
    owned_group: int | None = None
    try:
        if not parent.poll(max(0, deadline - clock())):
            raise TimeoutError
        parent.recv()
        owned_group = pid
        record(files, pid)
        parent.send(None)
        if not parent.poll(max(0, deadline - clock())):
            raise TimeoutError
        ok, result = parent.recv()
        if not ok:
            category, detail = result
            message = (
                detail
                or "run preparation failed; check the clone and credential references"
            )
            failure = _FAILURE_TYPES.get(category, Invalid)
            raise failure(message)
        return cast("Result", result)
    finally:
        with ignore_signals():
            parent.close()
            if owned_group is not None and worker.exitcode is None:
                stop_owned(files, owned_group, grace, worker.is_alive)
            worker.join(timeout=grace)
            try:
                if worker.is_alive():
                    worker.kill()
                    worker.join(timeout=grace)
                worker.close()
            except OSError, ValueError:
                unknown(files)
