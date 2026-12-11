"""Process groups are exercised in isolated supervisors, including a real PTY."""

import ctypes
import json
import multiprocessing
import os
import signal
import struct
import subprocess
import sys
import textwrap
import time
from pathlib import Path
from typing import TYPE_CHECKING, cast
from unittest.mock import Mock

import pytest

from tbhbdev.agent import process_group as groups
from tbhbdev.agent import runfiles
from tbhbdev.agent.decisions.run_state import Group
from tbhbdev.agent.model import Invalid
from tbhbdev.agent.worktree import errors as worktree_errors
from tbhbdev.support import host_tools
from tbhbdev.testing.builders.agent_host_example import constant

if TYPE_CHECKING:
    from collections.abc import Callable
    from multiprocessing.connection import Connection
    from multiprocessing.process import BaseProcess


def probe(code: str, *args: str) -> None:
    result = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(code), *args],
        capture_output=True,
        check=False,
        text=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_group_stop_reaps_a_forked_child() -> None:
    probe("""\
        import os, signal, subprocess, sys
        from tbhbdev.agent import process_group as g
        g.boot_id = lambda: "example-boot"

        stub = "\\n".join([
            "import os, signal, sys",
            "child = os.fork()",
            "if child == 0:",
            "    signal.pause()",
            "else:",
            "    def finish(number, frame):",
            "        os.waitpid(child, 0)",
            "        sys.exit(0)",
            "    signal.signal(signal.SIGTERM, finish)",
            "    print(child, flush=True)",
            "    signal.pause()",
        ])
        child = g.launch(
            (sys.executable, "-c", stub),
            env={},
            cwd="/",
            streams=(None, subprocess.PIPE, subprocess.PIPE),
        )
        try:
            descendant = int(child.stdout.readline())
            assert os.getsid(child.pid) == child.pid
            assert os.getpgid(child.pid) == child.pid
            assert g.identity(child.pid).pgid == child.pid
            assert g.alive(child.pid)
            g.stop_started(child.pid, 0.2, child.poll)
            child.communicate(timeout=5)
            assert child.returncode == 0
            try:
                os.kill(descendant, 0)
            except ProcessLookupError:
                pass
            else:
                raise AssertionError("child survived")
            assert not g.alive(child.pid)
            assert g.identity(child.pid) is None
            g.stop_started(child.pid, 0)
        finally:
            if child.poll() is None:
                g.stop_started(child.pid, 0)
            child.communicate(timeout=5)
    """)


def test_group_stop_escalates() -> None:
    probe("""\
        import subprocess, sys
        from tbhbdev.agent import process_group as g

        child = g.launch(
            (
                sys.executable,
                "-c",
                (
                    "import signal; signal.signal(signal.SIGTERM, sig"
                    "nal.SIG_IGN); print('ready', flush=True); signal"
                    ".pause()"
                ),
            ),
            env={},
            cwd="/",
            streams=(None, subprocess.PIPE, None),
        )
        assert child.stdout.readline() == "ready\\n"
        g.stop_started(child.pid, 0.05, child.poll)
        assert child.wait(timeout=5) == -9
    """)


def test_linux_identity_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    values = {
        "/proc/sys/kernel/random/boot_id": "boot-example\n",
        "/proc/23/stat": "23 (a name ) with parentheses) S "
        + " ".join(str(n) for n in range(4, 23)),
    }

    def read(path: Path) -> str:
        if str(path) not in values:
            raise FileNotFoundError
        return values[str(path)]

    monkeypatch.setattr(Path, "read_text", read)
    assert groups.boot_id() == "boot-example"
    assert groups.leader_start(23) == "22"
    assert groups.identity(23) == Group(23, "boot-example", "22")
    assert groups.leader_start(24) is None
    assert groups.identity(24) is None
    values["/proc/23/stat"] = values["/proc/23/stat"].replace(") S ", ") Z ")
    assert groups.leader_start(23) is None


