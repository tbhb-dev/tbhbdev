"""Stop Bazel servers that belong to a finished run."""

import dataclasses
import getpass
import hashlib
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest

from tbhbdev.agent import bazel_servers, process_group
from tbhbdev.agent.run_host import bazel_shutdown as host_bazel_shutdown
from tbhbdev.agent.run_host import completion as host_completion
from tbhbdev.testing.builders.agent_host_example import constant, make_run

if TYPE_CHECKING:
    from collections.abc import Callable

    from pytest_mock import MockerFixture

    from tbhbdev.agent.run_host import state

    type _BazelRun = Callable[..., tuple[state.Run, state.Prepared]]

__all__ = ["pytestmark"]

pytestmark = pytest.mark.usefixtures("host_run")


def server_row(base: Path, workspace: Path, pid: int, parent: int, group: int) -> str:
    directory = base / "server"
    directory.mkdir(parents=True)
    (directory / "server.pid.txt").write_text(f"{pid}\n")
    (directory / "cmdline").write_text(
        f"bazel(workspace)\0--output_base={base}\0--workspace_directory={workspace}"
    )
    return (
        f"{os.getuid()} {pid} {parent} {group} bazel(workspace) "
        f"--output_base={base} --workspace_directory={workspace} --flag=value"
    )


def bazel_base(run: state.Run, worktree: Path) -> Path:
    name = hashlib.md5(
        os.path.realpath(worktree).encode(), usedforsecurity=False
    ).hexdigest()
    return run.home / ".cache/bazel" / f"_bazel_{getpass.getuser()}" / name


def test_shutdown_bazel_discovers_and_stops_only_the_runs_servers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    bazel_run: _BazelRun,
) -> None:
    run, prepared = bazel_run(tmp_path)
    worktree = Path(prepared.paths.worktree).resolve()
    nested = worktree / ".worktrees" / "nested --checkout"
    nested.mkdir(parents=True)
    sibling = worktree.with_name("worktree-other")
    sibling.mkdir()
    recorded = prepared.bases[0]
    other = bazel_base(run, sibling)
    prepared = dataclasses.replace(prepared, bases=(*prepared.bases, other))
    base = bazel_base(run, nested)
    memory = tmp_path / "memory"
    monkeypatch.setattr(bazel_servers, "MEMORY_DISK", memory)
    descendant = memory / "nested" / "custom base"
    grouped, foreign = tmp_path / "grouped", tmp_path / "foreign"
    uid, supervisor = os.getuid(), os.getpid()
    group = supervisor + 100
    rows = [
        "malformed row",
        f"{uid} {group} {supervisor} {group} harness",
        f"{uid} {group + 1} {group} {group + 1} shell",
        server_row(recorded, worktree, group + 2, 1, 1),
        server_row(base, nested, group + 3, 1, 1),
        server_row(descendant, sibling / "removed", group + 4, group + 1, 1),
        server_row(grouped, sibling, group + 5, 1, group),
        server_row(other, sibling, group + 6, 1, 1),
        server_row(foreign, nested, group + 7, group, group).replace(
            f"{uid} ", f"{uid + 1} ", 1
        ),
    ]
    mocker.patch.object(
        bazel_servers, "listing", autospec=True, return_value="\n".join(rows)
    )
    monkeypatch.setattr(bazel_servers, "sys", SimpleNamespace(platform="darwin"))
    killed: list[int] = []

    def leader_start(pid: int) -> str | None:
        return None if pid in killed else "start"

    monkeypatch.setattr(process_group, "leader_start", leader_start)

    def kill(pid: int, number: int) -> None:
        if number == signal.SIGKILL:
            killed.append(pid)
        else:
            raise ProcessLookupError

    monkeypatch.setattr(os, "kill", kill)
    snapshot = bazel_servers.find(worktree, group)
    snapshot.pop(base)
    run.bazel_shutdown = host_bazel_shutdown.shutdown_bazel(
        run, prepared, servers=snapshot
    )
    assert host_completion.finish(run, prepared, None, 7) == 7
    assert sorted(killed) == list(range(group + 2, group + 6))
    assert all(not path.exists() for path in (recorded, base, descendant))
    assert all(path.is_dir() for path in (grouped, other, foreign))


@pytest.mark.parametrize("available", [False, True])
def test_shutdown_bazel_uses_recorded_bases_without_listed_servers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    available: bool,
    bazel_run: _BazelRun,
) -> None:
    run, prepared = bazel_run(tmp_path, create_base=True)
    base = prepared.bases[0]

    def listing(command: list[str], **options: object) -> str:
        assert Path(command[0]).name == "ps"
        assert command[1:] == [
            "-ww",
            "-u",
            str(os.getuid()),
            "-o",
            "uid=,pid=,ppid=,pgid=,args=",
        ]
        assert options["timeout"] == 5
        if available:
            return ""
        raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(subprocess, "check_output", listing)
    assert list(host_bazel_shutdown.shutdown_bazel(run, prepared)) == [base]


