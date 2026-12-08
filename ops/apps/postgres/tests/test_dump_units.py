# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Offline tests for the Postgres dump timer and service units."""

import configparser
import json
import os
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

BACKUP = Path(__file__).parents[1] / "backup"


def _unit(name: str) -> configparser.ConfigParser:
    unit = configparser.ConfigParser(strict=False, interpolation=None)
    unit.optionxform = str  # type: ignore[assignment,method-assign]
    unit.read_string((BACKUP / name).read_text(encoding="utf-8"))
    return unit


def test_timer_runs_nightly_and_catches_up() -> None:
    timer = _unit("postgres-dump.timer")
    assert timer["Timer"]["OnCalendar"] == "*-*-* 02:30:00"
    assert timer["Timer"]["Persistent"] == "true"
    assert timer["Install"]["WantedBy"] == "timers.target"


def test_service_reports_status_and_takes_secrets_from_references() -> None:
    service = _unit("postgres-dump.service")["Service"]
    assert service["Type"] == "oneshot"
    assert service["Environment"].startswith(
        "POSTGRES_DUMP_STATUS=/var/lib/postgres-dump/status.json"
    )
    assert service["ExecStart"].startswith(
        "/usr/bin/op run --env-file=/etc/postgres-dump/refs.env -- "
    )


def test_script_uploads_to_dumps_prefix_and_fails_on_error() -> None:
    script = (BACKUP / "postgres-dump.sh").read_text(encoding="utf-8")
    assert "set -euo pipefail" in script
    assert "s3://${bucket}/dumps/" in script
    assert "pg_dumpall" in script
    assert "--roles-only" in script
    assert '"exit_code":%d' in script
    assert "trap record EXIT" in script


def test_service_records_failures_with_one_exec_stop_post() -> None:
    text = (BACKUP / "postgres-dump.service").read_text(encoding="utf-8")
    assert text.count("ExecStopPost=") == 1
    service = _unit("postgres-dump.service")["Service"]
    assert service["ExecStopPost"] == "/usr/local/libexec/postgres-dump-status.sh"


def test_service_marks_the_start_of_each_run() -> None:
    service = _unit("postgres-dump.service")["Service"]
    assert service["RuntimeDirectory"] == "postgres-dump"
    assert "RuntimeDirectoryPreserve" not in service
    marker = service["Environment"].split("POSTGRES_DUMP_STARTED=")[1].split()[0]
    assert marker == "/run/postgres-dump/started"
    assert service["ExecStartPre"] == f"/usr/bin/touch {marker}"


def _run_status(
    status: Path, result: str, exit_status: str, started: Path | None = None
) -> subprocess.CompletedProcess[str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "POSTGRES_DUMP_STATUS": str(status),
        "POSTGRES_DUMP_STARTED": str(started or status.parent / "started"),
        "SERVICE_RESULT": result,
        "EXIT_STATUS": exit_status,
    }
    return subprocess.run(
        ["bash", str(BACKUP / "postgres-dump-status.sh")],
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )


@pytest.mark.parametrize(
    ("exit_status", "expected"),
    [("1", 1), ("", 1), ("TERM", 1), ("0", 1), ("203", 203)],
)
def test_status_recorder_writes_failure(
    tmp_path: Path, exit_status: str, expected: int
) -> None:
    status = tmp_path / "state" / "status.json"
    done = _run_status(status, "exit-code", exit_status)
    assert done.returncode == 0, done.stderr
    record = json.loads(status.read_text(encoding="utf-8"))
    assert record["exit_code"] == expected
    assert record["size"] == 0
    datetime.strptime(record["time"], "%Y-%m-%dT%H:%M:%SZ")
    assert not status.with_name("status.json.tmp").exists()


def test_status_recorder_leaves_a_successful_run_alone(tmp_path: Path) -> None:
    status = tmp_path / "status.json"
    status.write_text('{"time":"x","size":5,"exit_code":0}\n', encoding="utf-8")
    done = _run_status(status, "success", "")
    assert done.returncode == 0, done.stderr
    assert status.read_text(encoding="utf-8") == '{"time":"x","size":5,"exit_code":0}\n'


RECORDED = '{"time":"x","size":4096,"exit_code":1}\n'


def test_status_recorder_keeps_the_status_this_run_recorded(tmp_path: Path) -> None:
    status = tmp_path / "status.json"
    started = tmp_path / "started"
    started.touch()
    status.write_text(RECORDED, encoding="utf-8")
    os.utime(started, (1000, 1000))
    os.utime(status, (2000, 2000))
    done = _run_status(status, "exit-code", "1", started)
    assert done.returncode == 0, done.stderr
    assert status.read_bytes() == RECORDED.encode()


def test_status_recorder_replaces_a_stale_status(tmp_path: Path) -> None:
    status = tmp_path / "status.json"
    started = tmp_path / "started"
    started.touch()
    status.write_text('{"time":"x","size":5,"exit_code":0}\n', encoding="utf-8")
    os.utime(status, (1000, 1000))
    os.utime(started, (2000, 2000))
    done = _run_status(status, "exit-code", "203", started)
    assert done.returncode == 0, done.stderr
    record = json.loads(status.read_text(encoding="utf-8"))
    assert record["size"] == 0
    assert record["exit_code"] == 203


def test_status_recorder_writes_without_a_marker(tmp_path: Path) -> None:
    status = tmp_path / "status.json"
    done = _run_status(status, "exit-code", "1", tmp_path / "missing")
    assert done.returncode == 0, done.stderr
    record = json.loads(status.read_text(encoding="utf-8"))
    assert record["size"] == 0
    assert record["exit_code"] == 1


def test_status_recorder_replaces_a_stale_status_without_a_marker(
    tmp_path: Path,
) -> None:
    status = tmp_path / "status.json"
    status.write_text('{"time":"x","size":4096,"exit_code":0}\n', encoding="utf-8")
    done = _run_status(status, "exit-code", "1", tmp_path / "missing")
    assert done.returncode == 0, done.stderr
    record = json.loads(status.read_text(encoding="utf-8"))
    datetime.strptime(record["time"], "%Y-%m-%dT%H:%M:%SZ")
    assert record["size"] == 0
    assert record["exit_code"] == 1


@pytest.mark.parametrize(
    "name",
    ["postgres-dump.service", "postgres-dump.sh", "postgres-dump-status.sh"],
)
def test_no_key_or_endpoint_value_in_the_repository(name: str) -> None:
    text = (BACKUP / name).read_text(encoding="utf-8")
    assert "AKIA" not in text
    assert "http://" not in text
    assert "https://" not in text
