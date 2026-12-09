# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import os
import signal
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
lazy from pytest_mock import MockerFixture

from repo.temporal import dev_server

CLI = [sys.executable, str(Path(__file__).parent / "testdata" / "fake_server.py")]
CONNECT = """
import os, socket
host, port = os.environ['TEMPORAL_ADDRESS'].split(':')
with socket.create_connection((host, int(port)), timeout=30):
    pass
"""


@pytest.fixture
def state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("FAKE_STATE", str(tmp_path))
    monkeypatch.setenv("TEMPORAL_ADDRESS", "ignore-this:1234")
    return tmp_path


def _stopped(state: Path, count: int) -> set[tuple[str, str]]:
    servers = sorted(state.glob("server-*"))
    assert len(servers) == count
    instances = set()
    for server in servers:
        port, directory = server.read_text(encoding="utf-8").splitlines()
        with pytest.raises(ProcessLookupError):
            os.kill(int(server.name.removeprefix("server-")), 0)
        assert not Path(directory).exists()
        instances.add((port, directory))
    return instances


def test_runs_command_after_frontend_becomes_reachable(
    state: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    monkeypatch.setenv("FAKE_MODE", "probe")
    create_connection = socket.create_connection

    def connect(address: tuple[str, int], timeout: float) -> socket.socket:
        try:
            return create_connection(address, timeout=timeout)
        except ConnectionRefusedError:
            (state / "probe-refused").touch()
            raise

    mocker.patch.object(socket, "create_connection", autospec=True, side_effect=connect)
    assert dev_server.run(CLI, [sys.executable, "-c", CONNECT], None) == 0
    _stopped(state, 1)


def test_retries_startup_and_propagates_command_status(
    state: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_MODE", "retry")
    command = [sys.executable, "-c", CONNECT + "raise SystemExit(7)"]
    assert dev_server.run(CLI, command, None) == 7
    _stopped(state, 2)


def test_concurrent_servers(state: Path) -> None:
    code = (
        CONNECT
        + """
from pathlib import Path
from time import monotonic, sleep
state = Path(os.environ['FAKE_STATE'])
(state / ('command-' + port)).touch()
deadline = monotonic() + 30
while len(list(state.glob('command-*'))) < 2:
    assert monotonic() < deadline
    sleep(0.02)
"""
    )
    command = [sys.executable, "-c", code]
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(dev_server.run, CLI, command, 60) for _ in range(2)]
        assert [future.result() for future in futures] == [0, 0]
    ports, directories = map(set, zip(*_stopped(state, 2), strict=True))
    assert len(ports) == len(directories) == 2


def test_startup_deadline(
    state: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    monkeypatch.setenv("FAKE_MODE", "stall")
    real_monotonic = time.monotonic
    real_sleep = time.sleep
    guard_deadline = real_monotonic() + 30
    stalled_polled = False

    def clock() -> float:
        if stalled_polled:
            return dev_server.STARTUP_TIMEOUT
        assert real_monotonic() < guard_deadline
        return 0.0

    def sleep(seconds: float) -> None:
        nonlocal stalled_polled
        if (state / "stalled").exists():
            stalled_polled = True
            return
        real_sleep(seconds)

    mocker.patch.object(
        dev_server, "time", SimpleNamespace(monotonic=clock, sleep=sleep)
    )
    with pytest.raises(TimeoutError, match="did not become ready"):
        dev_server.run(CLI, ["must-not-run"], None)
    _stopped(state, 1)


def test_early_exit_reports_log(state: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_MODE", "exit")
    with pytest.raises(RuntimeError, match="fake bind failure"):
        dev_server.run(CLI, ["must-not-run"], None)
    _stopped(state, 3)


def test_command_timeout_kills_unresponsive_server(
    state: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("FAKE_MODE", "ignore-term")
    mocker.patch.object(dev_server, "STOP_TIMEOUT", 0.1)
    real_monotonic = time.monotonic
    guard_deadline = real_monotonic() + 30

    def clock() -> float:
        if capsys.readouterr().out:
            return 30.0
        assert real_monotonic() < guard_deadline
        return 0.0

    mocker.patch.object(
        dev_server, "time", SimpleNamespace(monotonic=clock, sleep=time.sleep)
    )
    command = [sys.executable, "-c", "import signal; signal.pause()"]
    with pytest.raises(subprocess.TimeoutExpired):
        dev_server.run(CLI, command, 30)
    _stopped(state, 1)


def test_foreground_server_status(state: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_MODE", "standalone")
    assert dev_server.run(CLI, [], None) == 9
    _stopped(state, 1)


@pytest.mark.parametrize("signal_number", [signal.SIGINT, signal.SIGTERM])
def test_interrupt_cleans_up(state: Path, signal_number: signal.Signals) -> None:
    code = """
import signal, sys
from repo.temporal import dev_server
signal.signal(int(sys.argv[1]), dev_server._interrupt)
sys.exit(dev_server.run(sys.argv[2:], [], None))
"""
    with subprocess.Popen(
        [sys.executable, "-c", code, str(signal_number), *CLI],
        stdout=subprocess.PIPE,
        text=True,
    ) as child:
        try:
            assert child.stdout is not None
            assert child.stdout.readline().startswith("TEMPORAL_ADDRESS=127.0.0.1:")
            child.send_signal(signal_number)
            assert child.wait(timeout=30) == 128 + signal_number
        finally:
            child.kill()
    _stopped(state, 1)
    with pytest.raises(SystemExit) as exit_info:
        dev_server._interrupt(signal_number, None)  # noqa: SLF001
    assert exit_info.value.code == 128 + signal_number


@pytest.mark.parametrize(
    ("budget", "result", "expected_timeout", "status"),
    [
        ("", 7, None, 7),
        ("60", subprocess.TimeoutExpired("test", 55), 55, 124),
        ("3", OSError("failure"), 1, 1),
    ],
)
def test_main(
    mocker: MockerFixture,
    budget: str,
    result: int | Exception,
    expected_timeout: float | None,
    status: int,
) -> None:
    run = mocker.patch.object(dev_server, "run", autospec=True, side_effect=[result])
    mocker.patch.object(signal, "signal", autospec=True)
    mocker.patch.object(sys, "argv", ["dev_server.py", "cli", "test"])
    mocker.patch.dict(os.environ, {"TEST_TIMEOUT": budget})
    assert dev_server.main() == status
    run.assert_called_once_with(["cli"], ["test"], expected_timeout)