def test_timed_out_run_kills_bazel_and_removes_its_output_base(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    bazel_run: _BazelRun,
) -> None:
    run, prepared = bazel_run(tmp_path)
    base = prepared.bases[0]
    workspace = Path(prepared.paths.worktree)
    client = Mock(side_effect=subprocess.TimeoutExpired("bazel", 60))
    monkeypatch.setattr(subprocess, "run", client)
    with subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(300)"]
    ) as process:
        try:
            row = server_row(base, workspace, process.pid, os.getpid(), os.getpgrp())
            mocker.patch.object(
                bazel_servers, "listing", autospec=True, return_value=row
            )
            assert host_completion.finish(run, prepared, None, 124) == 124
            assert process.wait(timeout=1) == -signal.SIGKILL
            assert not base.exists()
            client.assert_not_called()
        finally:
            if process.poll() is None:
                process.kill()


@pytest.mark.parametrize(
    ("state", "result"),
    [
        ("pidfile changed", "server changed"),
        ("pid reused", "server changed"),
        ("exited", "exit_code=0"),
        ("disappeared", "exit_code=0"),
        ("denied", "permission denied"),
        ("running", "server alive"),
        ("reused while opening", "exit_code=0"),
    ],
)
def test_stop_bazel_validates_the_process_and_bounds_the_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: str, result: str
) -> None:
    base = tmp_path / "base"
    server = bazel_servers.Server(17, belongs=True, started="start")
    server_row(base, tmp_path, 18 if state == "pidfile changed" else 17, 1, 1)
    starts = {
        "pid reused": ["new"],
        "exited": [None],
        "reused while opening": ["start", "new", "new"],
    }
    start = Mock(return_value="start", side_effect=starts.get(state))
    monkeypatch.setattr(process_group, "leader_start", start)
    monkeypatch.setattr(bazel_servers, "sys", SimpleNamespace(platform="linux"))
    errors = {"disappeared": ProcessLookupError, "denied": PermissionError}
    opened = Mock(return_value=42, side_effect=errors.get(state))
    sent = Mock()
    closed = Mock()
    pauses = Mock()
    monkeypatch.setattr(signal, "pidfd_send_signal", sent, raising=False)
    monkeypatch.setattr(
        bazel_servers,
        "os",
        SimpleNamespace(
            getuid=os.getuid,
            pidfd_open=opened,
            close=closed,
        ),
    )
    monkeypatch.setattr(time, "sleep", pauses)
    assert bazel_servers.stop(base, server) == result
    assert sent.call_count == int(state == "running")
    assert closed.call_count == int(state in {"running", "reused while opening"})
    assert pauses.call_count == (10 if state == "running" else 0)


def test_discovery_refuses_unconfirmed_server_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    base = tmp_path / "candidate"
    workspace = tmp_path / "workspace"
    uid = os.getuid()
    row = server_row(base, workspace, 17, 1, 17)
    cmdline = base / "server/cmdline"
    rows = [
        f"{uid} 16 1 16 bazel(workspace)",
        row.replace(f"{uid} 17", f"{uid} 18", 1),
        row.replace(f"{uid} 17", f"{uid} 19", 1).replace(
            str(base), str(base / "../candidate"), 1
        ),
        row.replace(f"{uid} 17", f"{uid} 20", 1).replace(str(base), str(tmp_path), 1),
    ]
    cmdline.unlink()
    mocker.patch.object(
        bazel_servers, "listing", autospec=True, return_value="\n".join([*rows, row])
    )
    monkeypatch.setattr(process_group, "leader_start", constant("start"))
    assert bazel_servers.find(workspace) == {}
    for args in ("bazel(workspace)", f"--workspace_directory={workspace}/../other"):
        cmdline.write_text(args)
        assert bazel_servers.find(workspace) == {}

    cmdline.write_text(f"--workspace_directory={tmp_path / 'other'}")
    assert bazel_servers.find(workspace) == {
        base.resolve(): bazel_servers.Server(17, belongs=False, started="start")
    }
    cmdline.write_text(f"--workspace_directory={workspace}")
    assert bazel_servers.find(workspace) == {
        base.resolve(): bazel_servers.Server(17, belongs=True, started="start")
    }
    monkeypatch.setattr(process_group, "leader_start", constant(None))
    assert bazel_servers.find(workspace) == {}

    link = tmp_path / "link"
    link.symlink_to(base)
    assert not bazel_servers.matches_pid(link, 17)
    monkeypatch.setattr(os, "getuid", constant(uid + 1))
    assert not bazel_servers.matches_pid(base, 17)


def test_shutdown_bazel_skips_without_a_workspace(tmp_path: Path) -> None:
    assert host_bazel_shutdown.shutdown_bazel(make_run(tmp_path), None) == {}


GRACE = 0.3
SPAWN_CHILD = (
    "import subprocess, sys, time\n"
    "child = subprocess.Popen([sys.executable, '-c', sys.argv[1]], "
    "start_new_session=True, stdout=subprocess.PIPE, text=True)\n"
    "print(child.pid, child.stdout.readline().strip(), flush=True)\n"
    "time.sleep(300)\n"
)
STAY = "import time; print('ready', flush=True); time.sleep(300)"
IGNORE = "import signal; signal.signal(signal.SIGTERM, signal.SIG_IGN); " + STAY