@pytest.mark.parametrize("seconds", [42, 2**63 + 42])
@pytest.mark.parametrize(
    ("size", "status", "wanted"),
    [(136, 2, "42:17"), (0, 2, None), (135, 2, None), (136, 5, None)],
)
def test_mac_identity(
    size: int,
    status: int,
    wanted: str | None,
    seconds: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Library:
        def proc_pidinfo(
            self,
            pid: int,
            flavor: int,
            arg: int,
            buffer: ctypes.Array[ctypes.c_char],
            length: int,
        ) -> int:
            assert (pid, flavor, arg, length) == (23, 3, 0, 136)
            struct.pack_into("=I", buffer, 4, status)
            buffer[8] = b"\xff"
            struct.pack_into("=QQ", buffer, 120, seconds, 17)
            return size

    def library(path: str, *, use_errno: bool) -> Library:
        assert path == "/usr/lib/libproc.dylib"
        assert use_errno is True
        return Library()

    monkeypatch.setattr(ctypes, "CDLL", library)
    monkeypatch.setattr(sys, "platform", "darwin")
    assert groups.leader_start(23) == (None if wanted is None else f"{seconds}:17")


def test_mac_boot_id(monkeypatch: pytest.MonkeyPatch) -> None:
    def output(command: list[str], *, text: bool, timeout: int) -> str:
        assert command == [host_tools.resolve("sysctl"), "-n", "kern.boottime"]
        assert text is True
        assert timeout == 5
        return " boot-example \n"

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(subprocess, "check_output", output)
    assert groups.boot_id() == "boot-example"


def test_record_missing_leader(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(_pid: int) -> None:
        return None

    monkeypatch.setattr(groups, "identity", missing)
    with pytest.raises(Invalid) as caught:
        groups.record(runfiles.RunFiles(tmp_path, "example"), 23)
    assert str(caught.value) == "run group leader exited before it could be recorded"


def test_prepare_success_and_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(groups, "boot_id", constant("example-boot"))
    files = runfiles.RunFiles(tmp_path, "example")
    assert (
        groups.prepare(lambda: "prepared", files, time.monotonic() + 5, 0) == "prepared"
    )
    assert files.path("pgid").exists()

    def invalid() -> None:
        message = "safe preparation error"
        raise Invalid(message)

    with pytest.raises(Invalid, match=r"^safe preparation error$"):
        groups.prepare(invalid, files, time.monotonic() + 5, 0)

    def failed() -> None:
        message = "marker-credential-value"
        raise OSError(message)

    with pytest.raises(
        OSError,
        match=r"^run preparation failed; check the clone and credential references$",
    ):
        groups.prepare(failed, files, time.monotonic() + 5, 0)


def test_prepare_deadline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(groups, "boot_id", constant("example-boot"))
    files = runfiles.RunFiles(tmp_path, "example")
    waiting = multiprocessing.get_context("fork").Event()
    deadline = time.monotonic() + 5

    def block() -> None:
        waiting.set()
        signal.pause()

    def clock() -> float:
        if not files.path("pgid").exists():
            return time.monotonic()
        assert waiting.wait(5)
        return deadline

    with pytest.raises(TimeoutError):
        groups.prepare(block, files, deadline, 0, clock=clock)
    group = json.loads(files.path("pgid").read_text())["pgid"]
    assert not groups.alive(group)


@pytest.mark.parametrize(
    ("outcome", "expected"),
    [
        ("success", (True, "prepared")),
        ("invalid", (False, ("invalid", "safe error"))),
        (
            "preparation-subprocess",
            (False, ("subprocess", "safe git error")),
        ),
        ("os", (False, ("os", None))),
        ("value", (False, ("value", None))),
        ("subprocess", (False, ("subprocess", None))),
    ],
)
def test_setup_worker_protocol(
    monkeypatch: pytest.MonkeyPatch, outcome: str, expected: object
) -> None:
    events: list[object] = []

    class FakeConnection:
        def send(self, value: object) -> None:
            events.append(value)

        def recv(self) -> None:
            events.append("acknowledged")

        def close(self) -> None:
            events.append("closed")

    def set_group(pid: int, group: int) -> None:
        assert (pid, group) == (0, 0)
        events.append("group")

    def handler(number: int, value: object) -> None:
        assert number in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT)
        assert value == signal.SIG_DFL

    def operation() -> str:
        if outcome == "invalid":
            message = "safe error"
            raise Invalid(message)
        if outcome == "preparation-subprocess":
            message = "safe git error"
            raise worktree_errors.PreparationError(message, category="subprocess")
        if outcome == "os":
            message = "unprinted-marker"
            raise OSError(message)
        if outcome == "value":
            message = "unprinted-marker"
            raise ValueError(message)
        if outcome == "subprocess":
            raise subprocess.CalledProcessError(1, "cmd", stderr="unprinted-marker")
        return "prepared"

    monkeypatch.setattr(os, "setpgid", set_group)
    monkeypatch.setattr(signal, "signal", handler)
    groups.prepare_child(cast("Connection", FakeConnection()), operation)
    assert events == ["group", None, "acknowledged", expected, "closed"]
    assert "unprinted-marker" not in repr(events)


@pytest.mark.parametrize(
    "case",
    [
        ("invalid", "safe error", Invalid, "safe error"),
        ("os", "safe os error", OSError, "safe os error"),
        ("value", "safe value error", ValueError, "safe value error"),
        (
            "subprocess",
            "safe git error",
            subprocess.SubprocessError,
            "safe git error",
        ),
        (
            "os",
            None,
            OSError,
            "run preparation failed; check the clone and credential references",
        ),
        (
            "value",
            None,
            ValueError,
            "run preparation failed; check the clone and credential references",
        ),
        (
            "subprocess",
            None,
            subprocess.SubprocessError,
            "run preparation failed; check the clone and credential references",
        ),
    ],
)
def test_prepare_reconstructs_tagged_exception_categories(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: tuple[str, str | None, type[Exception], str],
) -> None:
    category, detail, expected_type, expected_message = case
    values = iter([None, (False, (category, detail))])

    class Connection:
        def poll(self, _timeout: float) -> bool:
            return True

        def recv(self) -> object:
            return next(values)

        def send(self, _value: object) -> None:
            return None

        def close(self) -> None:
            return None

    worker = SetupWorker(reaped=True, events=[])

    class Context:
        def pipe(self) -> tuple[Connection, Connection]:
            return Connection(), Connection()

        def process(self, **_kwargs: object) -> SetupWorker:
            return worker

        Pipe = pipe
        Process = process

    monkeypatch.setattr(multiprocessing, "get_context", constant(Context()))
    monkeypatch.setattr(groups, "identity", constant(Group(23, "boot", "42")))
    files = runfiles.RunFiles(tmp_path, "example")
    with pytest.raises(expected_type) as caught:
        groups.prepare(lambda: None, files, 10, 0.25, clock=constant(2))
    assert type(caught.value) is expected_type
    assert str(caught.value) == expected_message


@pytest.mark.parametrize(
    "outcome", ["ready-timeout", "result-timeout", "success", "invalid", "error"]
)
@pytest.mark.parametrize("remaining", [-1, 8])
@pytest.mark.parametrize("reaped", [False, True, "kill-denied", "killed"])
def test_setup_parent_deadline_and_cleanup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    outcome: str,
    remaining: int,
    reaped: bool | str,
) -> None:
    events: list[object] = []
    polls = iter([outcome != "ready-timeout", outcome != "result-timeout"])
    values = iter(
        [
            None,
            (
                outcome == "success",
                "prepared"
                if outcome == "success"
                else (
                    ("invalid", "safe error") if outcome == "invalid" else ("os", None)
                ),
            ),
        ]
    )

    class Connection:
        def poll(self, timeout: float) -> bool:
            assert timeout == max(0, remaining)
            return next(polls)

        def recv(self) -> object:
            return next(values)

        def send(self, value: object) -> None:
            assert value is None

        def close(self) -> None:
            events.append("connection-closed")

    worker = SetupWorker(reaped, events)
    connections = Connection(), Connection()

    def operation() -> None:
        return None

    class Context:
        def pipe(self) -> tuple[Connection, Connection]:
            return connections

        def process(self, **kwargs: object) -> SetupWorker:
            assert kwargs == {
                "target": groups.prepare_child,
                "args": (connections[1], operation),
            }
            return worker

        Pipe = pipe
        Process = process

    def context(method: str) -> Context:
        assert method == "fork"
        return Context()

    def identity(pid: int) -> Group:
        assert pid == 23
        return Group(pid, "boot", "42")

    def stop(
        owned: runfiles.RunFiles,
        pid: int,
        grace: float,
        reap: Callable[[], object] | None = None,
    ) -> None:
        assert owned is files
        assert (pid, grace) == (23, 0.25)
        assert reap == worker.is_alive
        events.append("stopped")

    monkeypatch.setattr(multiprocessing, "get_context", context)
    monkeypatch.setattr(groups, "identity", identity)
    monkeypatch.setattr(groups, "stop_owned", stop)
    files = runfiles.RunFiles(tmp_path, "example")
    clock = constant(2)
    if outcome == "success":
        assert (
            groups.prepare(operation, files, 2 + remaining, 0.25, clock=clock)
            == "prepared"
        )
    elif outcome.endswith("timeout"):
        with pytest.raises(TimeoutError):
            groups.prepare(operation, files, 2 + remaining, 0.25, clock=clock)
    else:
        expected_error = Invalid if outcome == "invalid" else OSError
        with pytest.raises(expected_error, match=f"^{setup_failure_message(outcome)}$"):
            groups.prepare(operation, files, 2 + remaining, 0.25, clock=clock)
    assert events == setup_events(reaped, outcome)
    assert files.uncertain is (reaped == "kill-denied")
    assert files.path("pgid").exists() is (outcome != "ready-timeout")
    if outcome != "ready-timeout":
        assert "example.pgid" in {p.name for p in tmp_path.iterdir()}
        assert files.path("pgid").read_text() == (
            '{"pgid": 23, "boot": "boot", "start": "42"}\n'
        )


