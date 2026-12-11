# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import os
import subprocess
from pathlib import Path

import pytest

APP_DIR = Path(__file__).parents[1]
FAKE_DOCKER = """#!/bin/sh
set -eu
printf '%s\\n' "$*" >> "$DOCKER_CALLS"
case "$*" in
  'compose '*)
    printf '%s\\n' '{"services":{"schema":{"image":"admin"},"temporal":{"image":"server"}}}'
    ;;
  'inspect '*) printf '192.0.2.1\\n' ;;
  *' POSTGRES_PASSWORD=gate-superuser postgres:18.7') echo 18 > "$POSTGRES_MAJOR" ;;
  *' POSTGRES_PASSWORD=gate-superuser '*) echo "$PRIMARY_MAJOR" > "$POSTGRES_MAJOR" ;;
  *"current_setting('server_version_num')"*) cat "$POSTGRES_MAJOR" ;;
  *' --entrypoint sh '*)
    if [ "$BROKEN_SCHEMA" = yes ] && [ "$(cat "$POSTGRES_MAJOR")" != 18 ]; then
      echo 'broken schema setup' >&2
      exit 42
    fi
    ;;
  *' workflow list '*) echo '[{"execution":{"workflowId":"postgres19-ping"}}]' ;;
  *' workflow show '*) echo '{"events":[{"eventType":"EVENT_TYPE_WORKFLOW_EXECUTION_COMPLETED"}]}' ;;
esac
"""


@pytest.mark.parametrize(
    ("major", "broken_schema", "failure"),
    [
        (19, "no", ""),
        (17, "no", "Expected Postgres 19"),
        (19, "yes", "broken schema setup"),
    ],
)
def test_postgres_gate_retries_a_failure_without_passing_it(
    tmp_path: Path, major: int, broken_schema: str, failure: str
) -> None:
    (gate,) = APP_DIR.glob("*-gate.sh")
    docker = tmp_path / "docker"
    docker.write_text(FAKE_DOCKER)
    docker.chmod(0o755)
    log = tmp_path / "docker.log"
    result = subprocess.run(
        ["bash", str(gate)],
        env={
            **os.environ,
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "DOCKER_CALLS": str(log),
            "POSTGRES_MAJOR": str(tmp_path / "major"),
            "PRIMARY_MAJOR": str(major),
            "BROKEN_SCHEMA": broken_schema,
        },
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )

    assert (result.returncode != 0) == bool(failure), result.stderr
    calls = log.read_text().splitlines()
    postgres_starts = [c for c in calls if " POSTGRES_PASSWORD=gate-superuser " in c]
    if failure:
        assert failure in result.stderr
        assert "Postgres 18.7 passed" in result.stderr
        assert [c.endswith(" postgres:18.7") for c in postgres_starts] == [
            False,
            True,
            True,
        ]
    else:
        assert [c.endswith(" postgres:18.7") for c in postgres_starts] == [False, False]
    assert sum(" --tag " in c and c.endswith(":postgres -") for c in calls) == 1
    assert sum(" TEMPORAL_ADDRESS=" in c for c in calls) == 1
    assert [c.rsplit(" ", 1)[-1] for c in calls if " pg_dump " in c] == [
        "temporal",
        "temporal_visibility",
    ]
    first_start = calls.index(postgres_starts[-2])
    second_start = calls.index(postgres_starts[-1], first_start + 1)
    container = postgres_starts[-1].split("--name ", 1)[1].split()[0]
    assert f"rm -fv {container}" in calls[first_start:second_start]
    assert sum(" pg_restore " in c for c in calls[second_start:]) == 2
    assert any(
        " workflow show --workflow-id postgres19-ping " in c
        for c in calls[second_start:]
    )
