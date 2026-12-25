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
    assert "config-include-path" not in cfg["global"]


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


def test_pgbackrest_smoke_exercises_stanza_check_and_full_backup(
    tmp_path: Path,
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "docker.log"
    docker = bin_dir / "docker"
    docker.write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        f'printf "%s\\n" "$*" >> "{log}"\n'
        'case "$1" in\n'
        '  run) echo "pgbackrest-smoke-ctr" ;;\n'
        "  exec)\n"
        '    if [[ "$*" == *"info --output=json"* ]]; then\n'
        '      printf \'[{"name":"main","status":{"code":0},"backup":[{"type":"full"}]}]\\n\'\n'
        "    fi\n"
        # The server is in recovery at the first look, and a primary at the second.
        '    if [[ "$*" == *pg_is_in_recovery* ]]; then\n'
        f'      if (($(grep -c pg_is_in_recovery "{log}") > 1)); then echo f; else echo t; fi\n'
        "    fi\n"
        "    ;;\n"
        "  rm) ;;\n"
        "  *) exit 1 ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    docker.chmod(0o755)
    jq = bin_dir / "jq"
    jq.write_text(
        "#!/usr/bin/env python3\n"
        "import json, pathlib, sys\n"
        "args = [a for a in sys.argv[1:] if a != '-e']\n"
        "expr = args[0]\n"
        "raw = pathlib.Path(args[1]).read_text() if len(args) > 1 else sys.stdin.read()\n"
        "data = json.loads(raw)\n"
        "if expr == '.exit_code == 0':\n"
        "    sys.exit(0 if data.get('exit_code') == 0 else 1)\n"
        "if 'status.code == 0' in expr:\n"
        "    stanza = data[0]\n"
        "    ok = stanza['name'] == 'main' and stanza['status']['code'] == 0 and any(b['type'] == 'full' for b in stanza['backup'])\n"
        "    sys.exit(0 if ok else 1)\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )
    jq.chmod(0o755)

    fixture = tmp_path / "fixture"
    env = {
        "PATH": f"{bin_dir}:{os.environ.get('PATH', '/usr/bin:/bin')}",
    }
    done = subprocess.run(
        [
            "bash",
            str(APP / "tests" / "pgbackrest-smoke.sh"),
            "shared-postgres:test",
            "/var/lib/postgresql/data/pgdata",
            "shared_preload_libraries=pg_textsearch",
            "archive_command=pgbackrest --stanza=main archive-push %p",
            str(fixture),
        ],
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr

    conf_text = (fixture / "pgbackrest.conf").read_text(encoding="utf-8")
    assert "repo1-cipher-type=aes-256-cbc" in conf_text
    assert "pg1-path=/var/lib/postgresql/data/pgdata" in conf_text
    assert "repo1-type=s3" not in conf_text
    assert "repo1-s3-" not in conf_text

    repo_cfg = _ini(fixture / "conf.d" / "repo.conf")
    assert repo_cfg["global"]["repo1-type"] == "posix"
    assert repo_cfg["global"]["repo1-path"] == "/var/lib/pgbackrest/repo"
    assert repo_cfg["global"]["repo1-cipher-pass"]

    status = json.loads((fixture / "status.json").read_text(encoding="utf-8"))
    assert status["exit_code"] == 0

    calls = log.read_text(encoding="utf-8").splitlines()
    run_call = calls[0]
    for flag in (
        "--runtime runc",
        "--network none",
        "--user 999:999",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
        "-c archive_mode=on",
        "-c archive_command=pgbackrest --stanza=main archive-push %p",
    ):
        assert flag in run_call

    assert calls[1:] == [
        *[
            "exec pgbackrest-smoke-ctr psql -h 127.0.0.1 -U postgres -Atc SELECT pg_is_in_recovery()"
        ]
        * 2,
        "exec pgbackrest-smoke-ctr pgbackrest --stanza=main stanza-create",
        "exec pgbackrest-smoke-ctr pgbackrest --stanza=main check",
        "exec pgbackrest-smoke-ctr pgbackrest --stanza=main --type=full backup",
        "exec pgbackrest-smoke-ctr pgbackrest --stanza=main info --output=json",
        "rm -fv pgbackrest-smoke-ctr",
    ]