def test_stop_absent_group_and_liveness(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []

    def signal_group(pgid: int, number: int) -> None:
        assert pgid == 23
        calls.append(number)
        raise ProcessLookupError

    monkeypatch.setattr(os, "killpg", signal_group)
    assert groups.alive(23) is False
    groups.stop_started(23, 0)
    assert calls == [0, signal.SIGTERM, 0]


def test_launch_assigns_group_streams_and_exact_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[object] = []
    environment = {"PATH": "/example/bin", "EXAMPLE": "value"}
    streams = (subprocess.PIPE, subprocess.DEVNULL, subprocess.STDOUT)

    class Child:
        pid = 23

    child = Child()

    def spawn(command: tuple[str, ...], **kwargs: object) -> Child:
        assert command == ("example", "argument")
        assert kwargs == {
            "env": environment,
            "cwd": "/example/worktree",
            "stdin": subprocess.PIPE,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.STDOUT,
            "text": True,
            "start_new_session": True,
        }
        assert kwargs["env"] is environment
        events.append("spawn")
        return child

    monkeypatch.setattr(subprocess, "Popen", spawn)
    assert (
        groups.launch(
            ("example", "argument"),
            env=environment,
            cwd="/example/worktree",
            streams=streams,
        )
        is child
    )
    assert events == ["spawn"]


@pytest.mark.parametrize("released", [False, True])
def test_stop_grace_deadline_and_signal_order(
    monkeypatch: pytest.MonkeyPatch, released: bool
) -> None:
    events: list[object] = []
    ticks = iter((10, 10.1, 10.5, 10.6))

    def clock() -> float:
        return next(ticks)

    def alive(group: int) -> bool:
        assert group == 23
        return signal.SIGKILL not in events and not (released and "sleep" in events)

    def pause(duration: float) -> None:
        assert duration == 0.02
        assert "sleep" not in events
        events.append("sleep")

    def signal_group(group: int, number: int) -> None:
        assert group == 23
        events.append(number)

    monkeypatch.setattr(time, "monotonic", clock)
    monkeypatch.setattr(time, "sleep", pause)
    monkeypatch.setattr(groups, "alive", alive)
    monkeypatch.setattr(os, "killpg", signal_group)
    assert groups.stop_started(23, 0.5) is True
    assert events == [signal.SIGTERM, "sleep", *([] if released else [signal.SIGKILL])]


def test_existing_group_is_alive(monkeypatch: pytest.MonkeyPatch) -> None:
    def signal_group(group: int, number: int) -> None:
        assert (group, number) == (23, 0)

    monkeypatch.setattr(os, "killpg", signal_group)
    assert groups.alive(23) is True


@pytest.mark.parametrize("pid", [None, 23])
def test_worker_pid_requires_a_started_worker(pid: int | None) -> None:
    class Worker:
        def __init__(self) -> None:
            self.pid = pid

    worker = cast("BaseProcess", Worker())
    if pid is None:
        with pytest.raises(Invalid, match=r"^setup worker has not started$"):
            groups.worker_pid(worker)
    else:
        assert groups.worker_pid(worker) == 23


@pytest.mark.parametrize("reaped", [False, True])
def test_prepare_before_setpgid_is_bounded_and_never_signals_reaped_pid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reaped: bool
) -> None:
    waiting = multiprocessing.get_context("fork").Event()
    deadline = time.monotonic() + 5

    def delayed(_connection: object, _operation: object) -> None:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        waiting.set()
        signal.pause()

    def expire() -> float:
        assert waiting.wait(5)
        return deadline

    if reaped:

        def exited(_connection: object, _operation: object) -> None:
            return None

        monkeypatch.setattr(groups, "prepare_child", exited)
    else:
        monkeypatch.setattr(groups, "prepare_child", delayed)
    files = runfiles.RunFiles(tmp_path, "example")
    started = time.monotonic()
    with pytest.raises(EOFError if reaped else TimeoutError):
        groups.prepare(
            lambda: None, files, deadline, 0, clock=time.monotonic if reaped else expire
        )
    assert time.monotonic() - started < 3


