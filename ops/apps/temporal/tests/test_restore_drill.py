# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Offline tests for restoring the nightly Temporal dumps."""

import hashlib
import os
import subprocess
from pathlib import Path

import pytest

APP = Path(__file__).parents[1]
DUMPS = ("roles.sql", "temporal.dump", "temporal_visibility.dump")
STEPS = [
    *[f"decrypt {name}" for name in DUMPS],
    "pins",
    "network",
    "postgres",
    "pg_isready",
    "roles",
    "password",
    "restore temporal.dump",
    "restore temporal_visibility.dump",
    "server",
    "health",
    "list",
]

STUBS = {
    "age": """#!/usr/bin/env bash
set -eu
[[ "$1 $2 $4" == "--decrypt --identity --output" && $3 == "$DRILL_IDENTITY" ]]
step="decrypt $(basename "$6" .age)"
echo "$step" >> "$DRILL_STEPS"
[[ "$DRILL_FAIL" != "$step" ]]
cp "$6" "$5"
""",
    "docker": """#!/usr/bin/env bash
set -eu
echo "$*" >> "$DRILL_DOCKER"
case "$*" in
  'compose '*) step=pins ;;
  'network create '*) step=network ;;
  'run '*' POSTGRES_USER=restore_drill '*) step=postgres ;;
  *' pg_isready '*) step=pg_isready ;;
  *' psql '*)
    cat > "$DRILL_INPUT"
    if grep -q 'ALTER ROLE temporal' "$DRILL_INPUT"; then
      step=password
    else
      step=roles
      grep -qx 'roles.sql' "$DRILL_INPUT"
    fi
    ;;
  *' pg_restore '*) step="restore $(cat)" ;;
  'run '*' NUM_HISTORY_SHARDS='*) step=server ;;
  *' operator cluster health '*) step=health ;;
  *' workflow list '*) step=list ;;
  'rm -fv '*) step=containers_removed ;;
  'network rm '*) step=network_removed ;;
  *) exit 99 ;;
esac
echo "$step" >> "$DRILL_STEPS"
[[ "$DRILL_FAIL" != "$step" ]]
case "$step" in
  pins)
    printf '%s\\n' '{"services":{"schema":{"image":"registry/cache/dockerhub/temporalio/admin-tools:1.32.2@sha256:admin"},"temporal":{"image":"registry/cache/dockerhub/temporalio/server:1.32.2@sha256:server"}}}'
    ;;
  list) printf '%s\\n' "$DRILL_LIST" ;;
esac
""",
    "sleep": "#!/bin/sh\nexit 0\n",
}


@pytest.mark.parametrize(
    ("failure", "workflows"),
    [
        ("", '[{"execution":{"workflowId":"restored"}}]'),
        ("missing manifest", ""),
        ("missing checksum", ""),
        ("checksum mismatch", ""),
        ("decrypt temporal.dump", ""),
        ("pins", ""),
        ("network", ""),
        ("postgres", ""),
        ("pg_isready", ""),
        ("roles", ""),
        ("password", ""),
        ("restore temporal.dump", ""),
        ("restore temporal_visibility.dump", ""),
        ("server", ""),
        ("health", ""),
        ("list", '[{"execution":{"workflowId":"restored"}}]'),
        ("empty list", "[]"),
        ("invalid list", "unexpected output"),
    ],
)
def test_restore_drill(tmp_path: Path, failure: str, workflows: str) -> None:
    dumps = tmp_path / "nightly set"
    dumps.mkdir()
    identity = tmp_path / "age identity"
    identity.touch()
    checksums = []
    for name in DUMPS:
        data = f"{name}\n".encode()
        (dumps / f"{name}.age").write_bytes(data)
        checksums.append(f"{hashlib.sha256(data).hexdigest()}  {name}.age\n")
    if failure == "checksum mismatch":
        (dumps / "temporal_visibility.dump.age").write_bytes(b"corrupt")
    if failure != "missing manifest":
        (dumps / "SHA256SUMS").write_text(
            "".join(checksums[:-1] if failure == "missing checksum" else checksums)
            + f"{'0' * 64}  unrelated.dump.age\n",
            encoding="ascii",
        )

    for name, body in STUBS.items():
        stub = tmp_path / name
        stub.write_text(body, encoding="utf-8")
        stub.chmod(0o755)
    steps = tmp_path / "steps"
    steps.touch()
    docker = tmp_path / "docker.log"
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    result = subprocess.run(
        ["bash", str(APP / "restore-drill.sh"), str(dumps), str(identity)],
        env={
            **os.environ,
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "TMPDIR": str(scratch),
            "DRILL_IDENTITY": str(identity),
            "DRILL_STEPS": str(steps),
            "DRILL_DOCKER": str(docker),
            "DRILL_INPUT": str(tmp_path / "sql"),
            "DRILL_FAIL": failure,
            "DRILL_LIST": workflows,
        },
        capture_output=True,
        check=False,
        text=True,
        timeout=20,
    )

    assert (result.returncode != 0) == bool(failure), result.stderr
    assert not list(scratch.iterdir())
    completed = steps.read_text(encoding="utf-8").splitlines()
    if failure in {"missing manifest", "missing checksum", "checksum mismatch"}:
        assert completed == []
        assert not docker.exists()
        assert "checksum" in result.stderr.lower()
        return

    stop = STEPS.index(failure) if failure in STEPS else len(STEPS) - 1
    assert list(dict.fromkeys(completed))[: stop + 1] == STEPS[: stop + 1]
    if stop > STEPS.index("network"):
        assert completed[-2:] == ["containers_removed", "network_removed"]
        assert set(completed) == {*STEPS[: stop + 1], *completed[-2:]}
    else:
        assert set(completed) == set(STEPS[: stop + 1])

    if not failure:
        calls = docker.read_text(encoding="utf-8").splitlines()
        network_call = next(c for c in calls if c.startswith("network create "))
        assert " --internal " in network_call
        assert "gateway_mode_ipv4=isolated" in network_call
        network = network_call.split()[-1]
        for call in (c for c in calls if c.startswith("run ")):
            assert f" --network {network} " in call
            assert " --publish" not in call and " -p " not in call
        assert any("temporalio/server:1.32.2@sha256:server" in c for c in calls)
        assert (
            sum(
                " pg_restore " in c and " --create --exit-on-error " in c for c in calls
            )
            == 2
        )
        assert sum(" psql " in c and " ON_ERROR_STOP=1" in c for c in calls) == 2
        assert any(
            "temporalio/admin-tools:1.32.2@sha256:admin" in c
            and "workflow list --namespace factory" in c
            for c in calls
        )
        assert "factory" in result.stdout