def gone(pid: int) -> bool:
    return process_group.leader_start(pid) is None


def wait_gone(pid: int) -> bool:
    deadline = time.monotonic() + 5
    while not gone(pid) and time.monotonic() < deadline:
        time.sleep(0.02)
    return gone(pid)


def start_server(
    base: Path, workspace: Path, child_code: str
) -> tuple[subprocess.Popen[str], int, str]:
    """Start a real server process with a real child in its own session."""
    process = subprocess.Popen(
        [sys.executable, "-c", SPAWN_CHILD, child_code],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert process.stdout is not None
    child, ready = process.stdout.readline().split()
    assert ready == "ready"
    rows = [
        server_row(base, workspace, process.pid, os.getpid(), os.getpgrp()),
        f"{os.getuid()} {child} {process.pid} {child} child",
    ]
    return process, int(child), "\n".join(rows)


def test_shutdown_ends_the_processes_the_server_started(
    tmp_path: Path, mocker: MockerFixture, bazel_run: _BazelRun
) -> None:
    run, prepared = bazel_run(tmp_path)
    base = prepared.bases[0]
    workspace = Path(prepared.paths.worktree)
    server, child, rows = start_server(base, workspace, STAY)
    try:
        mocker.patch.object(bazel_servers, "listing", autospec=True, return_value=rows)
        snapshot = bazel_servers.find(workspace)
        assert [pid for pid, _ in snapshot[base.resolve()].below] == [child]
        run.bazel_shutdown = host_bazel_shutdown.shutdown_bazel(
            run, prepared, servers=snapshot
        )
        assert wait_gone(child)
        assert server.wait(timeout=5) == -signal.SIGKILL
        log = run.files.path("log").read_text()
        assert log.count("bazel shutdown: ended 1 server processes\n") == 1
    finally:
        server.kill()
        server.wait()
        if not gone(child):
            os.kill(child, signal.SIGKILL)


def test_shutdown_kills_a_child_that_ignores_terminate_after_the_grace(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    base = tmp_path / "base"
    server, child, rows = start_server(base, tmp_path, IGNORE)
    try:
        mocker.patch.object(bazel_servers, "listing", autospec=True, return_value=rows)
        found = bazel_servers.find(tmp_path)[base.resolve()]
        begin = time.monotonic()
        assert bazel_servers.stop_tree(base, found, GRACE) == ("exit_code=0", 1)
        assert time.monotonic() - begin >= GRACE
        assert wait_gone(child)
    finally:
        server.kill()
        server.wait()
        if not gone(child):
            os.kill(child, signal.SIGKILL)


def test_shutdown_leaves_a_process_with_a_reused_pid_alone(tmp_path: Path) -> None:
    base = tmp_path / "base"
    sleeper = [sys.executable, "-c", "import time; time.sleep(300)"]
    with subprocess.Popen(sleeper) as proc, subprocess.Popen(sleeper) as other:
        try:
            server_row(base, tmp_path, proc.pid, 1, 1)
            started = process_group.leader_start(proc.pid)
            assert started is not None
            server = bazel_servers.Server(
                proc.pid,
                belongs=True,
                started=started,
                below=((other.pid, "an earlier start"),),
            )
            assert bazel_servers.stop_tree(base, server, GRACE) == ("exit_code=0", 0)
            assert proc.wait(timeout=5) == -signal.SIGKILL
            assert other.poll() is None
        finally:
            proc.kill()
            other.kill()


def test_shutdown_skips_a_child_reused_before_signal_on_macos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = tmp_path / "base"
    server_row(base, tmp_path, 17, 1, 1)
    server = bazel_servers.Server(
        17, belongs=True, started="server-start", below=((23, "child-start"),)
    )
    monkeypatch.setattr(bazel_servers, "sys", SimpleNamespace(platform="darwin"))
    killed: list[tuple[int, int]] = []
    child_starts = iter(["child-start", "reused"])

    def leader_start(pid: int) -> str | None:
        if pid == 17:
            return None if (17, signal.SIGKILL) in killed else "server-start"
        return next(child_starts, "reused")

    def kill(pid: int, number: int) -> None:
        killed.append((pid, number))

    monkeypatch.setattr(process_group, "leader_start", leader_start)
    monkeypatch.setattr(os, "kill", kill)
    assert bazel_servers.stop_tree(base, server, GRACE) == ("exit_code=0", 1)
    assert killed == [(17, signal.SIGKILL)]


def test_shutdown_signals_nothing_when_the_server_already_exited(
    tmp_path: Path,
) -> None:
    base = tmp_path / "base"
    with subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(300)"]
    ) as other:
        try:
            below = ((other.pid, process_group.leader_start(other.pid) or ""),)
            gone_server = bazel_servers.Server(
                2**22 + 1, belongs=True, started="start", below=below
            )
            server_row(base, tmp_path, gone_server.pid, 1, 1)
            assert bazel_servers.stop_tree(base, gone_server, GRACE) == (
                "exit_code=0",
                0,
            )
            assert other.poll() is None
        finally:
            other.kill()
