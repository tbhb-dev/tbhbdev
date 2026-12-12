"""Shared helpers for the tests that run steps of the CI workflows."""

import os
import shlex
import subprocess
import sys
from pathlib import Path

import yaml

WORKSPACE = next(
    parent.parent
    for parent in Path(__file__).resolve().parents
    if parent.name == "factory"
)
SHA256SUM = f"""sha256sum() {{
    {shlex.quote(sys.executable)} -I -S -c '
import hashlib
import sys
print(hashlib.sha256(sys.stdin.buffer.read()).hexdigest(), " -")
'
}}
"""


def mapping(value: object) -> dict[object, object]:
    assert isinstance(value, dict)
    return value


def as_list(value: object) -> list[object]:
    assert isinstance(value, list)
    return value


def workflow_jobs(name: str = "ci.yml") -> dict[object, object]:
    workflow_path = WORKSPACE / ".github/workflows" / name
    workflow = mapping(yaml.safe_load(workflow_path.read_text()))
    return mapping(workflow["jobs"])


def workflow_steps(job: object) -> list[dict[object, object]]:
    steps = as_list(mapping(job)["steps"])
    return [mapping(step) for step in steps]


def _shell_command(step: dict[object, object], prefix: str = "") -> list[str]:
    shell = step["shell"]
    script = step["run"]
    assert isinstance(shell, str)
    assert isinstance(script, str)
    return [shell, "-eo", "pipefail", "-c", prefix + script]


def run_shell(
    step: dict[object, object],
    prefix: str = "",
    *,
    cwd: Path | None = None,
    check: bool = True,
    **env: str,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        _shell_command(step, prefix),
        cwd=cwd,
        env={**os.environ, **env},
        check=check,
        capture_output=True,
        text=True,
    )
