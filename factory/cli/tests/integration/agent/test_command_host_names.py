"""The agent CLI on a host: refused run names, and runs on a Windows machine."""

import contextlib
import json
import shutil
import socket
import subprocess  # nosec B404 -- the tests build a git clone
import threading
from typing import cast
lazy from collections.abc import Generator
lazy from pathlib import Path

import pytest

from tbhbdev.agent import runfiles
from tbhbdev.agent import settings as agent_settings
from tbhbdev.agent import windows as command
from tbhbdev.testing.builders.agent import settings
from tbhbdev.testing.builders.agent_driver import launch_arguments, setup
from tbhbdev.testing.fixtures.agent_cli_example import run_agent

# The fake claude.exe runs the brief as a shell script.
SETUP = """mkdir -p .local/bin && printf '#!/bin/sh\\nexec sh\\n' >.local/bin/claude.exe
chmod 755 .local/bin/claude.exe && git init -q repo && cd repo
git config user.name Agent && git config user.email agent@example.com
git commit -q --allow-empty -m base && git remote add origin https://x.invalid/o/demo.git"""


class Run:
    """A Windows run over loopback, with flock and a supervisor thread."""

    free, patience = command.FLOOR, 30
    thread: threading.Thread
    drop = ""
    delayed: tuple[str, ...]

    def __init__(self, base: Path, capture: pytest.CaptureFixture[str]) -> None:
        self.root, self.capture = base / "agent-runs", capture

    def free_bytes(self) -> int:
        return self.free

    def join_job(self) -> None:
        """A job object is Windows only."""

    @contextlib.contextmanager
    def lock(self, path: Path) -> Generator[bool]:
        path.touch()
        with runfiles.try_lock(path) as mine:
            yield mine

    def spawn(self, _cwd: Path, *args: str) -> None:
        self.thread = threading.Thread(target=self.remote, args=args)
        self.thread.start()

    def transport(
        self, _host: str, argv: tuple[str, ...], *, timeout: float
    ) -> tuple[int, bytes, bytes]:
        assert timeout == 120
        if argv[1] == "-q":
            shutil.copytree(argv[-2], self.root, dirs_exist_ok=True)
            return (command.UNREACHABLE if self.drop == "upload" else 0), b"", b""
        verb, *args = argv[-1].partition(";")[0].split()[3:]
        if self.drop == "unknown" or (verb == "start" and self.drop == "before"):
            self.delayed = ("supervise", *args)
            raise command.ssh.TransportError
        code = self.remote(verb, *args)
        if verb == "start" and self.drop == "after":
            self.thread.join(10)
            return command.UNREACHABLE, b"", b""
        return code, b"\x1b" + self.capture.readouterr().out.encode(), b""

    def remote(self, *args: str) -> int:
        return command.host_main(list(args), self.root, cast("command.Windows", self))

    def __call__(
        self, verb: str, name: str, *extra: str, brief: str = "exec sleep 60"
    ) -> tuple[int, str]:
        Path("brief").write_text(brief)
        argv = ["windows", verb, name, "--host", "a@host.invalid", "--brief", "brief"]
        code = run_agent([*argv, "--harness", "claude", "--model", "claude-x", *extra])
        out = self.capture.readouterr()
        return code, out.out + out.err


@pytest.fixture
def run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> Run:
    monkeypatch.setenv("HOME", str(tmp_path))
    subprocess.run(["sh", "-ec", SETUP], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path / "repo")
    trial = Run(tmp_path, capsys)
    monkeypatch.setattr(command.ssh, "run_args", trial.transport)
    return trial


