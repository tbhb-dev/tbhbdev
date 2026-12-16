# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Exercise restore selection, the vault precondition, and scratch cleanup."""

import os
import subprocess
from pathlib import Path

import pytest

DRILL = Path(__file__).parents[1] / "backup" / "restore-drill.sh"
LATEST = "20261213T000000Z"


@pytest.mark.parametrize(
    "failure", ["", "vault", "missing", "checksum", "decrypt", "restore", "count"]
)
def test_restore_drill(tmp_path: Path, failure: str) -> None:
    stubs = {
        "op": """
[[ "$*" == 'read op://backup/postgres-dump-key/private_key' ]] || exit 1
[[ "$FAILURE" != vault ]] || exit 1
printf 'identity\\n'
""",
        "aws": """
if [[ "$2" == ls ]]; then
    printf '2026-12-13 00:00:00 5 dumps/%s\\n' \
        20261213T000000Z/COMPLETE 20261214T000000Z/roles.sql.age 20261212T000000Z/COMPLETE
    exit
fi
[[ "$*" == *dumps/20261213T000000Z/* ]]
case "${@: -2:1}" in
    */COMPLETE) printf '%s\\n' roles.sql.age appdb.dump.age >"${@: -1}" ;;
    */roles.sql.age) printf 'CREATE ROLE postgres;\\nCREATE ROLE app;\\n' >"${@: -1}" ;;
    */appdb.dump.age)
        [[ "$FAILURE" != missing ]] || exit 1
        if [[ "$FAILURE" == checksum ]]; then echo stale; else echo fixture; fi >"${@: -1}"
        ;;
    */SHA256SUMS)
        {
            printf 'CREATE ROLE postgres;\\nCREATE ROLE app;\\n' | sha256sum | sed 's/-$/roles.sql.age/'
            echo fixture | sha256sum | sed 's/-$/appdb.dump.age/'
        } >"${@: -1}"
        ;;
    *) exit 1 ;;
esac
""",
        "age": """
[[ "$1" == --decrypt && "$(cat "$3")" == identity ]]
[[ "$FAILURE" != decrypt ]] || exit 1
cp "$6" "$5"
""",
        "docker": """
case "$1" in
    create) [[ "$*" == *'--network none'* ]]; echo scratch ;;
    start|rm) [[ "${@: -1}" == scratch ]] ;;
    exec)
        if [[ "$2" == -i ]]; then shift; fi
        [[ "$2" == scratch ]]
        case "$3" in
            pg_isready) ;;
            pg_restore)
                [[ "$FAILURE" != restore && "$*" == *'--create'* ]] || exit 1
                if [[ "$FAILURE" == checksum ]]; then
                    [[ "$(cat)" == stale ]]
                else
                    [[ "$(cat)" == fixture ]]
                fi
                ;;
            psql)
                if [[ "$*" == *'--dbname=appdb'* ]]; then
                    [[ "$(cat)" == *'count('* ]]
                    if [[ "$FAILURE" == count ]]; then echo unexpected; else echo 3; fi
                else
                    [[ "$(cat)" == 'CREATE ROLE app;' ]]
                fi
                ;;
            *) exit 1 ;;
        esac
        ;;
    *) exit 1 ;;
esac
""",
    }
    log = tmp_path / "calls"
    for name, body in stubs.items():
        path = tmp_path / name
        path.write_text(
            f'#!/usr/bin/env bash\nset -eu\nprintf "%s\\n" "{name} $*" >>"$CALLS"\n'
            + body,
            encoding="utf-8",
        )
        path.chmod(0o755)
    work = tmp_path / "work"
    work.mkdir()
    result = subprocess.run(
        ["bash", str(DRILL)],
        env={
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "CALLS": str(log),
            "TMPDIR": str(work),
            "FAILURE": failure,
            "POSTGRES_DUMP_BUCKET": "bucket",
            "POSTGRES_DUMP_S3_ENDPOINT": "endpoint",
            "AWS_ACCESS_KEY_ID": "id",
            "AWS_SECRET_ACCESS_KEY": "key",
        },
        capture_output=True,
        text=True,
        check=False,
    )

    if not failure:
        assert result.returncode == 0, result.stderr
        assert result.stdout == f"backup={LATEST} database=appdb rows=3\n"
    else:
        assert result.returncode != 0
        assert result.stdout == ""
    calls = log.read_text(encoding="utf-8").splitlines()
    assert calls[0] == "op read op://backup/postgres-dump-key/private_key"
    if failure == "vault":
        assert "vault backup" in result.stderr
        assert len(calls) == 1
    elif failure in {"missing", "checksum", "decrypt"}:
        assert all(not line.startswith("docker ") for line in calls)
        if failure == "checksum":
            assert f"Checksum mismatch for PostgreSQL dump {LATEST}" in result.stderr
            assert all(not line.startswith("age ") for line in calls)
        elif failure == "decrypt":
            assert "vault backup" in result.stderr
    else:
        assert calls[-1] == "docker rm -fv scratch"
    assert list(work.iterdir()) == []
