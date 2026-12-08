"""Exercise the root CI workflow and its prose hooks."""

import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from coverage import CoverageData

WORKSPACE = next(
    parent.parent
    for parent in Path(__file__).resolve().parents
    if parent.name == "factory"
)
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
SHA256SUM = f"""sha256sum() {{
    {shlex.quote(sys.executable)} -I -S -c '
import hashlib
import sys
print(hashlib.sha256(sys.stdin.buffer.read()).hexdigest(), " -")
'
}}
"""


def _mapping(value: object) -> dict[object, object]:
    assert isinstance(value, dict)
    return value


def _list(value: object) -> list[object]:
    assert isinstance(value, list)
    return value


def _workflow_jobs(name: str = "ci.yml") -> dict[object, object]:
    workflow_path = WORKSPACE / ".github/workflows" / name
    workflow = _mapping(yaml.safe_load(workflow_path.read_text()))
    return _mapping(workflow["jobs"])


def _workflow_steps(job: object) -> list[dict[object, object]]:
    steps = _list(_mapping(job)["steps"])
    return [_mapping(step) for step in steps]


def _shell_command(step: dict[object, object], prefix: str = "") -> list[str]:
    shell = step["shell"]
    script = step["run"]
    assert isinstance(shell, str)
    assert isinstance(script, str)
    return [shell, "-eo", "pipefail", "-c", prefix + script]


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
    script = WORKSPACE / "factory/cli/combine_coverage.sh"
    return subprocess.run(
        ["bash", str(script), coverage.name],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_cli_coverage_combines_cached_results(tmp_path: Path) -> None:
    cli = tmp_path / "factory/cli"
    (cli / "src/tbhbdev").mkdir(parents=True)
    (cli / ".coveragerc").write_text("[run]\nrelative_files = true\n")
    events = []
    # A cached result from before a deletion still records the deleted module.
    for name in ("first", "second", "deleted"):
        source = f"src/tbhbdev/{name}.py"
        if name != "deleted":
            (cli / source).write_text("value = 1\n")
        events.append(_write_coverage_event(tmp_path, name, source, [(-1, 1), (1, -1)]))
    result = _run_combine_coverage(
        tmp_path, events, "printf '//factory/cli/tests:%s\\n' first second"
    )
    assert result.returncode == 0, result.stderr
    sources = sorted(
        line
        for line in (cli / "coverage.lcov").read_text().splitlines()
        if line.startswith("SF:")
    )
    assert sources == ["SF:src/tbhbdev/first.py", "SF:src/tbhbdev/second.py"]


def _init_coverage_repo(tmp_path: Path, files: dict[str, str]) -> str:
    cli = tmp_path / "factory/cli"
    (cli / "src/tbhbdev").mkdir(parents=True)
    (cli / ".coveragerc").write_text("[run]\nrelative_files = true\n")
    for rel, content in files.items():
        (cli / rel).write_text(content)
    subprocess.run([*GIT, "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run([*GIT, "add", "."], cwd=tmp_path, check=True)
    subprocess.run([*GIT, "commit", "-q", "-m", "base"], cwd=tmp_path, check=True)
    return subprocess.check_output(
        [*GIT, "rev-parse", "HEAD"], cwd=tmp_path, text=True
    ).strip()


def test_cli_coverage_selects_only_affected_targets_for_pr(tmp_path: Path) -> None:
    base_sha = _init_coverage_repo(
        tmp_path,
        {"src/tbhbdev/first.py": "a = 1\n", "src/tbhbdev/second.py": "b = 1\n"},
    )
    cli = tmp_path / "factory/cli"
    (cli / "src/tbhbdev/first.py").write_text("a = 1\nc = 2\n")
    subprocess.run([*GIT, "add", "."], cwd=tmp_path, check=True)
    subprocess.run([*GIT, "commit", "-q", "-m", "pr"], cwd=tmp_path, check=True)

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
    subprocess.run([*GIT, "add", "."], cwd=tmp_path, check=True)
    subprocess.run([*GIT, "commit", "-q", "-m", "pr"], cwd=tmp_path, check=True)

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
    subprocess.run([*GIT, "add", "."], cwd=tmp_path, check=True)
    subprocess.run([*GIT, "commit", "-q", "-m", "untested"], cwd=tmp_path, check=True)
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


def test_cli_tests_collect_coverage_in_every_run() -> None:
    # Coverage flags on the command line change the action key, so Bazel would
    # rerun every test a shard already ran. The target itself carries them.
    pytest_bzl = (WORKSPACE / "factory/cli/tests/pytest.bzl").read_text()
    assert '"--cov=tbhbdev"' in pytest_bzl
    assert '"--cov-branch"' in pytest_bzl


def _run_shell(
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


def _run_ci_test_shard(
    test: dict[object, object], fake_bazel: str, targets: Path, shard: int
) -> list[str]:
    return _run_shell(
        test,
        fake_bazel,
        TARGETS=str(targets),
        RUNNER_TEMP=str(targets.parent),
        SHARD=str(shard),
        SHARD_COUNT="4",
    ).stdout.splitlines()


def test_ci_shards_affected_targets(tmp_path: Path) -> None:
    jobs = _workflow_jobs()
    affected = _mapping(jobs["affected-targets"])
    bazel = _mapping(jobs["bazel"])
    strategy = _mapping(bazel["strategy"])
    shards = _list(_mapping(strategy["matrix"])["shard"])
    assert shards == [1, 2, 3, 4]
    assert strategy["fail-fast"] is False
    assert bazel["needs"] == "affected-targets"
    assert "outputs" not in bazel
    assert {"affected-targets", "bazel"}.issubset(
        _list(_mapping(jobs["conclusion"])["needs"])
    )

    checkout, setup, cache, selector, publish, upload = _workflow_steps(affected)
    assert affected["environment"] == bazel["environment"]
    assert affected["runs-on"] == "ubuntu-26.04"
    assert bazel["runs-on"] == "${{ matrix.runner }}"
    assert _mapping(strategy["matrix"])["runner"] == ["ubuntu-26.04"]
    # The macOS shard runs only the tests tagged `macos`, on a Mac.
    assert _mapping(strategy["matrix"])["include"] == [
        {"shard": "macos", "runner": "xcode-27"}
    ]
    assert _mapping(checkout["with"])["fetch-depth"] == 0
    assert setup["uses"] == "./.github/actions/setup-bazel-ci"
    assert selector["uses"] == "./.github/actions/affected-targets"
    assert selector["with"] == {"base": "${{ inputs.base }}"}
    assert publish["id"] == "selection"
    assert affected["outputs"] == {
        "count": "${{ steps.affected.outputs.count }}",
        "digest": "${{ steps.selection.outputs.digest }}",
        "cli": "${{ steps.selection.outputs.cli }}",
    }
    assert str(upload["uses"]).startswith("actions/upload-artifact@")
    assert upload["with"] == {
        "name": "affected-targets",
        "path": "${{ runner.temp }}/affected-targets.txt",
        "retention-days": 3,
        "if-no-files-found": "error",
    }

    steps = _workflow_steps(bazel)
    assert cache in steps
    assert all(step.get("uses") != selector["uses"] for step in steps)
    download = next(s for s in steps if s["name"] == "Download the affected targets")
    assert str(download["uses"]).startswith("actions/download-artifact@")
    assert download["with"] == {
        "name": "affected-targets",
        "path": "${{ runner.temp }}",
    }
    assert "if" not in download
    test = next(step for step in steps if step["name"] == "Test")
    assert steps.index(download) < steps.index(test)
    assert test["if"] == "needs.affected-targets.outputs.count != '0'"
    assert test["env"] == {
        "TARGETS": "${{ runner.temp }}/affected-targets.txt",
        "SHARD": "${{ matrix.shard }}",
        # Not strategy.job-total, which counts the macOS shard too.
        "SHARD_COUNT": len(shards),
    }

    targets = tmp_path / "affected targets.txt"
    fake_bazel = (
        'bazel() { [[ "$1 $2 $3 $4" == "test --config=ci --build_tests_only'
        ' --test_tag_filters=-macos" ]] && cat "${5#--target_pattern_file=}"; }\n'
    )
    targets.write_text("//:d\n//:a\n//:e\n//:b\n//:c\n")
    for shard in shards:
        assert isinstance(shard, int)
        expected = sorted(["//:d", "//:a", "//:e", "//:b", "//:c"])[shard - 1 :: 4]
        out = [*expected, "-//:gitleaks_history_test"]
        assert _run_ci_test_shard(test, fake_bazel, targets, shard) == out
    targets.write_text("")
    assert _run_ci_test_shard(test, fake_bazel, targets, 1) == [
        "No targets in shard 1."
    ]


def _split_shard_lines(lines: list[str]) -> tuple[list[str], list[str]]:
    pos = [x for x in lines if not x.startswith("-")]
    return pos, [x for x in lines if x.startswith("-")]


def test_ci_shards_fallback_by_package_weight(tmp_path: Path) -> None:
    bazel = _mapping(_workflow_jobs()["bazel"])
    test = next(step for step in _workflow_steps(bazel) if step["name"] == "Test")
    targets = tmp_path / "affected targets.txt"
    pkgs = [f"//{p}:all" for p in "abcd"] + ["@r//1:all", "@r//2:all"]
    pkg_weights = dict(zip(pkgs, [6, 4, 3, 2, 2, 1], strict=True))
    labels = " ".join(
        f"{p[:-4]}:t{i}" for p, n in pkg_weights.items() for i in range(n)
    )
    fake_bazel = (
        "bazel() { if [[ $1 == query ]]; then"
        ' [[ "$2 $3" == "--config=ci --output=label" &&'
        " $4 == *\"kind('.*_test rule|test_suite rule'\"* &&"
        ' $4 == *"//:gitleaks_history_test"* ]];'
        f" printf '%s\\n' {labels}; else"
        ' [[ "$1 $2 $3 $4" == "test --config=ci --build_tests_only'
        ' --test_tag_filters=-macos" ]];'
        ' cat "${5#--target_pattern_file=}"; fi; }\n'
    )
    exclusions = ["-//:manual", "-@rules//:manual"]
    targets.write_text("".join(f"{t}\n" for t in ["@r//...", "//...", *exclusions]))
    runs = [
        _split_shard_lines(_run_ci_test_shard(test, fake_bazel, targets, s))
        for s in (1, 2, 3, 4)
    ]
    for pos, neg in runs:
        assert pos
        assert all(p.endswith(":all") for p in pos)
        assert neg == [*exclusions, "-//:gitleaks_history_test"]
    assigned = [pkg for pos, _ in runs for pkg in pos]
    assert len(assigned) == len(set(assigned))
    assert set(assigned) == set(pkg_weights)
    weights = [sum(pkg_weights[p] for p in pos) for pos, _ in runs]
    assert max(weights) - min(weights) <= 2


@pytest.mark.parametrize(
    ("targets", "expected", "cli"),
    [
        (b"//:b\n//:a\n", b"//:a\n//:b\n", "false"),
        (b"", b"", "false"),
        (b"//...\n-//:manual\n", b"-//:manual\n//...\n", "true"),
        (b"//factory/cli/t:t\n//:a\n", b"//:a\n//factory/cli/t:t\n", "true"),
        (b"//factory/clinic:t\n@r//...\n", b"//factory/clinic:t\n@r//...\n", "false"),
    ],
)
def test_ci_publishes_affected_targets(
    tmp_path: Path, targets: bytes, expected: bytes, cli: str
) -> None:
    steps = _workflow_steps(_workflow_jobs()["affected-targets"])
    publish = next(step for step in steps if step.get("id") == "selection")
    all_targets = b"//..." in targets.splitlines()
    assert _mapping(publish["env"])["REASON"] == "${{ steps.affected.outputs.reason }}"
    source = tmp_path / "targets.txt"
    source.write_bytes(targets)
    log = source.with_name("target-determinator.log")
    log.write_text("//:a Changes: changed source\n")
    output = tmp_path / "output"
    summary = tmp_path / "summary"
    sorted_targets = tmp_path / "affected-targets.txt"
    run = _run_shell(
        publish,
        SHA256SUM,
        TARGETS=str(source),
        SORTED_TARGETS=str(sorted_targets),
        ALL=str(all_targets).lower(),
        REASON="target-determinator failed with exit status 1: progress 50%0A",
        GITHUB_OUTPUT=str(output),
        GITHUB_STEP_SUMMARY=str(summary),
    )
    assert sorted_targets.read_bytes() == expected
    out = dict(line.split("=", 1) for line in output.read_text().splitlines())
    assert out == {"digest": hashlib.sha256(expected).hexdigest(), "cli": cli}
    warning = (
        "::warning::Affected target selection fell back to every test "
        "(target-determinator failed with exit status 1: progress 50%250A)."
    )
    before_logs = run.stdout.split("::stop-commands::", 1)[0].splitlines()
    assert ("::warning::" in run.stdout) == all_targets
    assert (warning in before_logs) == all_targets
    labels = expected.decode().splitlines()
    for printed in (run.stdout, summary.read_text()):
        lines = [line.removeprefix("  | ").strip() for line in printed.splitlines()]
        assert [line for line in lines if line in labels] == labels
        if not labels:
            assert "No affected targets." in lines
    assert log.read_text().strip() in run.stdout


@pytest.mark.parametrize(
    ("changed", "targets", "cli", "trigger"),
    [
        # A Go edit reaches the CLI tests through the root repo_files.
        (
            ["go/main.go", "go.mod"],
            b"//factory/cli/t:t\n",
            "false",
            ("pull_request", "HEAD^"),
        ),
        (
            ["lib/x.go"],
            b"//:a\n",
            "false",
            ("pull_request", "HEAD^"),
        ),
        (
            ["factory/cli/src/tbhbdev/x.py"],
            b"//factory/cli/t:t\n",
            "true",
            ("pull_request", "HEAD^"),
        ),
        (
            ["go/main.go", "factory/cli/src/tbhbdev/x.py"],
            b"//factory/cli/t:t\n",
            "true",
            ("pull_request", "HEAD^"),
        ),
        (
            ["go/main.go", "docs/guide.md"],
            b"//factory/cli/t:t\n",
            "true",
            ("pull_request", "HEAD^"),
        ),
        # The fallback to every target can't tell what a change reaches.
        (
            ["go/main.go"],
            b"//...\n",
            "true",
            ("pull_request", "HEAD^"),
        ),
        (
            ["factory/cli/src/tbhbdev/x.py"],
            b"//...\n",
            "true",
            ("pull_request", "HEAD^"),
        ),
        # A blank-base manual dispatch diffs against the first parent.
        (
            ["go/main.go"],
            b"//factory/cli/t:t\n",
            "false",
            ("workflow_dispatch", ""),
        ),
        (
            ["go/main.go", "factory/cli/src/tbhbdev/x.py"],
            b"//factory/cli/t:t\n",
            "true",
            ("workflow_dispatch", ""),
        ),
        (
            ["go/main.go"],
            b"//...\n",
            "true",
            ("workflow_dispatch", ""),
        ),
        (
            ["go/main.go"],
            b"//factory/cli/t:t\n",
            "false",
            ("workflow_dispatch", "HEAD^"),
        ),
        (
            ["docs/guide.md"],
            b"//factory/cli/t:t\n",
            "true",
            ("workflow_dispatch", "HEAD^"),
        ),
    ],
)
def test_ci_skips_cli_coverage_for_go_only_edits(
    tmp_path: Path,
    changed: list[str],
    targets: bytes,
    cli: str,
    trigger: tuple[str, str],
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run([*GIT, "init", "--quiet"], cwd=repo, check=True)
    (repo / "base.txt").write_text("base\n")
    subprocess.run([*GIT, "add", "--all"], cwd=repo, check=True)
    subprocess.run([*GIT, "commit", "--quiet", "-m", "base"], cwd=repo, check=True)
    for path in changed:
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text("changed\n")
    subprocess.run([*GIT, "add", "--all"], cwd=repo, check=True)
    subprocess.run([*GIT, "commit", "--quiet", "-m", "head"], cwd=repo, check=True)

    steps = _workflow_steps(_workflow_jobs()["affected-targets"])
    publish = next(step for step in steps if step.get("id") == "selection")
    source = tmp_path / "targets.txt"
    source.write_bytes(targets)
    output = tmp_path / "output"
    _run_shell(
        publish,
        SHA256SUM,
        cwd=repo,
        TARGETS=str(source),
        SORTED_TARGETS=str(tmp_path / "affected-targets.txt"),
        GITHUB_OUTPUT=str(output),
        GITHUB_STEP_SUMMARY=str(tmp_path / "summary"),
        ALL=str(targets == b"//...\n").lower(),
        EVENT=trigger[0],
        BASE_SHA=trigger[1],
        HEAD_SHA="HEAD",
    )
    selected = dict(line.split("=", 1) for line in output.read_text().splitlines())
    assert selected["cli"] == cli


def test_ci_test_steps_do_not_exclude_slow_external() -> None:
    jobs = _workflow_jobs()
    test_runs: list[str] = []
    for job in jobs.values():
        for step in _workflow_steps(job):
            script = step.get("run")
            if isinstance(script, str) and re.search(
                r"\bbazel(?:isk)?\s+test\b", script
            ):
                test_runs.append(script)
    assert test_runs
    for script in test_runs:
        # Only the macOS split filters by tag.
        filters = re.findall(r"--test_tag_filters=(\S+)", script)
        assert set(filters) <= {"macos", "-macos"}
        assert "slow-external" not in script


def test_ci_gates_merges_on_bazel_jobs_only() -> None:
    jobs = _workflow_jobs()
    required = {
        "affected-targets",
        "bazel",
        "cli-coverage",
        "gazelle-current",
        "design-report",
        "pr-size",
        "release-assets",
        "release-run",
    }
    assert set(jobs) == required | {"conclusion", "publish-go-modules"}
    assert set(_list(_mapping(jobs["conclusion"])["needs"])) == required


@pytest.mark.parametrize(("bypass", "status"), [("always", 0), ("never", 1)])
def test_ci_go_module_publisher_requires_an_authorized_app(
    bypass: str, status: int
) -> None:
    job = _mapping(_workflow_jobs()["publish-go-modules"])
    assert "github.event_name == 'push' && github.ref == 'refs/heads/main'" in str(
        job["if"]
    )
    assert job["environment"] == "go-module-release"
    step = next(s for s in _workflow_steps(job) if s["name"] == "Verify tag rulesets")
    rulesets = [
        {
            "target": "tag",
            "enforcement": "active",
            "current_user_can_bypass": mode,
            "conditions": {
                "ref_name": {
                    "include": [
                        "refs/tags/factory/config/v*",
                        "refs/tags/factory/x/v*",
                    ],
                    "exclude": (),
                }
            },
            "rules": [{"type": name} for name in rules],
        }
        for mode, rules in [(bypass, ["creation"]), ("never", ["update", "deletion"])]
    ]
    stub = r"""gh() {
  case $2 in
    */rulesets/1) printf '%s\n' "$CREATION_RULES" ;;
    */rulesets/2) printf '%s\n' "$IMMUTABILITY_RULES" ;;
  esac
}
"""
    result = _run_shell(
        step,
        stub,
        check=False,
        GITHUB_REPOSITORY="org/repo",
        CREATION_RULESET="1",
        IMMUTABILITY_RULESET="2",
        CREATION_RULES=json.dumps(rulesets[0]),
        IMMUTABILITY_RULES=json.dumps(rulesets[1]),
    )
    assert result.returncode == status, result.stderr


def test_ci_design_report_enforces_go_package_budgets() -> None:
    report = _mapping(_workflow_jobs()["design-report"])
    events = ("pull_request", "merge_group")
    assert report["if"] == " || ".join(f"github.event_name == '{e}'" for e in events)

    steps = _workflow_steps(report)
    run = next(str(step["run"]) for step in steps if "run" in step)
    assert "bazel run" in run
    assert "@tbhb_rules//lint/private/design_report" in run
    assert "--go go-base.json go-head.json" in run
    upload = _mapping(steps[-1]["with"])
    assert str(steps[-1]["uses"]).startswith("actions/upload-artifact@")
    assert upload["name"] == "design-report"
    assert upload["path"] == "design-report.md"


def test_post_merge_checks_workflow_is_gone() -> None:
    assert not (WORKSPACE / ".github/workflows/post-merge-checks.yml").exists()


def test_ci_cli_coverage_gates_the_merge() -> None:
    jobs = _workflow_jobs()
    bazel = _mapping(jobs["bazel"])
    coverage = _mapping(jobs["cli-coverage"])
    assert coverage["name"] == "factory/cli branch coverage"
    assert coverage["needs"] == "affected-targets"
    assert coverage["if"] == "needs.affected-targets.outputs.cli == 'true'"
    assert _mapping(jobs["affected-targets"])["outputs"] == {
        "count": "${{ steps.affected.outputs.count }}",
        "digest": "${{ steps.selection.outputs.digest }}",
        "cli": "${{ steps.selection.outputs.cli }}",
    }
    assert coverage["runs-on"] == "ubuntu-26.04"
    assert coverage["environment"] == bazel["environment"]
    assert "cli-coverage" in _list(_mapping(jobs["conclusion"])["needs"])

    checkout, setup, cache, download, check = _workflow_steps(coverage)
    bazel_steps = {step["name"]: step for step in _workflow_steps(bazel)}
    assert checkout == bazel_steps["Checkout"]
    bazel_setup = bazel_steps["Set up Bazel for CI"]
    assert setup == {
        **bazel_setup,
        "with": {
            **_mapping(bazel_setup["with"]),
            "disk-cache": "${{ github.workflow }}-${{ github.job }}-ubuntu-26.04",
        },
    }
    assert cache == bazel_steps["Use the remote cache"]
    assert download == bazel_steps["Download the affected targets"]
    assert _mapping(check["env"]) == {
        "COVERAGE_TARGETS": "${{ runner.temp }}/affected-targets.txt",
        "BASE_SHA": (
            "${{ github.event.pull_request.base.sha"
            " || github.event.merge_group.base_sha || inputs.base }}"
        ),
        "HEAD_SHA": "${{ github.event.merge_group.head_sha || github.sha }}",
    }
    assert check["run"] == "bazelisk run --config=ci //factory/cli:coverage"


@pytest.mark.parametrize(
    ("event", "cli"),
    [("pull_request", "true"), ("pull_request", "false"), ("merge_group", "false")],
)
def test_ci_conclusion_accepts_a_skipped_cli_coverage_only_when_unselected(
    event: str, cli: str
) -> None:
    conclusion = _mapping(_workflow_jobs()["conclusion"])
    needs: dict[object, dict[str, object]] = {
        job: {"result": "success"} for job in _list(conclusion["needs"])
    }
    digest = hashlib.sha256(b"//:tests\n").hexdigest()
    needs["affected-targets"]["outputs"] = {"digest": digest, "cli": cli}
    needs["cli-coverage"]["result"] = "success" if cli == "true" else "skipped"
    step = next(step for step in _workflow_steps(conclusion) if "run" in step)

    def conclude(needs: dict[object, dict[str, object]]) -> int:
        return _run_shell(
            step, SHA256SUM, check=False, EVENT=event, NEEDS=json.dumps(needs)
        ).returncode

    assert conclude(needs) == 0
    if cli == "true":
        needs["cli-coverage"]["result"] = "skipped"
        assert conclude(needs) != 0


@pytest.mark.parametrize(
    ("event", "targets", "pr_size", "accepted"),
    [
        ("pull_request", b"//:tests\n", "success", True),
        ("pull_request", b"", "success", True),
        ("pull_request", b"//:tests\n", "skipped", False),
        ("pull_request", b"//:tests\n", "failure", False),
        ("merge_group", b"//:tests\n", "skipped", True),
        ("merge_group", b"//:tests\n", "success", True),
        ("workflow_dispatch", b"//:tests\n", "skipped", True),
        ("pull_request", None, "success", False),
    ],
)
def test_ci_conclusion_requires_the_selection_digest(
    event: str, targets: bytes | None, pr_size: str, accepted: bool
) -> None:
    conclusion = _mapping(_workflow_jobs()["conclusion"])
    needs: dict[object, dict[str, object]] = {
        job: {"result": "success"} for job in _list(conclusion["needs"])
    }
    needs["pr-size"]["result"] = pr_size
    if event == "workflow_dispatch":
        needs["design-report"]["result"] = "skipped"
    digest = hashlib.sha256(targets).hexdigest() if targets is not None else ""
    needs["affected-targets"]["outputs"] = {"digest": digest}

    step = next(step for step in _workflow_steps(conclusion) if "run" in step)
    run = _run_shell(step, SHA256SUM, check=False, EVENT=event, NEEDS=json.dumps(needs))
    assert (run.returncode == 0) == accepted, run.stderr


@pytest.mark.parametrize(
    "job", ["affected-targets", "bazel", "cli-coverage", "design-report"]
)
def test_ci_conclusion_rejects_failed_selection_or_shard(job: str) -> None:
    conclusion = _workflow_jobs()["conclusion"]
    needs: dict[object, dict[str, object]] = {
        name: {"result": "success"} for name in _list(_mapping(conclusion)["needs"])
    }
    digest = hashlib.sha256(b"//:tests\n").hexdigest()
    needs["affected-targets"]["outputs"] = {"digest": digest}
    needs[job]["result"] = "failure"
    step = next(step for step in _workflow_steps(conclusion) if "run" in step)
    run = _run_shell(
        step, SHA256SUM, check=False, EVENT="pull_request", NEEDS=json.dumps(needs)
    )
    assert run.returncode != 0
    assert run.stderr.strip() == "A required job did not succeed."


@pytest.fixture
def prose_repo(tmp_path: Path) -> tuple[str, dict[str, str]]:
    imported_copy = "imported [guide].md"
    (tmp_path / imported_copy).write_text("A prose finding.\n")
    (tmp_path / "clean.md").write_text("Clean prose.\n")
    skip_list = tmp_path / ".github/prose-lint-debt.txt"
    skip_list.parent.mkdir()
    script = Path(".github/prose-lint.sh")
    (tmp_path / script).write_bytes((WORKSPACE / script).read_bytes())
    wrapper = Path("lib/rules/lint/cspell_advisory.py")
    source = WORKSPACE / wrapper
    if not source.is_file():
        source = Path(__file__).parent.parent / "cspell_advisory_fixture.py"
    (tmp_path / wrapper).parent.mkdir(parents=True)
    (tmp_path / wrapper).write_bytes(source.read_bytes())
    skip_list.write_text(f"# Example import\n\n{imported_copy}\n")

    subprocess.run(["git", "init", "--quiet"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "--all"], cwd=tmp_path, check=True)

    fake_linter = r"""#!/bin/bash
for path in "$@"; do
    [[ $path == *.md ]] || continue
    printf '%s: %s\n' "${0##*/}" "$path"
    if grep -qF 'A prose finding.' "$path"; then
        if [[ ${0##*/} == cspell && -n ${CSPELL_TEST_ISSUE:-} ]]; then
            printf '%s:1:1 - %s\n' "$path" "$CSPELL_TEST_ISSUE"
        fi
        exit 1
    fi
done
"""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ["vale", "cspell", "rumdl"]:
        tool = bin_dir / name
        tool.write_text(fake_linter)
        tool.chmod(0o755)

    # `bazel run [flags] LABEL -- ARGS` runs the linter named by the label.
    bazel = bin_dir / "bazel"
    bazel.write_text(
        """#!/bin/bash
[[ $1 == run ]] || exit 2
shift
while [[ $1 != -- && $1 != @*//:* && $1 != //:* ]]; do shift; done
name=${1##*:}
shift
[[ $name == vale_sync ]] && exit 0
[[ $1 == -- ]] && shift
exec "${0%/*}/$name" "$@"
"""
    )
    bazel.chmod(0o755)

    python = bin_dir / "python3"
    python.write_text(f'#!/bin/bash\nexec {shlex.quote(sys.executable)} "$@"\n')
    python.chmod(0o755)

    mise = bin_dir / "mise"
    mise.write_text(
        '#!/bin/bash\n[[ $1 == exec && $2 == -- ]] || exit 2\nshift 2\nexec "$@"\n'
    )
    mise.chmod(0o755)
    return imported_copy, {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}


@pytest.mark.parametrize("case", ["listed", "unlisted", "missing"])
def test_prose_skip_list(
    tmp_path: Path, prose_repo: tuple[str, dict[str, str]], case: str
) -> None:
    imported_copy, env = prose_repo
    skip_list = tmp_path / ".github/prose-lint-debt.txt"
    if case == "unlisted":
        skip_list.write_text("")
    if case == "missing":
        skip_list.write_text(f"{imported_copy}\nremoved.md\n")

    run = subprocess.run(
        ["bash", ".github/prose-lint.sh", "vale", imported_copy, "clean.md"],
        cwd=tmp_path,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )

    if case == "listed":
        assert run.returncode == 0, run.stderr
        assert run.stdout.splitlines() == ["vale: clean.md"]
    elif case == "unlisted":
        assert run.returncode != 0
        assert f"vale: {imported_copy}" in run.stdout.splitlines()
    else:
        assert run.returncode != 0
        msg = "Prose skip list entry must name an existing Markdown file: removed.md"
        assert msg in run.stderr


def test_ci_has_no_prose_job() -> None:
    jobs = _workflow_jobs()
    assert "prose" not in jobs
    assert "prose" not in _list(_mapping(jobs["conclusion"])["needs"])


def test_prose_test_tool_skips_listed_markdown(
    tmp_path: Path, prose_repo: tuple[str, dict[str, str]]
) -> None:
    imported_copy, env = prose_repo
    runfiles = tmp_path / "runfiles"
    (runfiles / "pin").mkdir(parents=True)
    tool = runfiles / "pin/tool"
    tool.write_text('#!/bin/bash\nprintf "%s\\n" "$@"\n')
    tool.chmod(0o755)
    cmd = ["bash", ".github/prose-lint.sh", "test-tool", "pin/tool", "--no-exit", "."]
    run = subprocess.run(
        cmd,
        cwd=tmp_path,
        env={**env, "RUNFILES_DIR": str(runfiles)},
        check=False,
        capture_output=True,
        text=True,
    )
    assert run.returncode == 0, run.stderr
    assert run.stdout.splitlines() == ["./clean.md"]
    assert (tmp_path / imported_copy).exists()


def test_ci_has_no_ruff_format_job() -> None:
    # Python formatting is the root //:format_test Bazel test, which the
    # affected-targets step selects when Python changes.
    workflow = _workflow_jobs()
    assert "ruff-format" not in workflow
    assert "ruff-format" not in _list(_mapping(workflow["conclusion"])["needs"])


def _pre_commit_config() -> dict[object, object]:
    path = WORKSPACE / ".pre-commit-config.yaml"
    config = _mapping(yaml.safe_load(path.read_text()))
    assert config.get("files", "") == ""
    return config


@pytest.mark.parametrize(
    "path",
    [
        "lib/rules/e2e/smoke/testdata/proofs/cspell_bad/notes.md",
        "lib/rules/e2e/smoke/testdata/proofs/rumdl_bad/bad.md",
    ],
)
def test_prose_hooks_exclude_smoke_fixtures(path: str) -> None:
    exclude = _pre_commit_config()["exclude"]
    assert isinstance(exclude, str)
    assert re.search(exclude, path)


def _prose_hook(name: str) -> dict[object, object]:
    for repo in _list(_pre_commit_config()["repos"]):
        for entry in _list(_mapping(repo)["hooks"]):
            hook = _mapping(entry)
            if hook["id"] == name:
                return hook
    pytest.fail(f"Missing {name} hook")


@pytest.mark.parametrize(
    ("name", "issue", "status"),
    [("cspell", "", 1), ("cspell", "Unknown word (adrs)", 0), ("rumdl", "", 1)],
)
def test_prose_hook_checks_listed_markdown(
    tmp_path: Path,
    prose_repo: tuple[str, dict[str, str]],
    name: str,
    issue: str,
    status: int,
) -> None:
    imported_copy, env = prose_repo
    hook = _prose_hook(name)
    assert (
        hook.get("files", ""),
        hook.get("exclude", "^$"),
        hook.get("types"),
        hook.get("types_or", []),
        hook.get("exclude_types", []),
        hook.get("pass_filenames", True),
    ) == ("", "^$", ["markdown"], [], [], True)
    entry = hook["entry"]
    assert isinstance(entry, str)
    assert hook.get("args", []) == []
    run = subprocess.run(
        [*shlex.split(entry), imported_copy],
        cwd=tmp_path,
        env={**env, "CSPELL_TEST_ISSUE": issue},
        check=False,
        capture_output=True,
        text=True,
    )
    expected = [f"{name}: {imported_copy}"]
    if issue:
        expected.append(f"{imported_copy}:1:1 - {issue}")
        assert "1 unknown word found" in run.stderr
    assert run.stdout.splitlines() == expected, run.stderr
    assert run.returncode == status, run.stderr


def test_rumdl_hook_rejects_untracked_debt_without_files(
    tmp_path: Path, prose_repo: tuple[str, dict[str, str]]
) -> None:
    imported_copy, env = prose_repo
    hook = _prose_hook("rumdl")
    assert hook["always_run"] is True
    entry = hook["entry"]
    assert isinstance(entry, str)
    subprocess.run(
        ["git", "rm", "--cached", "--", imported_copy], cwd=tmp_path, check=True
    )
    run = subprocess.run(
        shlex.split(entry),
        cwd=tmp_path,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert run.returncode != 0
    assert imported_copy in run.stderr