def test_dropped_reply_reports_the_completed_run_without_restart(run: Run) -> None:
    run.drop = "after"
    brief = "git commit -q --allow-empty -m 'feat: x' -m 'Co-Authored-By: y <y@z>'"
    assert run("launch", "one", brief=brief)[0] == 0
    run.drop = ""
    supervisor = run.thread
    assert json.loads(run("status", "one", "--json")[1])["exit_code"] == "0"
    log = ["git", "-C", run.root / "repos/demo.git", "log", "-1", "--format=%an%n%B"]
    message = subprocess.check_output([*log, "agent/one"], text=True)
    trailer = "Generated-by: LLM harness=claude-code;model=anthropic:claude-x"
    assert message.split() == ["Agent", "feat:", "x", *trailer.split()]
    assert "name is taken" in run("launch", "one")[1]
    assert run.thread is supervisor
    (run.root / "runs/one/exit_code").unlink()
    assert "phase=dead exit_code=137" in run("status", "one")[1]
    assert run("kill", "one") == (0, "")
    assert "137 (supervisor lost)" in run("status", "one")[1]


def test_one_run_at_a_time_until_it_is_killed(run: Run) -> None:
    assert run("launch", "one")[0] == 0
    assert "phase=running" in run("status", "one")[1]
    assert "another run is active" in run("launch", "two")[1]
    assert "unknown run" in run("status", "two")[1]
    run.patience = 0
    assert "Stop not confirmed" in run("kill", "one")[1]
    run.patience = 100
    assert run("kill", "one") == (0, "")
    assert "exit_code=137 (stopped)" in run("status", "one")[1]


def test_short_memory_stops_a_run(run: Run) -> None:
    run.free = command.FLOOR - 1
    flags = ("--harness", "script", "--model", "")
    assert run("launch", "one", *flags, brief="import time; time.sleep(60)")[0] == 0
    run.thread.join(30)
    assert "exit_code=137 (less than 6 GB" in run("status", "one")[1]


def test_dropped_start_frees_the_name_and_fences_a_late_supervisor(run: Run) -> None:
    run.drop = "before"
    code, output = run("launch", "one")
    run.drop = ""
    assert code == 1
    assert "not started" in output
    assert run.remote(*run.delayed) == command.REFUSED
    assert run("launch", "one", brief="exit 0")[0] == 0
    run.thread.join(10)


def test_a_timed_out_host_leaves_the_state_unknown(run: Run) -> None:
    run.drop = "unknown"
    code, output = run("launch", "one")
    assert code == 1
    assert "launch state unknown" in output
    assert "tbhbdev agent windows status one --host a@host.invalid" in output
    code, text = run("status", "one", "--json")
    assert (code, '"phase": "unknown"' in text) == (1, True)
    assert run("status", "one")[0] == 1
    run.drop = "upload"
    assert "not started" in run("launch", "one")[1]
    assert command.main([], "windows") == 2
    assert "lacks --brief" in run("launch", "one", "--model", "")[1]
    assert "invalid name" in run("kill", "one; reboot")[1]


@pytest.mark.usefixtures("isolated_home")
@pytest.mark.parametrize("name", ["prepare-EXAMPLE-MACOS", "prepare-EXAMPLEHOST01"])
def test_launch_refuses_a_name_that_contains_a_host_name(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    name: str,
) -> None:
    remote = setup(tmp_path, monkeypatch)
    monkeypatch.setattr(socket, "gethostname", lambda: "examplehost01.example.test")
    monkeypatch.setattr(agent_settings, "load", settings)
    args = launch_arguments(remote.prompt)
    args[-2] = name

    assert run_agent(args) == 1
    assert remote.records("ssh", limits=True) == []
    assert (
        capsys.readouterr().err
        == "tbhbdev agent launch: run name contains a host name\n"
    )


@pytest.mark.usefixtures("isolated_home")
def test_launch_refuses_a_start_ref_that_contains_a_host_name(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    remote = setup(tmp_path, monkeypatch)
    host = "examplehost01.example.test"
    monkeypatch.setattr(socket, "gethostname", lambda: host)
    monkeypatch.setattr(agent_settings, "load", settings)
    ref = f"refs/heads/agent/topic-{host.split('.', maxsplit=1)[0].upper()}"
    args = launch_arguments(remote.prompt, "--fetch-ref", ref, "--start-ref", ref)

    assert run_agent(args) == 1
    assert remote.records("ssh", limits=True) == []
    assert (
        capsys.readouterr().err
        == "tbhbdev agent launch: start ref contains a host name\n"
    )
