# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Offline tests for the Postgres dump timer and service units."""

import configparser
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
    assert service["Environment"] == (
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


@pytest.mark.parametrize("name", ["postgres-dump.service", "postgres-dump.sh"])
def test_no_key_or_endpoint_value_in_the_repository(name: str) -> None:
    text = (BACKUP / name).read_text(encoding="utf-8")
    assert "AKIA" not in text
    assert "http://" not in text
    assert "https://" not in text
