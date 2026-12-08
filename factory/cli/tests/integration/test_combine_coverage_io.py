"""Exercise the CLI coverage combiner with raw test artifacts."""

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from coverage import CoverageData

WORKSPACE = next(
    p.parent for p in Path(__file__).resolve().parents if p.name == "factory"
)
COVERAGE_SCRIPT = WORKSPACE / "factory/cli/combine_coverage.sh"


def _git(cwd: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=cwd,
        text=True,
    ).strip()


def _write_coverage_event(
    tmp_path: Path, name: str, source: str, arcs: list[tuple[int, int]]
) -> dict[str, object]:
    raw = tmp_path / name / "test.outputs/.coverage"
    raw.parent.mkdir(parents=True, exist_ok=True)
    data = CoverageData(basename=str(raw))
    data.add_arcs({source: arcs})
    data.write()
    return {
        "id": {"testResult": {"label": f"//factory/cli/tests:{name}"}},
        "testResult": {
            "cachedLocally": True,
            "testActionOutput": [
                {"name": "test.outputs/.coverage", "uri": raw.as_uri()}
            ],
        },
    }


def _run_combine_coverage(
    tmp_path: Path,
    events: list[dict[str, object]],
    query_script: str,
    **extra_env: str,
) -> subprocess.CompletedProcess[str]:
    (tmp_path / "events.json").write_text("\n".join(map(json.dumps, events)))
    bazelisk = tmp_path / "bazelisk"
    bazelisk.write_text(
        f"""#!/usr/bin/env bash
set -euo pipefail
case "$1" in
  query)
    printf '%s\\n' "$2" >>query.log
    {query_script}
    ;;
  test)
    for arg in "$@"; do
      case "$arg" in
        --nocache_test_results | --test_arg=*) exit 1 ;;
        --nozip_undeclared_test_outputs) exit 1 ;;
        --target_pattern_file=*) cp "${{arg#*=}}" tested.log ;;
        --build_event_json_file=*) cp events.json "${{arg#*=}}" ;;
      esac
    done
    ;;
  info) printf '%s\\n' "$PWD" ;;
  *) exit 1 ;;
esac
"""
    )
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
        **extra_env,
    )
    return subprocess.run(
        ["bash", str(COVERAGE_SCRIPT), coverage.name],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _init_coverage_repo(tmp_path: Path, files: dict[str, str]) -> str:
    cli = tmp_path / "factory/cli"
    (cli / "src/tbhbdev").mkdir(parents=True)
    (cli / ".coveragerc").write_text("[run]\nrelative_files = true\n")
    for rel, content in files.items():
        (cli / rel).write_text(content)
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "base")
    return _git(tmp_path, "rev-parse", "HEAD")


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
    events: list[dict[str, object]] = [
        # A cached result from before a deletion still records the deleted module.
        _write_coverage_event(
            tmp_path, name, f"src/tbhbdev/{name}.py", [(-1, 1), (1, -1)]
        )
        for name in ("first", "second", "nested/third", "deleted")
    ]
    baseline = tmp_path / "coverage-packages.json"
    extra_env = {"GITHUB_EVENT_NAME": event}
    if event != "pull_request":
        extra_env["CLI_COVERAGE_BASELINE"] = str(baseline)
    result = _run_combine_coverage(
        tmp_path,
        events,
        "printf '//factory/cli/tests:%s\\n' first second nested/third",
        **extra_env,
    )
    assert result.returncode == status, result.stderr + result.stdout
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


