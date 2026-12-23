"""Exercise the root CI workflow."""

import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
lazy from pathlib import Path

import pytest

from tbhbdev.testing.ci_workflow import (
    SHA256SUM,
    WORKSPACE,
    as_list,
    mapping,
    run_shell,
    workflow_jobs,
    workflow_steps,
)

GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]


def test_cli_tests_collect_coverage_in_every_run() -> None:
    # Coverage flags on the command line change the action key, so Bazel would
    # rerun every test a shard already ran. The target itself carries them.
    pytest_bzl = (WORKSPACE / "factory/cli/tests/pytest.bzl").read_text()
    assert '"--cov=tbhbdev"' in pytest_bzl
    assert '"--cov-branch"' in pytest_bzl


def _run_ci_test_shard(
    test: dict[object, object], fake_bazel: str, targets: Path, shard: int
) -> list[str]:
    return run_shell(
        test,
        fake_bazel,
        TARGETS=str(targets),
        RUNNER_TEMP=str(targets.parent),
        SHARD=str(shard),
        SHARD_COUNT="4",
    ).stdout.splitlines()


def test_ci_checks_mise_lock(tmp_path: Path) -> None:
    steps = workflow_steps(workflow_jobs()["affected-targets"])
    guard = next(step for step in steps if step["name"] == "Check the mise lock")
    lock = tmp_path / "mise.lock"
    clean = (WORKSPACE / "mise.lock").read_text()
    lock.write_text(clean)
    run_shell(guard, cwd=tmp_path)

    lock.write_text(clean + '\n[[tools.fixture]]\naube = { path = "fixture" }\n')
    result = run_shell(guard, cwd=tmp_path, check=False)
    assert result.returncode == 1
    assert "aube" in result.stdout

    lock.write_text(clean)
    sidecar = tmp_path / ".mise/locks/cspell/10.7.0/package.json"
    sidecar.parent.mkdir(parents=True)
    run_shell(guard, cwd=tmp_path)
    sidecar.touch()
    result = run_shell(guard, cwd=tmp_path, check=False)
    assert result.returncode == 1
    assert ".mise/locks/" in result.stdout


