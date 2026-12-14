# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Offline tests for the Postgres restore drill script."""

import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

BACKUP = Path(__file__).parents[1] / "backup"
SCRIPT = BACKUP / "restore-drill.sh"

DOCKER_STUB = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$TEST_LOG"
case "$1" in
  exec)
    shift
    while [[ ${1:-} == -* ]]; do shift; done
    shift # container
    case "${1:-}" in
      pg_isready) exit 0 ;;
      psql)
        if [[ "$*" == *" -c "* ]]; then
          if [[ "$*" == *"FROM pg_tables"* ]]; then
            if [[ -n "${FAIL_QUERY:-}" ]]; then exit 1; fi
            echo "42"
          fi
        else
          cat > "${ROLES_CAPTURE}"
        fi
        ;;
      pg_restore) cat > /dev/null ;;
    esac
    ;;
esac
"""


def _setup_stubs(
    tmp_path: Path,
    *,
    secret_body: str = "echo 'AGE-SECRET-KEY-TEST'\n",
    aws_ls: str = "                           PRE 20261211T023000Z/\n                           PRE 20261212T023000Z/\n",
    fail_query: str = "",
    has_complete: bool = True,
    incomplete_prefix: str = "",
    complete_entries: str = "roles.sql.age\\nfactory.dump.age\\n",
) -> tuple[dict[str, str], Path, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls.log"
    log.touch()
    roles_capture = tmp_path / "roles_restored.sql"
    if not has_complete:
        complete_clause = "  exit 1\n"
    elif incomplete_prefix:
        complete_clause = (
            f'  if [[ "$*" == *"/{incomplete_prefix}/COMPLETE "* ]]; then exit 1; fi\n'
            f'  printf "{complete_entries}" > "$dst"\n'
        )
    else:
        complete_clause = f'  printf "{complete_entries}" > "$dst"\n'
    stubs = {
        "tbhbdev": f'printf "tbhbdev %s\\n" "$*" >> "{log}"\n' + secret_body,
        "aws": (
            f'printf "aws %s\\n" "$*" >> "{log}"\n'
            'if [[ "$2" == "ls" ]]; then\n'
            f'  printf "%s" "{aws_ls}"\n'
            'elif [[ "$*" == *"/COMPLETE "* ]]; then\n'
            '  dst="${@: -1}"\n'
            f"{complete_clause}"
            "else\n"
            '  dst="${@: -1}"\n'
            '  mkdir -p "$dst"\n'
            '  echo cipher > "${dst}/roles.sql.age"\n'
            '  echo cipher > "${dst}/factory.dump.age"\n'
            "fi\n"
        ),
        "age": (
            f'printf "age %s\\n" "$*" >> "{log}"\n'
            "out=; id=; while [ $# -gt 0 ]; do\n"
            '  case "$1" in --output) out=$2;; --identity) id=$2;; esac; shift\n'
            "done\n"
            f'stat_mode=$("{sys.executable}" -c "import os,sys; print(oct(os.stat(sys.argv[1]).st_mode & 0o777))" "$id")\n'
            f'printf "key_mode=%s\\n" "$stat_mode" >> "{log}"\n'
            'if [[ "$out" == *.sql ]]; then\n'
            '  printf "CREATE ROLE postgres;\\nCREATE ROLE factory_app;\\n" > "$out"\n'
            "else\n"
            '  echo "DUMP" > "$out"\n'
            "fi\n"
        ),
        "docker": DOCKER_STUB,
    }
    for name, body in stubs.items():
        path = bin_dir / name
        path.write_text("#!/usr/bin/env bash\n" + body, encoding="utf-8")
        path.chmod(0o755)
    env = {
        "PATH": f"{bin_dir}:{os.environ.get('PATH', '/usr/bin:/bin')}",
        "TEST_LOG": str(log),
        "ROLES_CAPTURE": str(roles_capture),
        "FAIL_QUERY": fail_query,
        "POSTGRES_DUMP_BUCKET": "pg-backups",
        "POSTGRES_DUMP_S3_ENDPOINT": "http://s3.invalid:9000",
        "AWS_ACCESS_KEY_ID": "test-id",
        "AWS_SECRET_ACCESS_KEY": "test-secret",
    }
    return env, log, roles_capture


def _run(env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )


@pytest.mark.parametrize("secret_body", ["exit 1\n", "true\n"])
def test_restore_drill_stops_and_names_vault_when_key_unavailable(
    tmp_path: Path, secret_body: str
) -> None:
    env, log, _ = _setup_stubs(tmp_path, secret_body=secret_body)
    env["POSTGRES_BACKUP_VAULT"] = "ops-backup"
    done = _run(env)
    assert done.returncode != 0
    assert "ops-backup" in done.stderr
    calls = log.read_text(encoding="utf-8")
    assert "tbhbdev secret read op://ops-backup/postgres-dump-key/private_key" in calls
    assert "aws " not in calls
    assert "age " not in calls
    assert "run -d" not in calls


def test_restore_drill_restores_newest_backup_and_cleans_up(tmp_path: Path) -> None:
    env, log, roles_capture = _setup_stubs(tmp_path)
    done = _run(env)
    assert done.returncode == 0, done.stderr
    assert "backup=20261212T023000Z database=factory rows=42" in done.stdout
    assert "AGE-SECRET-KEY-TEST" not in done.stdout + done.stderr
    assert stat.S_IMODE(SCRIPT.stat().st_mode) & 0o111

    calls = log.read_text(encoding="utf-8")
    assert "s3://pg-backups/dumps/20261212T023000Z/" in calls
    assert "20261211T023000Z" not in calls
    assert "key_mode=0o600" in calls
    assert "--runtime runc" in calls
    assert "--cap-drop=ALL" in calls
    assert "shared_preload_libraries=age,pg_textsearch" in calls
    assert "pg_restore -U postgres --create --dbname=postgres --exit-on-error" in calls
    assert "CREATE DATABASE" not in calls
    assert "rm -fv postgres-restore-drill-" in calls
    restored_roles = roles_capture.read_text(encoding="utf-8")
    assert "CREATE ROLE postgres;" not in restored_roles
    assert "CREATE ROLE factory_app;" in restored_roles


def test_restore_drill_removes_container_when_query_fails(tmp_path: Path) -> None:
    env, log, _ = _setup_stubs(tmp_path, fail_query="1")
    done = _run(env)
    assert done.returncode != 0
    assert "rm -fv postgres-restore-drill-" in log.read_text(encoding="utf-8")


def test_restore_drill_fails_when_no_complete_marker_exists(
    tmp_path: Path,
) -> None:
    env, log, _ = _setup_stubs(tmp_path, has_complete=False)
    done = _run(env)
    assert done.returncode == 1
    assert "--allow-no-complete" in done.stderr
    calls = log.read_text(encoding="utf-8")
    assert "--recursive" not in calls
    assert "run -d" not in calls


def test_restore_drill_restores_pre_rollout_dump_without_complete_marker(
    tmp_path: Path,
) -> None:
    env, log, _ = _setup_stubs(tmp_path, has_complete=False)
    done = _run(env, "--allow-no-complete", "20261211T023000Z")
    assert done.returncode == 0, done.stderr
    assert "backup=20261211T023000Z database=factory rows=42" in done.stdout
    calls = log.read_text(encoding="utf-8")
    assert "s3://pg-backups/dumps/20261211T023000Z/" in calls
    assert (
        "--recursive --only-show-errors s3://pg-backups/dumps/20261212T023000Z/"
        not in calls
    )
    assert "run -d" in calls


def test_restore_drill_honors_allow_no_complete_when_newer_backup_has_marker(
    tmp_path: Path,
) -> None:
    env, log, _ = _setup_stubs(tmp_path, incomplete_prefix="20261211T023000Z")
    done = _run(env, "--allow-no-complete", "20261211T023000Z")
    assert done.returncode == 0, done.stderr
    assert "backup=20261211T023000Z database=factory rows=42" in done.stdout
    calls = log.read_text(encoding="utf-8")
    assert "s3://pg-backups/dumps/20261211T023000Z/" in calls
    assert "20261212T023000Z" not in calls


@pytest.mark.parametrize(
    "args",
    [
        ("--allow-no-complete",),
        ("--allow-no-complete=",),
        ("--allow-no-complete", "20261210T000000Z"),
    ],
)
def test_restore_drill_rejects_missing_or_unknown_legacy_prefix(
    tmp_path: Path, args: tuple[str, ...]
) -> None:
    env, log, _ = _setup_stubs(tmp_path, has_complete=False)
    done = _run(env, *args)
    assert done.returncode != 0
    calls = log.read_text(encoding="utf-8")
    assert "--recursive" not in calls
    assert "run -d" not in calls


def test_restore_drill_falls_back_to_newest_complete_backup_when_latest_incomplete(
    tmp_path: Path,
) -> None:
    env, log, _ = _setup_stubs(tmp_path, incomplete_prefix="20261212T023000Z")
    done = _run(env)
    assert done.returncode == 0, done.stderr
    assert "backup=20261211T023000Z database=factory rows=42" in done.stdout
    calls = log.read_text(encoding="utf-8")
    assert "s3://pg-backups/dumps/20261211T023000Z/" in calls
    assert (
        "--recursive --only-show-errors s3://pg-backups/dumps/20261212T023000Z/"
        not in calls
    )


def test_restore_drill_fails_when_manifest_entry_missing(tmp_path: Path) -> None:
    env, log, _ = _setup_stubs(
        tmp_path,
        complete_entries="roles.sql.age\\nfactory.dump.age\\ntemporal.dump.age\\n",
    )
    done = _run(env)
    assert done.returncode != 0
    assert "temporal.dump.age" in done.stderr
    calls = log.read_text(encoding="utf-8")
    assert "run -d" not in calls


def test_restore_drill_uses_tmpdir_template() -> None:
    text = SCRIPT.read_text(encoding="utf-8")
    assert 'mktemp -d "${TMPDIR:-/tmp}/' in text


def test_restore_drill_has_no_hardcoded_secrets_or_endpoints() -> None:
    text = SCRIPT.read_text(encoding="utf-8")
    assert "AKIA" not in text
    assert "http://" not in text
    assert "https://" not in text
