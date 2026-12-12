"""Tests for `tbhbdev loops run heartbeat` and `tbhbdev loops supervise`."""

import json
import os
import signal
import subprocess
import sys
import threading
import time
from typing import TYPE_CHECKING

import pytest

from tbhbdev import cli
from tbhbdev.loops import command

if TYPE_CHECKING:
    from pathlib import Path

FAKE_TBHBDEV = """#!/bin/sh
if [ "$1" = "--version" ]; then
    if [ -f "$TEST_STATE/fail_version" ]; then
        printf 'fail\\n' >> "$TEST_STATE/version.log"
        exit 1
    fi
    cat "$TEST_STATE/version"
    cat "$TEST_STATE/version" >> "$TEST_STATE/version.log"
    exit 0
fi
exit 2
"""

FAKE_SYSTEMCTL = """#!/bin/sh
printf '%s\\n' "$*" >> "$TEST_STATE/systemctl.log"
if [ -f "$TEST_STATE/fail_restart" ]; then
    exit 1
fi
exit 0
"""


def _write_executable(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)


def _wait_until(predicate: object, *, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if callable(predicate) and predicate():
            return
        time.sleep(0.02)
    msg = "timed out waiting for condition"
    raise TimeoutError(msg)


def _spawn_loops(*args: str) -> subprocess.Popen[str]:
    entry = (
        "import sys; from tbhbdev.cli import main; raise SystemExit(main(sys.argv[1:]))"
    )
    return subprocess.Popen(
        [sys.executable, "-c", entry, "loops", *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def test_run_heartbeat_logs_structured_lines_and_exits_on_sigterm() -> None:
    proc = _spawn_loops("run", "heartbeat", "--interval", "0.02")
    try:
        assert proc.stdout is not None
        lines = [json.loads(proc.stdout.readline()) for _ in range(2)]
        proc.send_signal(signal.SIGTERM)
        stderr = proc.stderr.read() if proc.stderr is not None else ""
        returncode = proc.wait(timeout=10)
    finally:
        if proc.poll() is None:
            proc.kill()

    assert returncode == 0, stderr
    assert [line["pass"] for line in lines] == [1, 2]
    for line in lines:
        assert line["loop"] == "heartbeat"
        assert line["kind"] == "pass_ended"
        assert isinstance(line["ts"], str)
        assert isinstance(line["build"], str)


def test_run_heartbeat_in_process_exits_cleanly_on_sigint(
    capsys: pytest.CaptureFixture[str],
) -> None:
    timer = threading.Timer(0.05, os.kill, args=(os.getpid(), signal.SIGINT))
    timer.start()
    try:
        code = command.main(["run", "heartbeat", "--interval", "60"], "tbhbdev loops")
    finally:
        timer.cancel()

    assert code == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert len(lines) == 1
    assert lines[0]["loop"] == "heartbeat"
    assert lines[0]["kind"] == "pass_ended"
    assert lines[0]["pass"] == 1


def test_run_heartbeat_falls_back_to_unknown_build_identity(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def _missing_distribution(name: str) -> object:
        raise command.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(command.metadata, "distribution", _missing_distribution)
    timer = threading.Timer(0.05, os.kill, args=(os.getpid(), signal.SIGINT))
    timer.start()
    try:
        code = command.main(["run", "heartbeat", "--interval", "60"], "tbhbdev loops")
    finally:
        timer.cancel()

    assert code == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert len(lines) == 1
    assert lines[0]["build"] == command.version.UNKNOWN


def test_supervise_restarts_unit_when_version_changes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    bindir = tmp_path / "bin"
    bindir.mkdir()
    _write_executable(bindir / "tbhbdev", FAKE_TBHBDEV)
    _write_executable(bindir / "systemctl", FAKE_SYSTEMCTL)

    version_file = tmp_path / "version"
    version_file.write_text("tbhbdev 0.1.0 (aaa)\n", encoding="utf-8")
    version_log = tmp_path / "version.log"
    systemctl_log = tmp_path / "systemctl.log"

    monkeypatch.setenv("PATH", f"{bindir}:{os.environ.get('PATH', '')}")
    monkeypatch.setenv("TEST_STATE", str(tmp_path))

    def _trigger() -> None:
        try:
            _wait_until(
                lambda: (
                    version_log.exists()
                    and len(version_log.read_text(encoding="utf-8").splitlines()) >= 2
                )
            )
            assert not systemctl_log.exists()
            version_file.write_text("tbhbdev 0.1.0 (bbb)\n", encoding="utf-8")
            _wait_until(systemctl_log.exists)
        finally:
            os.kill(os.getpid(), signal.SIGTERM)

    worker = threading.Thread(target=_trigger, daemon=True)
    worker.start()
    code = command.main(
        ["supervise", "tbhbdev-loop@heartbeat.service", "--interval", "0.02"],
        "tbhbdev loops",
    )
    worker.join(timeout=5)

    assert code == 0
    calls = systemctl_log.read_text(encoding="utf-8").splitlines()
    assert calls == ["--user restart tbhbdev-loop@heartbeat.service"]
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert len(events) == 1
    assert events[0]["loop"] == "supervisor"
    assert events[0]["kind"] == "unit_restarted"
    assert events[0]["unit"] == "tbhbdev-loop@heartbeat.service"
    assert events[0]["from"] == "tbhbdev 0.1.0 (aaa)"
    assert events[0]["to"] == "tbhbdev 0.1.0 (bbb)"


def test_supervise_recovers_missing_initial_version_and_retries_failed_restart(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    bindir = tmp_path / "bin"
    bindir.mkdir()
    _write_executable(bindir / "tbhbdev", FAKE_TBHBDEV)
    _write_executable(bindir / "systemctl", FAKE_SYSTEMCTL)

    version_file = tmp_path / "version"
    version_file.write_text("tbhbdev 0.1.0 (aaa)\n", encoding="utf-8")
    version_log = tmp_path / "version.log"
    fail_version = tmp_path / "fail_version"
    fail_version.touch()
    fail_restart = tmp_path / "fail_restart"
    systemctl_log = tmp_path / "systemctl.log"

    monkeypatch.setenv("PATH", f"{bindir}:{os.environ.get('PATH', '')}")
    monkeypatch.setenv("TEST_STATE", str(tmp_path))

    def _trigger() -> None:
        try:
            _wait_until(
                lambda: (
                    version_log.exists()
                    and len(version_log.read_text(encoding="utf-8").splitlines()) >= 2
                )
            )
            fail_version.unlink()
            _wait_until(
                lambda: (
                    "tbhbdev 0.1.0 (aaa)"
                    in version_log.read_text(encoding="utf-8").splitlines()
                )
            )
            assert not systemctl_log.exists()

            fail_restart.touch()
            version_file.write_text("tbhbdev 0.1.0 (bbb)\n", encoding="utf-8")
            _wait_until(systemctl_log.exists)

            fail_restart.unlink()
            _wait_until(
                lambda: len(systemctl_log.read_text(encoding="utf-8").splitlines()) >= 2
            )
        finally:
            os.kill(os.getpid(), signal.SIGTERM)

    worker = threading.Thread(target=_trigger, daemon=True)
    worker.start()
    code = command.main(
        ["supervise", "tbhbdev-loop@heartbeat.service", "--interval", "0.02"],
        "tbhbdev loops",
    )
    worker.join(timeout=5)

    assert code == 0
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    kinds = [event["kind"] for event in events]
    assert "restart_failed" in kinds
    assert kinds[-1] == "unit_restarted"


@pytest.mark.parametrize(
    ("args", "expected_code"),
    [
        (["--help"], 0),
        (["run", "unknown"], 2),
        (["run", "heartbeat", "--interval", "-1"], 2),
        (["supervise", "unit.service", "--interval", "-1"], 2),
    ],
)
def test_loops_cli_usage_and_validation(
    args: list[str],
    expected_code: int,
) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["loops", *args])
    assert exc.value.code == expected_code
