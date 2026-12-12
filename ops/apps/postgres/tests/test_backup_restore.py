# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Offline tests for pgBackRest backup configuration and restore-drill.sh."""

import configparser
import os
import subprocess
from pathlib import Path
from typing import Any

import yaml

APP = Path(__file__).parents[1]
BACKUP = APP / "backup"


def _ini(path: Path) -> configparser.ConfigParser:
    cfg = configparser.ConfigParser(strict=False, interpolation=None)
    cfg.optionxform = str  # type: ignore[assignment,method-assign]
    cfg.read_string(path.read_text(encoding="utf-8"))
    return cfg


def test_pgbackrest_conf_defines_main_stanza_and_s3_repo() -> None:
    cfg = _ini(BACKUP / "pgbackrest.conf")
    assert cfg["global"]["repo1-type"] == "s3"
    assert cfg["global"]["repo1-path"] == "/pgbackrest"
    assert cfg["main"]["pg1-path"] == "/var/lib/postgresql/data/pgdata"


def test_compose_enables_pgbackrest_archive_and_mounts_config() -> None:
    compose: dict[str, Any] = yaml.safe_load(
        (APP / "compose.yaml").read_text(encoding="utf-8")
    )
    postgres = compose["services"]["postgres"]
    command = postgres["command"]
    assert "archive_mode=on" in command
    assert "archive_command=pgbackrest --stanza=main archive-push %p" in command
    assert (
        "./backup/pgbackrest.conf:/etc/pgbackrest/pgbackrest.conf:ro"
        in postgres["volumes"]
    )
    env = postgres["environment"]
    for key in (
        "PGBACKREST_REPO1_S3_BUCKET",
        "PGBACKREST_REPO1_S3_ENDPOINT",
        "PGBACKREST_REPO1_S3_KEY",
        "PGBACKREST_REPO1_S3_KEY_SECRET",
    ):
        assert env[key] == f"${{{key}:-}}"


def test_backup_timer_and_service_schedule_full_pgbackrest_backup() -> None:
    timer = _ini(BACKUP / "postgres-backup.timer")
    assert timer["Timer"]["OnCalendar"] == "*-*-* 03:00:00"
    assert timer["Timer"]["Persistent"] == "true"
    assert timer["Install"]["WantedBy"] == "timers.target"

    service = _ini(BACKUP / "postgres-backup.service")["Service"]
    assert service["Type"] == "oneshot"
    assert service["ExecStart"].startswith(
        "/usr/bin/op run --env-file=/etc/postgres-backup/refs.env -- "
    )
    assert service["ExecStopPost"] == "/usr/local/libexec/postgres-dump-status.sh"