def test_cli_coverage_selects_only_affected_targets_for_pr(tmp_path: Path) -> None:
    base_sha = _init_coverage_repo(
        tmp_path,
        {"src/tbhbdev/first.py": "a = 1\n", "src/tbhbdev/second.py": "b = 1\n"},
    )
    cli = tmp_path / "factory/cli"
    (cli / "src/tbhbdev/first.py").write_text("a = 1\nc = 2\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "pr")

    targets = tmp_path / "affected-targets.txt"
    targets.write_text(
        "//docs:check\n//factory/cli/tests:first\n-//factory/cli/tests:excluded\n"
    )
    events = [
        _write_coverage_event(
            tmp_path, "first", "src/tbhbdev/first.py", [(-1, 1), (1, 2), (2, -1)]
        )
    ]
    result = _run_combine_coverage(
        tmp_path,
        events,
        "printf '//factory/cli/tests:first\\n'",
        COVERAGE_TARGETS=str(targets),
        BASE_SHA=base_sha,
        HEAD_SHA="HEAD",
    )
    assert result.returncode == 0, result.stderr + result.stdout
    assert (tmp_path / "tested.log").read_text().splitlines() == [
        "//factory/cli/tests:first"
    ]
    query = (tmp_path / "query.log").read_text()
    assert "//factory/cli/tests:first" in query
    assert "//docs:check" not in query


def test_cli_coverage_checks_patch_lines_at_merge_base(tmp_path: Path) -> None:
    base_sha = _init_coverage_repo(
        tmp_path,
        {"src/tbhbdev/mod.py": "kept = 1\nuntouched_untested = 2\n"},
    )
    cli = tmp_path / "factory/cli"
    (cli / "src/tbhbdev/mod.py").write_text(
        "kept = 1\nuntouched_untested = 2\nchanged_line = 3\n"
    )
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "pr")

    targets = tmp_path / "affected-targets.txt"
    targets.write_text("//factory/cli/tests:mod\n")

    # Covered changed line passes even when an untouched line is missing.
    covered = [
        _write_coverage_event(
            tmp_path, "mod", "src/tbhbdev/mod.py", [(-1, 1), (1, 3), (3, -1)]
        )
    ]
    ok = _run_combine_coverage(
        tmp_path,
        covered,
        "printf '//factory/cli/tests:mod\\n'",
        COVERAGE_TARGETS=str(targets),
        BASE_SHA=base_sha,
        HEAD_SHA="HEAD",
    )
    assert ok.returncode == 0, ok.stderr + ok.stdout

    # Uncovered changed line fails.
    uncovered = [
        _write_coverage_event(tmp_path, "mod", "src/tbhbdev/mod.py", [(-1, 1), (1, -1)])
    ]
    fail = _run_combine_coverage(
        tmp_path,
        uncovered,
        "printf '//factory/cli/tests:mod\\n'",
        COVERAGE_TARGETS=str(targets),
        BASE_SHA=base_sha,
        HEAD_SHA="HEAD",
    )
    assert fail.returncode != 0
    assert "src/tbhbdev/mod.py" in fail.stdout + fail.stderr

    # New file not measured by any test also fails.
    (cli / "src/tbhbdev/untested.py").write_text("value = 1\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "untested")
    unmeasured = _run_combine_coverage(
        tmp_path,
        covered,
        "printf '//factory/cli/tests:mod\\n'",
        COVERAGE_TARGETS=str(targets),
        BASE_SHA=base_sha,
        HEAD_SHA="HEAD",
    )
    assert unmeasured.returncode != 0
    assert "src/tbhbdev/untested.py" in unmeasured.stdout + unmeasured.stderr


def test_cli_coverage_checks_patch_branches_at_merge_base(tmp_path: Path) -> None:
    base_sha = _init_coverage_repo(
        tmp_path,
        {
            "src/tbhbdev/mod.py": (
                "def f(flag: bool, untouched: bool) -> int:\n"
                "    total = 0\n"
                "    if untouched:\n"
                "        total += 10\n"
                "    return total\n"
            )
        },
    )
    cli = tmp_path / "factory/cli"
    (cli / "src/tbhbdev/mod.py").write_text(
        "def f(flag: bool, untouched: bool) -> int:\n"
        "    total = 0\n"
        "    if untouched:\n"
        "        total += 10\n"
        "    if flag:\n"
        "        total += 1\n"
        "    return total\n"
    )
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "pr")

    targets = tmp_path / "affected-targets.txt"
    targets.write_text("//factory/cli/tests:mod\n")

    # Changed conditional ran (lines 5 and 6) but only took True; 5->7 is missing.
    partial_arcs = [(-1, 1), (1, -1), (-1, 2), (2, 3), (3, 5), (5, 6), (6, 7), (7, -1)]
    partial_events = [
        _write_coverage_event(tmp_path, "mod", "src/tbhbdev/mod.py", partial_arcs)
    ]
    partial = _run_combine_coverage(
        tmp_path,
        partial_events,
        "printf '//factory/cli/tests:mod\\n'",
        COVERAGE_TARGETS=str(targets),
        BASE_SHA=base_sha,
        HEAD_SHA="HEAD",
    )
    assert partial.returncode != 0
    output = partial.stdout + partial.stderr
    assert "src/tbhbdev/mod.py" in output
    assert "5->7" in output

    # Both outcomes pass even though untouched conditional (3->4) is missing.
    full_events = [
        _write_coverage_event(
            tmp_path, "mod", "src/tbhbdev/mod.py", [*partial_arcs, (5, 7)]
        )
    ]
    ok = _run_combine_coverage(
        tmp_path,
        full_events,
        "printf '//factory/cli/tests:mod\\n'",
        COVERAGE_TARGETS=str(targets),
        BASE_SHA=base_sha,
        HEAD_SHA="HEAD",
    )
    assert ok.returncode == 0, ok.stderr + ok.stdout


def _eval_cli_coverage_expr(expr: str, event_name: str, runner_temp: str) -> object:
    inner = expr.removeprefix("${{").removesuffix("}}").strip()
    if inner == "github.event_name != 'push'":
        return event_name != "push"
    expected_targets_expr = (
        "github.event_name != 'push'"
        " && format('{0}/affected-targets.txt', runner.temp) || ''"
    )
    assert inner == expected_targets_expr
    return f"{runner_temp}/affected-targets.txt" if event_name != "push" else ""


@pytest.mark.parametrize(
    ("event_name", "expect_download", "expect_targets"),
    [
        ("push", False, ""),
        ("pull_request", True, "runner-temp/affected-targets.txt"),
        ("merge_group", True, "runner-temp/affected-targets.txt"),
    ],
)
def test_ci_cli_coverage_event_expressions(
    event_name: str, expect_download: bool, expect_targets: str
) -> None:
    workflow = yaml.safe_load((WORKSPACE / ".github/workflows/ci.yml").read_text())
    steps = {step["name"]: step for step in workflow["jobs"]["cli-coverage"]["steps"]}
    download = steps["Download the affected targets"]
    check = steps["Combine coverage from the CLI tests"]
    assert "if" in download
    assert (
        _eval_cli_coverage_expr(str(download["if"]), event_name, "runner-temp")
        is expect_download
    )
    assert (
        _eval_cli_coverage_expr(
            str(check["env"]["COVERAGE_TARGETS"]), event_name, "runner-temp"
        )
        == expect_targets
    )
