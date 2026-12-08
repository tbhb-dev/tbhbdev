"""Exercise the CLI coverage combiner with raw test artifacts."""

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
from coverage import CoverageData

WORKSPACE = next(
    parent.parent
    for parent in Path(__file__).resolve().parents
    if parent.name == "factory"
)


@pytest.mark.parametrize(
    ("event", "uncovered", "status"),
    [("push", False, 0), ("schedule", True, 2), ("pull_request", True, 0)],
)
def test_cli_coverage_combines_cached_results(
    tmp_path: Path, event: str, uncovered: bool, status: int
) -> None:
    cli = tmp_path / "factory/cli"
    (cli / "src/tbhbdev/nested").mkdir(parents=True)
    (cli / ".coveragerc").write_text("[run]\nrelative_files = true\n")
    (cli / "src/tbhbdev/first.py").write_text(
        "value = 1\nuncovered = 2\n" if uncovered else "value = 1\n"
    )
    (cli / "src/tbhbdev/second.py").write_text("value = 1\n")
    (cli / "src/tbhbdev/nested/third.py").write_text("value = 1\n")
    events = []
    # A cached result from before a deletion still records the deleted module.
    for name in ("first", "second", "nested/third", "deleted"):
        source = f"src/tbhbdev/{name}.py"
        raw = tmp_path / name / "test.outputs/.coverage"
        raw.parent.mkdir(parents=True)
        data = CoverageData(basename=str(raw))
        data.add_arcs({source: [(-1, 1), (1, -1)]})
        data.write()
        events.append(
            {
                "id": {"testResult": {"label": f"//factory/cli/tests:{name}"}},
                "testResult": {
                    "cachedLocally": True,
                    "testActionOutput": [
                        {"name": "test.outputs/.coverage", "uri": raw.as_uri()}
                    ],
                },
            }
        )
    (tmp_path / "events.json").write_text("\n".join(map(json.dumps, events)))
    bazelisk = tmp_path / "bazelisk"
    bazelisk.write_text(r"""#!/usr/bin/env bash
set -euo pipefail
case "$1" in
  query) printf '//factory/cli/tests:%s\n' first second nested/third ;;
  test)
    for arg in "$@"; do
      case "$arg" in
        --nocache_test_results | --test_arg=*) exit 1 ;;
        --nozip_undeclared_test_outputs) exit 1 ;;
        --build_event_json_file=*) cp events.json "${arg#*=}" ;;
      esac
    done
    ;;
  info) printf '%s\n' "$PWD" ;;
  *) exit 1 ;;
esac
""")
    bazelisk.chmod(0o700)
    coverage = tmp_path / "coverage"
    coverage.write_text(
        f'#!/bin/sh\nexec {shlex.quote(sys.executable)} -m coverage "$@"\n'
    )
    coverage.chmod(0o700)
    env = {
        key: val for key, val in os.environ.items() if not key.startswith("COVERAGE_")
    }
    env.update(
        BUILD_WORKSPACE_DIRECTORY=str(tmp_path),
        PATH=f"{tmp_path}:{env['PATH']}",
        GITHUB_EVENT_NAME=event,
    )
    baseline = tmp_path / "coverage-packages.json"
    if event != "pull_request":
        env["CLI_COVERAGE_BASELINE"] = str(baseline)
    script = WORKSPACE / "factory/cli/combine_coverage.sh"
    result = subprocess.run(
        ["bash", str(script), coverage.name], cwd=tmp_path, env=env, check=False
    )
    assert result.returncode == status
    sources = sorted(
        line
        for line in (cli / "coverage.lcov").read_text().splitlines()
        if line.startswith("SF:")
    )
    assert sources == [
        "SF:src/tbhbdev/first.py",
        "SF:src/tbhbdev/nested/third.py",
        "SF:src/tbhbdev/second.py",
    ]
    if event == "pull_request":
        assert not baseline.exists()
    else:
        assert json.loads(baseline.read_text()) == {
            "tbhbdev": {
                "covered_lines": 2,
                "num_statements": 2 + uncovered,
                "covered_branches": 0,
                "num_branches": 0,
            },
            "tbhbdev.nested": {
                "covered_lines": 1,
                "num_statements": 1,
                "covered_branches": 0,
                "num_branches": 0,
            },
        }