def test_deferred_ignored_signal_does_not_interrupt() -> None:
    with groups.ignore_signals(), groups.defer_signals():
        os.kill(os.getpid(), signal.SIGTERM)


def test_failed_spawn_has_no_group_to_stop(monkeypatch: pytest.MonkeyPatch) -> None:
    def spawn(*_args: object, **_kwargs: object) -> None:
        raise OSError

    monkeypatch.setattr(subprocess, "Popen", spawn)
    with pytest.raises(OSError, match=r"^$"):
        groups.launch(("example",), env={}, cwd="/", streams=(None, None, None))


@pytest.mark.parametrize("stopped", [False, True])
def test_interrupted_spawn_cleans_up_before_returning_the_child(
    monkeypatch: pytest.MonkeyPatch, *, stopped: bool
) -> None:
    class Child:
        pid = 23

        def __init__(self) -> None:
            self.wait = Mock()

        def poll(self) -> int | None:
            return None

    child = Child()
    stop = Mock(return_value=stopped)

    def spawn(*_args: object, **_kwargs: object) -> Child:
        os.kill(os.getpid(), signal.SIGTERM)
        return child

    def interrupt(_number: int, _frame: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(subprocess, "Popen", spawn)
    monkeypatch.setattr(groups, "stop_started", stop)
    previous = signal.signal(signal.SIGTERM, interrupt)
    try:
        with pytest.raises(KeyboardInterrupt):
            groups.launch(("example",), env={}, cwd="/", streams=(None, None, None))
    finally:
        signal.signal(signal.SIGTERM, previous)
    stop.assert_called_once_with(child.pid, 0, child.poll)
    assert child.wait.call_count == int(stopped)


def test_cleanup_handler_installation_cannot_be_interrupted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = signal.signal
    previous = {s: signal.getsignal(s) for s in groups.INTERRUPTS}
    events: list[str] = []

    def unexpected(_number: int, _frame: object) -> None:
        assert groups.cleaning() is True

    def install(
        number: int, value: int | Callable[[int, object], None] | None
    ) -> object:
        result = original(number, value)
        if number == signal.SIGHUP and value == signal.SIG_IGN:
            os.kill(os.getpid(), signal.SIGTERM)
        return result

    try:
        for number in previous:
            original(number, unexpected)
        monkeypatch.setattr(signal, "signal", install)
        with groups.ignore_signals():
            events.append("cleanup")
        assert events == ["cleanup"]
        assert groups.cleaning() is False
    finally:
        for number, handler in previous.items():
            original(number, handler)


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_permission_denial_never_means_stopped(
    monkeypatch: pytest.MonkeyPatch, platform: str
) -> None:
    monkeypatch.setattr(sys, "platform", platform)
    signals: list[int] = []

    def denied(_pgid: int, number: int) -> None:
        signals.append(number)
        raise PermissionError

    monkeypatch.setattr(os, "killpg", denied)
    monkeypatch.setattr(time, "sleep", constant(None))
    ticks = iter((10, 11, 12, 13))
    monkeypatch.setattr(time, "monotonic", lambda: next(ticks))
    assert groups.alive(23) is True
    assert groups.stop_started(23, 0) is False
    assert signal.SIGKILL in signals


def test_sigkill_must_be_verified(monkeypatch: pytest.MonkeyPatch) -> None:
    ticks = iter((10, 11, 12, 12.1, 12.2))
    monkeypatch.setattr(time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(groups, "alive", constant(value=True))
    signals: list[tuple[int, int]] = []
    sleeps: list[float] = []

    def pause(duration: float) -> None:
        sleeps.append(duration)
        assert sleeps == [0.02]

    def send(pgid: int, number: int) -> None:
        signals.append((pgid, number))
        if number == signal.SIGKILL:
            raise PermissionError

    monkeypatch.setattr(os, "killpg", send)
    monkeypatch.setattr(time, "sleep", pause)
    assert groups.stop_started(23, 0) is False
    assert signals == [(23, signal.SIGTERM), (23, signal.SIGKILL)]
    assert sleeps == [0.02]


@pytest.mark.parametrize("error", [PermissionError, Invalid])
def test_unproven_stop_records_unknown_without_raising(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: type[Exception]
) -> None:
    files = runfiles.RunFiles(tmp_path, "example")
    writes: list[tuple[str, str]] = []
    original = files.write

    def write(suffix: str, text: str) -> None:
        writes.append((suffix, text))
        original(suffix, text)

    monkeypatch.setattr(files, "write", write)

    def stop(pgid: int, grace: float, *_args: object) -> None:
        assert (pgid, grace) == (23, 0.25)
        raise error

    monkeypatch.setattr(groups, "stop_started", stop)
    assert groups.stop_owned(files, 23, 0.25) is False
    assert files.path("phase").read_text() == "unknown"
    assert {p.suffix for p in tmp_path.glob("example.*")} == {".phase", ".log"}
    assert not files.path("exit_code").exists()
    assert writes == [
        ("phase", "unknown"),
        ("log", "run group stop unproven; phase unknown\n"),
    ]


def test_reap_continues_after_permission_denial(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reaped: list[bool] = []
    signals: list[int] = []
    reports: list[str] = []

    def send(pgid: int, number: int) -> None:
        assert pgid == 23
        signals.append(number)
        if number == 0 and len(reaped) == 2:
            raise ProcessLookupError
        raise PermissionError

    def poll() -> None:
        reaped.append(True)

    monkeypatch.setattr(os, "killpg", send)
    ticks = iter((0, 0, 0, 0.2))
    monkeypatch.setattr(time, "monotonic", lambda: next(ticks))
    assert groups.stop_started(23, 0, poll, reports.append) is True
    assert signals == [signal.SIGTERM, 0, signal.SIGKILL, 0]
    assert reaped == [True, True]
    assert reports == [
        "permission denied sending SIGTERM to run group\n",
        "permission denied sending SIGKILL to run group\n",
    ]


def test_signal_errors_still_attempt_kill(monkeypatch: pytest.MonkeyPatch) -> None:
    signals: list[int] = []

    def failed(_pgid: int, number: int) -> None:
        signals.append(number)
        raise OSError

    monkeypatch.setattr(os, "killpg", failed)
    assert groups.stop_started(23, 0) is False
    assert signals == [signal.SIGTERM, signal.SIGKILL]


def test_permitted_stop_reports_no_permission_warning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def send(pgid: int, number: int) -> None:
        assert pgid == 23
        if number == 0:
            raise ProcessLookupError
        assert number == signal.SIGTERM

    reports: list[str] = []
    monkeypatch.setattr(os, "killpg", send)
    assert groups.stop_started(23, 0, report=reports.append) is True
    assert reports == []


@pytest.mark.parametrize("stopped", [False, True])
def test_owned_stop_passes_reaping_and_appends_signal_reports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stopped: bool
) -> None:
    files = runfiles.RunFiles(tmp_path, "example")
    writes: list[tuple[str, str]] = []
    original = files.write

    def reap() -> None:
        return None

    def write(suffix: str, text: str) -> None:
        writes.append((suffix, text))
        original(suffix, text)

    def stop(
        pgid: int,
        grace: float,
        poll: Callable[[], object] | None = None,
        report: Callable[[str], None] | None = None,
    ) -> bool:
        assert (pgid, grace) == (23, 0.25)
        assert poll is reap
        assert report is not None
        report("first signal\n")
        report("second signal\n")
        return stopped

    monkeypatch.setattr(groups, "stop_started", stop)
    monkeypatch.setattr(files, "write", write)
    assert groups.stop_owned(files, 23, 0.25, reap) is stopped
    assert writes[:2] == [("log", "first signal\n"), ("log", "second signal\n")]
    assert files.path("log").read_text().startswith("first signal\nsecond signal\n")
    assert files.uncertain is (not stopped)


@pytest.mark.parametrize("failure", ["phase", "log"])
def test_unknown_record_errors_do_not_escape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    files = runfiles.RunFiles(tmp_path, "example")
    writes: list[str] = []

    def write(suffix: str, _text: str) -> None:
        writes.append(suffix)
        if suffix == failure:
            raise OSError

    monkeypatch.setattr(files, "write", write)
    groups.unknown(files)
    assert writes == ["phase", "log"]
    assert files.uncertain is True


def setup_failure_message(outcome: str) -> str:
    return (
        "safe error"
        if outcome == "invalid"
        else "run preparation failed; check the clone and credential references"
    )


def setup_events(reaped: bool | str, outcome: str) -> list[object]:
    return [
        "started",
        "connection-closed",
        "connection-closed",
        *([] if reaped is True or outcome == "ready-timeout" else ["stopped"]),
        ("joined", 0.25),
        *(["killed", ("joined", 0.25)] if reaped == "killed" else []),
        *([] if reaped == "kill-denied" else ["worker-closed"]),
    ]


def deny_worker_kill() -> None:
    raise PermissionError


class SetupWorker:
    pid = 23

    def __init__(self, reaped: bool | str, events: list[object]) -> None:
        self.reaped = reaped
        self.events = events
        self.exitcode: int | None = 0 if reaped is True else None

    def is_alive(self) -> bool:
        return self.reaped in ("kill-denied", "killed")

    def kill(self) -> None:
        if self.reaped == "kill-denied":
            deny_worker_kill()
        self.events.append("killed")

    def start(self) -> None:
        self.events.append("started")

    def join(self, timeout: float | None = None) -> None:
        assert timeout == 0.25
        self.events.append(("joined", timeout))

    def close(self) -> None:
        self.events.append("worker-closed")