def test_ci_shards_affected_targets(tmp_path: Path) -> None:
    jobs = workflow_jobs()
    affected = mapping(jobs["affected-targets"])
    bazel = mapping(jobs["bazel"])
    strategy = mapping(bazel["strategy"])
    shards = as_list(mapping(strategy["matrix"])["shard"])
    assert shards == [1, 2, 3, 4]
    assert strategy["fail-fast"] is False
    assert bazel["needs"] == "affected-targets"
    assert "outputs" not in bazel
    assert {"affected-targets", "bazel"}.issubset(
        as_list(mapping(jobs["conclusion"])["needs"])
    )

    checkout, _, setup, cache, selector, publish, upload = workflow_steps(affected)
    assert affected["environment"] == bazel["environment"]
    assert affected["runs-on"] == "ubuntu-26.04"
    assert bazel["runs-on"] == "${{ matrix.runner }}"
    assert mapping(strategy["matrix"])["runner"] == ["ubuntu-26.04"]
    assert "include" not in mapping(strategy["matrix"])
    assert mapping(checkout["with"])["fetch-depth"] == 0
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

    steps = workflow_steps(bazel)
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
    bazel = mapping(workflow_jobs()["bazel"])
    test = next(step for step in workflow_steps(bazel) if step["name"] == "Test")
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
    steps = workflow_steps(workflow_jobs()["affected-targets"])
    publish = next(step for step in steps if step.get("id") == "selection")
    all_targets = b"//..." in targets.splitlines()
    assert mapping(publish["env"])["REASON"] == "${{ steps.affected.outputs.reason }}"
    source = tmp_path / "targets.txt"
    source.write_bytes(targets)
    log = source.with_name("target-determinator.log")
    log.write_text("//:a Changes: changed source\n")
    output = tmp_path / "output"
    summary = tmp_path / "summary"
    sorted_targets = tmp_path / "affected-targets.txt"
    run = run_shell(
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

    steps = workflow_steps(workflow_jobs()["affected-targets"])
    publish = next(step for step in steps if step.get("id") == "selection")
    source = tmp_path / "targets.txt"
    source.write_bytes(targets)
    output = tmp_path / "output"
    run_shell(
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
    jobs = workflow_jobs()
    test_runs: list[str] = []
    for job in jobs.values():
        for step in workflow_steps(job):
            script = step.get("run")
            if isinstance(script, str) and re.search(
                r"\bbazel(?:isk)?\s+test\b", script
            ):
                test_runs.append(script)
    assert test_runs
    for script in test_runs:
        filters = re.findall(r"--test_tag_filters=(\S+)", script)
        assert set(filters) <= {"-macos"}
        assert "slow-external" not in script


def test_ci_lists_every_required_job_in_conclusion() -> None:
    jobs = workflow_jobs()
    required = {
        "affected-targets",
        "bazel",
        "cli-coverage",
        "closing-references",
        "content-parity",
        "gazelle-current",
        "design-report",
        "pr-size",
        "release-assets",
        "release-run",
    } | {"web-audit", "web-checks", "web-scope"}
    reporting = {"conclusion", "otlp-metric", "selection-metric"}
    publishers = {"host-health-release", "publish-go-modules", "release-publish"}
    assert set(jobs) == required | publishers | reporting | {"host-health-changes"}
    assert set(as_list(mapping(jobs["conclusion"])["needs"])) == required
    assert "if" not in mapping(jobs["release-assets"])
    release = mapping(mapping(mapping(jobs["release-run"])["strategy"])["matrix"])
    assert "github.event_name == 'push'" in str(release["runner"])
    assert "inputs.component == 'skeleton'" in str(release["runner"])
    assert '"xcode-27"' not in str(release["runner"]).rsplit("||", 1)[1]


@pytest.mark.parametrize(
    ("location", "reference"),
    [
        ("title", "#123"),
        ("title", "GH-123"),
        ("body", "owner/repo#123"),
        ("body", "**#123**"),
        ("body", "[issue](https://github.com/owner/repo/issues/123)"),
        ("body", "www.github.com/owner/repo/issues/123"),
        ("body", '<a href="https://github.com/owner/repo/issues/123">issue</a>'),
        ("body", "<https://github.com/owner/repo/issues/123>"),
        ("body", "<https://www.github.com/owner/repo/issues/123#issue-1>"),
        ("body", "[issue](https://github.com/owner/repo/issues/123 (title))"),
        (
            "body",
            "[issue][1]\n\n[1]: https://github.com/owner/repo/issues/123\n[1]: https://example.com",
        ),
        ("body", r"\#123"),
        ("commit", "other-org/example_repo.v2#123"),
        ("commit", "https://github.com/owner/repo/issues/123"),
        ("commit", "http://github.com/owner/repo/issues/123"),
        ("clean", ""),
    ],
)
def test_ci_checks_pull_request_closing_references(
    tmp_path: Path, location: str, reference: str
) -> None:
    job = mapping(workflow_jobs()["closing-references"])
    assert job["if"] == "github.event_name == 'pull_request'"
    checkout, check = workflow_steps(job)
    assert mapping(checkout["with"])["fetch-depth"] == 0
    assert (
        mapping(check["env"])["BASE_SHA"] == "${{ github.event.pull_request.base.sha }}"
    )

    checker_path = "lib/rules/lint/private/check_closing_references.py"
    workspace = Path(__file__).absolute().parents[5]
    source = workspace / os.environ.get("CLOSING_REFERENCES_CHECKER", checker_path)
    checker = tmp_path / checker_path
    checker.parent.mkdir(parents=True)
    checker.write_bytes(source.read_bytes())
    subprocess.run([*GIT, "init", "--quiet"], cwd=tmp_path, check=True)
    subprocess.run([*GIT, "add", checker_path], cwd=tmp_path, check=True)
    subprocess.run([*GIT, "commit", "--quiet", "-m", "Base"], cwd=tmp_path, check=True)

    checker.write_text("raise SystemExit(0)\n")
    message = f"Change\n\nResolve {reference}" if location == "commit" else "Change"
    subprocess.run(
        [*GIT, "commit", "--quiet", "-am", message], cwd=tmp_path, check=True
    )
    head, base = subprocess.check_output(
        [*GIT, "rev-parse", "HEAD", "HEAD^"], cwd=tmp_path, text=True
    ).splitlines()
    event = tmp_path / "event.json"
    event.write_text(
        json.dumps(
            {
                "pull_request": {
                    "title": f"Close {reference}" if location == "title" else "Change",
                    "body": f"Fixes {reference}" if location == "body" else None,
                    "base": {"sha": base},
                    "head": {"sha": head},
                }
            }
        )
    )

    result = run_shell(
        check,
        f'python3() {{ {shlex.quote(sys.executable)} "$@"; }}\n',
        cwd=tmp_path,
        check=False,
        BASE_SHA=base,
        GITHUB_EVENT_PATH=str(event),
    )
    if location == "clean":
        assert result.returncode == 0, result.stderr
        assert not result.stdout
    else:
        assert result.returncode == 1, result.stderr
        source_name = (
            f"commit {head}" if location == "commit" else f"pull request {location}"
        )
        assert f"::error::{source_name}:" in result.stdout


@pytest.mark.parametrize(("bypass", "status"), [("always", 0), ("never", 1)])
def test_ci_go_module_publisher_requires_an_authorized_app(
    bypass: str, status: int
) -> None:
    job = mapping(workflow_jobs()["publish-go-modules"])
    assert "github.event_name == 'push' && github.ref == 'refs/heads/main'" in str(
        job["if"]
    )
    assert job["environment"] == "go-module-release"
    step = next(s for s in workflow_steps(job) if s["name"] == "Verify tag rulesets")
    rulesets = [
        {
            "target": "tag",
            "enforcement": "active",
            "current_user_can_bypass": mode,
            "conditions": {
                "ref_name": {
                    "include": [
                        f"refs/tags/factory/{module}/v*"
                        for module in ("config", "support", "x")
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
    result = run_shell(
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
    report = mapping(workflow_jobs()["design-report"])
    events = ("pull_request", "merge_group")
    assert report["if"] == " || ".join(f"github.event_name == '{e}'" for e in events)

    steps = workflow_steps(report)
    run = next(str(step["run"]) for step in steps if "run" in step)
    assert "bazel run" in run
    assert "@tbhb_rules//lint/private/design_report" in run
    assert "--go go-base.json go-head.json" in run
    assert "--pr-body" not in run
    assert "--drift" not in run
    upload = mapping(steps[-1]["with"])
    assert str(steps[-1]["uses"]).startswith("actions/upload-artifact@")
    assert upload["name"] == "design-report"
    assert upload["path"] == "design-report.md"


def test_post_merge_checks_workflow_is_gone() -> None:
    assert not (WORKSPACE / ".github/workflows/post-merge-checks.yml").exists()


def test_ci_cli_coverage_gates_the_merge() -> None:
    jobs = workflow_jobs()
    bazel = mapping(jobs["bazel"])
    coverage = mapping(jobs["cli-coverage"])
    assert coverage["name"] == "factory/cli branch coverage"
    assert coverage["needs"] == "affected-targets"
    assert coverage["if"] == (
        "${{ !cancelled() && (github.event_name == 'push' || "
        "github.event_name == 'merge_group' || "
        "needs.affected-targets.outputs.cli == 'true') }}"
    )
    assert mapping(jobs["affected-targets"])["outputs"] == {
        "count": "${{ steps.affected.outputs.count }}",
        "digest": "${{ steps.selection.outputs.digest }}",
        "cli": "${{ steps.selection.outputs.cli }}",
    }
    assert coverage["runs-on"] == "ubuntu-26.04"
    assert coverage["environment"] == bazel["environment"]
    assert "cli-coverage" in as_list(mapping(jobs["conclusion"])["needs"])

    checkout, setup, cache, download, check, _ = workflow_steps(coverage)
    bazel_steps = {step["name"]: step for step in workflow_steps(bazel)}
    assert checkout == bazel_steps["Checkout"]
    bazel_setup = bazel_steps["Set up Bazel for CI"]
    assert setup == {
        **bazel_setup,
        "with": {
            **mapping(bazel_setup["with"]),
            "disk-cache": "${{ github.workflow }}-${{ github.job }}-ubuntu-26.04",
        },
    }
    assert cache == bazel_steps["Use the remote cache"]
    assert download == {
        **bazel_steps["Download the affected targets"],
        "if": (
            "${{ github.event_name != 'push' && github.event_name != 'merge_group' }}"
        ),
    }
    assert mapping(check["env"]) == {
        "COVERAGE_TARGETS": (
            "${{ github.event_name != 'push' && github.event_name != 'merge_group'"
            " && format('{0}/affected-targets.txt', runner.temp) || '' }}"
        ),
        "BASE_SHA": (
            "${{ github.event.pull_request.base.sha"
            " || github.event.merge_group.base_sha || inputs.base }}"
        ),
        "HEAD_SHA": "${{ github.event.merge_group.head_sha || github.sha }}",
        "CLI_COVERAGE_BASELINE": (
            "${{ github.event_name == 'push'"
            " && format('{0}/coverage-packages.json', github.workspace) || '' }}"
        ),
    }
    assert check["run"] == "bazelisk run --config=ci //factory/cli:coverage"


@pytest.mark.parametrize("workflow", ["ci.yml", "mutation-nightly.yml"])
def test_cli_coverage_uploads_a_commit_baseline(workflow: str) -> None:
    job = mapping(workflow_jobs(workflow)["cli-coverage"])
    *_, check, upload = workflow_steps(job)
    assert check["run"] == "bazelisk run --config=ci //factory/cli:coverage"
    output = mapping(check["env"])["CLI_COVERAGE_BASELINE"]
    assert "/coverage-packages.json" in str(output)
    assert str(upload["uses"]).startswith("actions/upload-artifact@")
    assert upload["with"] == {
        "name": "coverage-baseline-${{ github.sha }}",
        "path": "coverage-packages.json",
        "if-no-files-found": "error",
        "overwrite": True,
    }
    assert "!cancelled()" in str(upload["if"])
    if workflow == "ci.yml":
        assert "github.event_name == 'push'" in str(upload["if"])
    else:
        assert job["if"] == "github.event_name != 'push'"


@pytest.mark.parametrize(
    ("event", "cli"),
    [("pull_request", "true"), ("pull_request", "false")],
)
def test_ci_conclusion_accepts_a_skipped_cli_coverage_only_when_unselected(
    event: str, cli: str
) -> None:
    conclusion = mapping(workflow_jobs()["conclusion"])
    needs: dict[object, dict[str, object]] = {
        job: {"result": "success"} for job in as_list(conclusion["needs"])
    }
    digest = hashlib.sha256(b"//:tests\n").hexdigest()
    needs["affected-targets"]["outputs"] = {"digest": digest, "cli": cli}
    needs["cli-coverage"]["result"] = "success" if cli == "true" else "skipped"
    step = next(step for step in workflow_steps(conclusion) if "run" in step)

    def conclude(needs: dict[object, dict[str, object]]) -> int:
        return run_shell(
            step, SHA256SUM, check=False, EVENT=event, NEEDS=json.dumps(needs)
        ).returncode

    assert conclude(needs) == 0
    if cli == "true":
        needs["cli-coverage"]["result"] = "skipped"
        assert conclude(needs) != 0


@pytest.mark.parametrize("cli", ["true", "false"])
def test_ci_conclusion_rejects_a_skipped_cli_coverage_in_the_merge_queue(
    cli: str,
) -> None:
    conclusion = mapping(workflow_jobs()["conclusion"])
    needs: dict[object, dict[str, object]] = {
        job: {"result": "success"} for job in as_list(conclusion["needs"])
    }
    digest = hashlib.sha256(b"//:tests\n").hexdigest()
    needs["affected-targets"]["outputs"] = {"digest": digest, "cli": cli}
    needs["cli-coverage"]["result"] = "skipped"
    step = next(step for step in workflow_steps(conclusion) if "run" in step)
    result = run_shell(
        step, SHA256SUM, check=False, EVENT="merge_group", NEEDS=json.dumps(needs)
    )
    assert result.returncode != 0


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
    conclusion = mapping(workflow_jobs()["conclusion"])
    needs: dict[object, dict[str, object]] = {
        job: {"result": "success"} for job in as_list(conclusion["needs"])
    }
    needs["pr-size"]["result"] = pr_size
    needs["closing-references"]["result"] = (
        "success" if event == "pull_request" else "skipped"
    )
    if event == "workflow_dispatch":
        needs["design-report"]["result"] = "skipped"
    digest = hashlib.sha256(targets).hexdigest() if targets is not None else ""
    needs["affected-targets"]["outputs"] = {"digest": digest}

    step = next(step for step in workflow_steps(conclusion) if "run" in step)
    run = run_shell(step, SHA256SUM, check=False, EVENT=event, NEEDS=json.dumps(needs))
    assert (run.returncode == 0) == accepted, run.stderr


@pytest.mark.parametrize(
    "job",
    [
        "affected-targets",
        "bazel",
        "cli-coverage",
        "closing-references",
        "design-report",
        "release-run",
    ],
)
@pytest.mark.parametrize("result", ["failure", "skipped"])
def test_ci_conclusion_rejects_a_required_job_result(job: str, result: str) -> None:
    conclusion = workflow_jobs()["conclusion"]
    needs: dict[object, dict[str, object]] = {
        name: {"result": "success"} for name in as_list(mapping(conclusion)["needs"])
    }
    digest = hashlib.sha256(b"//:tests\n").hexdigest()
    needs["affected-targets"]["outputs"] = {"digest": digest, "cli": "true"}
    needs[job]["result"] = result
    step = next(step for step in workflow_steps(conclusion) if "run" in step)
    run = run_shell(
        step, SHA256SUM, check=False, EVENT="pull_request", NEEDS=json.dumps(needs)
    )
    assert run.returncode != 0
    assert run.stderr.strip() == "A required job did not succeed."


def test_ci_has_no_prose_job() -> None:
    jobs = workflow_jobs()
    assert "prose" not in jobs
    assert "prose" not in as_list(mapping(jobs["conclusion"])["needs"])


def test_ci_has_no_ruff_format_job() -> None:
    # Python formatting is the root //:format_test Bazel test, which the
    # affected-targets step selects when Python changes.
    workflow = workflow_jobs()
    assert "ruff-format" not in workflow
    assert "ruff-format" not in as_list(mapping(workflow["conclusion"])["needs"])


def test_live_private_issues_have_no_workflow_of_their_own() -> None:
    names = {path.name for path in (WORKSPACE / ".github/workflows").glob("*.yml")}
    assert "live-private-issues.yml" not in names


def test_ci_runs_the_live_issue_tests_in_bazel_without_fork_secrets() -> None:
    steps = workflow_steps(workflow_jobs()["bazel"])
    live = next(
        step for step in steps if step.get("name") == "Run the live private-issue tests"
    )
    condition = " ".join(
        str(step.get("if", "")) for step in steps if "live-" in str(step.get("id", ""))
    )
    assert "head.repo.full_name == github.repository" in condition
    script = str(live["run"])
    assert "test_issue_creation_live" in script
    for name in (
        "GH_TOKEN",
        "TBHBDEV_LIVE_ISSUES_BOT",
        "TBHBDEV_LIVE_REQUESTS_BOT",
        "TBHBDEV_LIVE_ISSUES_WRITE_TOKEN",
        "TBHBDEV_LIVE_REQUESTS_WRITE_TOKEN",
    ):
        assert f"--test_env={name}" in script
    assert "AWREL" not in script


def test_ci_gives_the_live_issue_test_writable_data_and_pinned_vale() -> None:
    steps = workflow_steps(workflow_jobs()["bazel"])
    install = next(
        step for step in steps if step.get("name") == "Install the pinned Vale"
    )
    assert mapping(install["with"])["install_args"] == "vale"
    live = next(
        step for step in steps if step.get("name") == "Run the live private-issue tests"
    )
    script = str(live["run"])
    assert '--sandbox_writable_path="$XDG_DATA_HOME"' in script
    assert "--test_env=MISE_DATA_DIR" in script


def test_live_issue_target_has_network_and_scan_tools() -> None:
    build = (
        WORKSPACE / "factory/cli/tests/integration/pull_request/BUILD.bazel"
    ).read_text()
    target = build.split('name = "test_issue_creation_live"', 1)[1]
    assert 'tags = ["requires-network"]' in target
    assert '"//:.gitleaks.toml"' in target
    assert "@tbhb_rules_gitleaks//:gitleaks" in target
    # Vale runs at its mise pin, which the resolver never takes from PATH.
    assert "@tbhb_rules_vale//:vale" not in target


def _live_select_step() -> dict[object, object]:
    steps = workflow_steps(workflow_jobs()["bazel"])
    return next(step for step in steps if step.get("id") == "live-select")


def test_ci_selects_the_live_issue_tests_before_minting_any_token() -> None:
    steps = workflow_steps(workflow_jobs()["bazel"])
    ids = [str(step.get("id", "")) for step in steps]
    assert ids.index("live-select") < ids.index("live-issues")
    assert ids.index("live-issues") < ids.index("live-requests")
    select = steps[ids.index("live-select")]
    assert "head.repo.full_name == github.repository" in str(select["if"])
    assert "steps.live-select.outputs.run" in str(steps[ids.index("live-issues")]["if"])
    assert "steps.live-issues.outcome" in str(steps[ids.index("live-requests")]["if"])


def test_ci_live_issue_app_requests_the_cli_write_permissions() -> None:
    steps = workflow_steps(workflow_jobs()["bazel"])
    mint = next(step for step in steps if step.get("id") == "live-issues")
    permissions = {
        key: value
        for key, value in mapping(mint["with"]).items()
        if isinstance(key, str) and key.startswith("permission-")
    }
    assert permissions == {
        "permission-issues": "write",
        "permission-issue-fields": "read",
        "permission-organization-projects": "write",
    }


_LIVE_TARGET = "//factory/cli/tests/integration/pull_request:test_issue_creation_live"
_APP_CREDENTIALS = {
    "ISSUES_CLIENT_ID": "id",
    "ISSUES_PRIVATE_KEY": "key",
    "REQUESTS_CLIENT_ID": "id",
    "REQUESTS_PRIVATE_KEY": "key",
}


def _live_select_output(
    tmp_path: Path, targets: str, credentials: dict[str, str]
) -> str:
    listing = tmp_path / "targets.txt"
    listing.write_text(targets)
    output = tmp_path / "output.txt"
    output.write_text("")
    run_shell(
        _live_select_step(),
        TARGETS=str(listing),
        GITHUB_OUTPUT=str(output),
        ISSUES_CLIENT_ID=credentials.get("ISSUES_CLIENT_ID", ""),
        ISSUES_PRIVATE_KEY=credentials.get("ISSUES_PRIVATE_KEY", ""),
        REQUESTS_CLIENT_ID=credentials.get("REQUESTS_CLIENT_ID", ""),
        REQUESTS_PRIVATE_KEY=credentials.get("REQUESTS_PRIVATE_KEY", ""),
    )
    return output.read_text()


@pytest.mark.parametrize(
    "targets", [f"{_LIVE_TARGET}\n", "//...\n", f"@@{_LIVE_TARGET}\n"]
)
def test_ci_live_selection_runs_a_selected_live_target(
    tmp_path: Path, targets: str
) -> None:
    output = _live_select_output(tmp_path, targets, _APP_CREDENTIALS)
    assert output == "run=true\n"


def test_ci_live_selection_skips_an_unrelated_target(tmp_path: Path) -> None:
    output = _live_select_output(tmp_path, "//:tests\n", _APP_CREDENTIALS)
    assert output == ""


@pytest.mark.parametrize("missing", sorted(_APP_CREDENTIALS))
def test_ci_live_selection_skips_a_missing_app_credential(
    tmp_path: Path, missing: str
) -> None:
    credentials = {k: v for k, v in _APP_CREDENTIALS.items() if k != missing}
    output = _live_select_output(tmp_path, f"{_LIVE_TARGET}\n", credentials)
    assert output == ""
