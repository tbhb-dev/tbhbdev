# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Offline tests for pgBackRest stanza config, units, and scheduled backup."""

import configparser
import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml

APP = Path(__file__).parents[1]
BACKUP = APP / "backup"


def _ini(path: Path) -> configparser.ConfigParser:
    cfg = configparser.ConfigParser(strict=False, interpolation=None)
    cfg.optionxform = str  # type: ignore[assignment,method-assign]
    cfg.read_string(path.read_text(encoding="utf-8"))
    return cfg


def test_pgbackrest_conf_matches_compose_pgdata_and_has_no_secrets() -> None:
    conf_path = APP / "pgbackrest.conf"
    text = conf_path.read_text(encoding="utf-8")
    assert "AKIA" not in text
    assert "http://" not in text
    assert "https://" not in text
    cfg = _ini(conf_path)
    compose = yaml.safe_load((APP / "compose.yaml").read_text(encoding="utf-8"))
    pgdata = compose["services"]["postgres"]["environment"]["PGDATA"]
    assert cfg["main"]["pg1-path"] == pgdata
    assert cfg["main"]["pg1-user"] == "postgres"
    assert cfg["global"]["repo1-type"] == "s3"
    assert cfg["global"]["config-include-path"] == "/etc/pgbackrest/conf.d"


def test_pgbackrest_timer_and_service_schedule_full_backups() -> None:
    timer = _ini(BACKUP / "postgres-pgbackrest.timer")
    assert timer["Timer"]["OnCalendar"] == "*-*-* 03:00:00"
    assert timer["Timer"]["Persistent"] == "true"
    assert timer["Install"]["WantedBy"] == "timers.target"

    service = _ini(BACKUP / "postgres-pgbackrest.service")["Service"]
    assert service["Type"] == "oneshot"
    assert service["StateDirectory"] == "postgres-pgbackrest"
    assert (
        service["Environment"]
        == "POSTGRES_PGBACKREST_STATUS=/var/lib/postgres-pgbackrest/status.json"
    )
    assert service["ExecStart"] == "/usr/local/libexec/postgres-pgbackrest.sh"


@pytest.mark.parametrize(("fail_on", "want_rc"), [("", 0), ("backup", 1)])
def test_pgbackrest_script_creates_stanza_checks_and_runs_full_backup(
    tmp_path: Path, fail_on: str, want_rc: int
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "docker.log"
    docker = bin_dir / "docker"
    docker.write_text(
        "#!/usr/bin/env bash\n"
        f'printf "%s\\n" "$*" >> "{log}"\n'
        'if [[ -n "${FAIL_ON:-}" && "$*" == *"${FAIL_ON}"* ]]; then exit 1; fi\n',
        encoding="utf-8",
    )
    docker.chmod(0o755)
    status = tmp_path / "status" / "status.json"
    env = {
        "PATH": f"{bin_dir}:{os.environ.get('PATH', '/usr/bin:/bin')}",
        "POSTGRES_PGBACKREST_STATUS": str(status),
        "FAIL_ON": fail_on,
    }
    done = subprocess.run(
        ["bash", str(BACKUP / "postgres-pgbackrest.sh")],
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert done.returncode == want_rc, done.stderr
    record = json.loads(status.read_text(encoding="utf-8"))
    assert record["exit_code"] == want_rc
    assert "T" in record["time"] and record["time"].endswith("Z")
    if not fail_on:
        calls = log.read_text(encoding="utf-8").splitlines()
        assert calls == [
            "exec postgres-postgres-1 pgbackrest --stanza=main stanza-create",
            "exec postgres-postgres-1 pgbackrest --stanza=main check",
            "exec postgres-postgres-1 pgbackrest --stanza=main --type=full backup",
        ]
