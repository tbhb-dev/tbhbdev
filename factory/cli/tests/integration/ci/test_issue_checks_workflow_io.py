"""Exercise how the issue-checks workflow stages the private scan config."""

import os
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

WORKSPACE = next(
    parent.parent
    for parent in Path(__file__).resolve().parents
    if parent.name == "factory"
)
CANARY = "[[rules]]\nid = \"tbhb-private-canary\"\nregex = 'canary'\n"


def _steps() -> dict[str, dict[str, object]]:
    path = WORKSPACE / ".github/workflows/issue-checks.yml"
    jobs = yaml.safe_load(path.read_text())["jobs"]
    return {step["name"]: step for step in jobs["check"]["steps"]}


def _run(name: str, home: Path, config: str | None) -> subprocess.CompletedProcess[str]:
    env = {"PATH": os.environ["PATH"], "HOME": str(home)}
    if config is not None:
        env["SCAN_CONFIG"] = config
    return subprocess.run(
        ["bash", "-e", "-c", str(_steps()[name]["run"])],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_staging_writes_the_config_in_the_home_directory(tmp_path: Path) -> None:
    done = _run("Stage the scan config", tmp_path, CANARY)
    assert done.returncode == 0, done.stderr
    # test_issue_check pins this same path to the one the scan reads.
    staged = tmp_path / ".config/gitleaks/private.toml"
    assert staged.read_text() == CANARY + "\n"
    assert stat.S_IMODE(staged.stat().st_mode) == 0o600
    assert stat.S_IMODE(staged.parent.stat().st_mode) == 0o700

    done = _run("Remove the scan config", tmp_path, None)
    assert done.returncode == 0
    assert not staged.exists()


@pytest.mark.parametrize("config", [None, "", "[[rules]]\nid = 'other'\n"])
def test_staging_stops_without_a_usable_config(
    config: str | None, tmp_path: Path
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    done = _run("Stage the scan config", home, config)
    assert done.returncode == 1
    assert "::error::" in done.stdout
    assert list(home.iterdir()) == []


def test_the_secret_stays_in_the_staging_step_and_comes_first() -> None:
    steps = _steps()
    names = list(steps)
    stage = names.index("Stage the scan config")
    assert stage < names.index("Mint the issues app token")
    assert stage < names.index("Check the issue")
    assert names.index("Remove the scan config") > names.index("Check the issue")
    assert steps["Remove the scan config"]["if"] == "always()"
    for name, step in steps.items():
        assert ("ISSUE_CHECKS_SCAN_CONFIG" in str(step)) == (
            name == "Stage the scan config"
        )


def test_the_workflow_does_not_run_on_closed_issues() -> None:
    path = WORKSPACE / ".github/workflows/issue-checks.yml"
    # PyYAML reads the bare `on` key as the boolean True.
    types = yaml.safe_load(path.read_text())[True]["issues"]["types"]
    assert "closed" not in types


def test_the_check_can_read_field_definitions_and_write_issue_values() -> None:
    steps = _steps()
    token = steps["Mint the issues app token"]["with"]
    assert isinstance(token, dict)
    assert token["permission-issue-fields"] == "read"
    assert token["permission-issues"] == "write"
    check = steps["Check the issue"]
    assert "--set-readiness" in str(check["run"])
    env = check["env"]
    assert isinstance(env, dict)
    app_output = "${{ steps.app.outputs.token }}"
    assert env["GH_TOKEN"] == app_output


def _check_step_status(
    tmp_path: Path, exit_code: int, output: str = ""
) -> subprocess.CompletedProcess[str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True)
    fake = bin_dir / "bazelisk"
    fake.write_text(f"#!/bin/sh\necho '{output}'\nexit {exit_code}\n")
    fake.chmod(0o755)
    env = {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "GITHUB_WORKSPACE": str(tmp_path),
        "REPOSITORY": "o/r",
        "ISSUE_NUMBER": "1",
    }
    return subprocess.run(
        [
            "bash",
            "--noprofile",
            "--norc",
            "-e",
            "-o",
            "pipefail",
            "-c",
            str(_steps()["Check the issue"]["run"]),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_a_failed_check_on_an_open_issue_leaves_main_green(
    tmp_path: Path,
) -> None:
    path = WORKSPACE / ".github/workflows/issue-checks.yml"
    workflow = yaml.safe_load(path.read_text())
    # `issues` events run on the default branch, so the job's check run lands
    # on the head of `main`: closed issues are skipped, and a validation
    # failure of an open one is handled in the step. Job-level
    # `continue-on-error` would still leave the check run red.
    assert set(workflow[True]) == {"issues"}
    job = workflow["jobs"]["check"]
    assert job["if"] == "github.event.issue.state == 'open'"
    assert "continue-on-error" not in job
    assert "continue-on-error" not in _steps()["Check the issue"]
    env = _steps()["Check the issue"]["env"]
    assert isinstance(env, dict)
    assert env["TBHBDEV_PLAN_ISSUE_CHECK_EVENTS"] == (
        "${{ vars.TBHBDEV_PLAN_ISSUE_CHECK_EVENTS }}"
    )

    failed = _check_step_status(tmp_path / "fail", 1, "outcome: fail")
    assert failed.returncode == 0, failed.stderr
    assert "::notice::" in failed.stdout


def test_a_check_error_still_fails_the_job(tmp_path: Path) -> None:
    assert _check_step_status(tmp_path / "error", 2).returncode == 2
    # Bazel exits 1 on a build failure, with no outcome line from the command.
    build = _check_step_status(tmp_path / "build", 1, "ERROR: build failed")
    assert build.returncode == 1
    assert "::notice::" not in build.stdout
    # An exit 2 is an error even when the output mentions a failed outcome.
    assert _check_step_status(tmp_path / "api", 2, "outcome: fail").returncode == 2
    assert _check_step_status(tmp_path / "pass", 0).returncode == 0