def test_backup_script_creates_stanza_and_runs_full_backup(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "docker.log"
    docker = bin_dir / "docker"
    docker.write_text(
        f"#!/usr/bin/env bash\nprintf '%s\\n' \"$*\" >> {str(calls)!r}\n",
        encoding="utf-8",
    )
    docker.chmod(0o755)
    status = tmp_path / "status.json"
    env = {
        "PATH": f"{bin_dir}:{os.environ.get('PATH', '/usr/bin:/bin')}",
        "POSTGRES_DUMP_STATUS": str(status),
        "PGBACKREST_REPO1_S3_BUCKET": "bucket",
        "PGBACKREST_REPO1_S3_ENDPOINT": "endpoint",
        "PGBACKREST_REPO1_S3_KEY": "key",
        "PGBACKREST_REPO1_S3_KEY_SECRET": "secret",
    }
    done = subprocess.run(
        ["bash", str(BACKUP / "postgres-backup.sh")],
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    logged = calls.read_text(encoding="utf-8")
    assert "pgbackrest --stanza=main stanza-create" in logged
    assert "pgbackrest --stanza=main backup --type=full" in logged
    assert '"exit_code":0' in status.read_text(encoding="utf-8")


def _write_stubs(bin_dir: Path, stubs: dict[str, str]) -> None:
    for name, body in stubs.items():
        stub = bin_dir / name
        stub.write_text("#!/usr/bin/env bash\n" + body, encoding="utf-8")
        stub.chmod(0o755)


def test_restore_drill_env_reads_dump_key_from_backup_vault() -> None:
    env_text = (BACKUP / "restore-drill.env").read_text(encoding="utf-8")
    assert "POSTGRES_DUMP_AGE_KEY=op://${POSTGRES_BACKUP_VAULT:-backup}/" in env_text


def test_restore_drill_stops_before_restoring_and_names_vault_when_key_missing(
    tmp_path: Path,
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker_log = tmp_path / "docker.log"
    _write_stubs(
        bin_dir,
        {
            "docker": f"printf '%s\\n' \"$*\" >> {str(docker_log)!r}\n",
        },
    )
    for key_val in ("", "op://backup-vault/postgres-dump-age-key/private-key"):
        env = {
            "PATH": f"{bin_dir}:{os.environ.get('PATH', '/usr/bin:/bin')}",
            "POSTGRES_BACKUP_VAULT": "backup-vault",
            "POSTGRES_DUMP_AGE_KEY": key_val,
            "POSTGRES_DUMP_BUCKET": "bucket",
            "POSTGRES_DUMP_S3_ENDPOINT": "https://s3.invalid",
            "AWS_ACCESS_KEY_ID": "id",
            "AWS_SECRET_ACCESS_KEY": "secret",
        }
        done = subprocess.run(
            ["bash", str(BACKUP / "restore-drill.sh")],
            env=env,
            check=False,
            capture_output=True,
            text=True,
        )
        assert done.returncode != 0
        assert "backup-vault" in done.stderr
        assert not docker_log.exists()


def test_restore_drill_restores_newest_dump_and_exits_zero_on_row_count(
    tmp_path: Path,
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker_log = tmp_path / "docker.log"
    _write_stubs(
        bin_dir,
        {
            "aws": (
                'if [[ "$2" == "ls" && "$5" == */COMPLETE ]]; then\n'
                '  printf "2026-12-11 02:30:00          0 COMPLETE\\n"\n'
                "  exit 0\n"
                "fi\n"
                'if [[ "$2" == "ls" ]]; then\n'
                '  printf "                           PRE 20261210T023000Z/\\n"\n'
                '  printf "                           PRE 20261211T023000Z/\\n"\n'
                "  exit 0\n"
                "fi\n"
                'dest="${@: -1}"\n'
                'mkdir -p "$dest"\n'
                'printf "roles" >"${dest}/roles.sql.age"\n'
                'printf "dump" >"${dest}/appdb.dump.age"\n'
            ),
            "age": (
                'out=; while [ $# -gt 0 ]; do [ "$1" = --output ] && out=$2; shift; done\n'
                'printf "plaintext" >"$out"\n'
            ),
            "docker": (
                f"printf '%s\\n' \"$*\" >> {str(docker_log)!r}\n"
                'if [[ "$*" == *"psql -U postgres -d appdb -Atc"* ]]; then\n'
                '  echo "42"\n'
                "fi\n"
            ),
        },
    )
    env = {
        "PATH": f"{bin_dir}:{os.environ.get('PATH', '/usr/bin:/bin')}",
        "POSTGRES_DUMP_AGE_KEY": "AGE-SECRET-KEY-TEST",
        "POSTGRES_DUMP_BUCKET": "bucket",
        "POSTGRES_DUMP_S3_ENDPOINT": "https://s3.invalid",
        "AWS_ACCESS_KEY_ID": "id",
        "AWS_SECRET_ACCESS_KEY": "secret",
    }
    done = subprocess.run(
        ["bash", str(BACKUP / "restore-drill.sh")],
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    assert "restored_db=appdb row_count=42" in done.stdout
    logged = docker_log.read_text(encoding="utf-8")
    assert "run -d --runtime runc" in logged
    assert "--cap-drop=ALL" in logged
    assert "createdb -U postgres appdb" in logged
    assert "pg_restore -U postgres --dbname=appdb" in logged
    assert "rm -fv postgres-restore-drill-" in logged


def test_restore_drill_skips_unfinished_prefix_and_duplicate_postgres_role(
    tmp_path: Path,
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    psql_stdin = tmp_path / "psql.sql"
    s3_log = tmp_path / "s3.log"
    _write_stubs(
        bin_dir,
        {
            "aws": (
                'if [[ "$2" == "ls" && "$5" == */20261211T023000Z/COMPLETE ]]; then\n'
                "  exit 1\n"
                "fi\n"
                'if [[ "$2" == "ls" && "$5" == */20261210T023000Z/COMPLETE ]]; then\n'
                '  printf "2026-12-10 02:30:00          0 COMPLETE\\n"\n'
                "  exit 0\n"
                "fi\n"
                'if [[ "$2" == "ls" ]]; then\n'
                '  printf "                           PRE 20261210T023000Z/\\n"\n'
                '  printf "                           PRE 20261211T023000Z/\\n"\n'
                "  exit 0\n"
                "fi\n"
                f'printf "%s\\n" "$*" >> {str(s3_log)!r}\n'
                'dest="${@: -1}"\n'
                'mkdir -p "$dest"\n'
                'printf "roles" >"${dest}/roles.sql.age"\n'
                'printf "dump" >"${dest}/appdb.dump.age"\n'
            ),
            "age": (
                'out=; while [ $# -gt 0 ]; do [ "$1" = --output ] && out=$2; shift; done\n'
                'case "$out" in\n'
                '  *roles.sql) printf "CREATE ROLE postgres;\\nCREATE ROLE appuser;\\n" >"$out";;\n'
                '  *) printf "plaintext" >"$out";;\n'
                "esac\n"
            ),
            "docker": (
                'if [[ "$*" == *"psql -U postgres -v ON_ERROR_STOP=1"* ]]; then\n'
                f"  cat > {str(psql_stdin)!r}\n"
                "  exit 0\n"
                "fi\n"
                'if [[ "$*" == *"psql -U postgres -d appdb -Atc"* ]]; then\n'
                '  echo "7"\n'
                "fi\n"
            ),
        },
    )
    env = {
        "PATH": f"{bin_dir}:{os.environ.get('PATH', '/usr/bin:/bin')}",
        "POSTGRES_DUMP_AGE_KEY": "AGE-SECRET-KEY-TEST",
        "POSTGRES_DUMP_BUCKET": "bucket",
        "POSTGRES_DUMP_S3_ENDPOINT": "https://s3.invalid",
        "AWS_ACCESS_KEY_ID": "id",
        "AWS_SECRET_ACCESS_KEY": "secret",
    }
    done = subprocess.run(
        ["bash", str(BACKUP / "restore-drill.sh")],
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    assert "20261210T023000Z" in s3_log.read_text(encoding="utf-8")
    assert "20261211T023000Z" not in s3_log.read_text(encoding="utf-8")
    replayed_roles = psql_stdin.read_text(encoding="utf-8")
    assert "CREATE ROLE postgres;" not in replayed_roles
    assert "CREATE ROLE appuser;" in replayed_roles
