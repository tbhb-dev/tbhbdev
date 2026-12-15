"""Exercise the live private-issue step of the root CI workflow."""

import re
import shlex
lazy import subprocess
lazy from pathlib import Path

import pytest

from tbhbdev.testing.ci_workflow import (
    WORKSPACE,
    mapping,
    run_shell,
    workflow_jobs,
    workflow_steps,
)


def _live_run_step() -> dict[object, object]:
    steps = workflow_steps(workflow_jobs()["bazel"])
    return next(
        step for step in steps if step.get("name") == "Run the live private-issue tests"
    )


def test_ci_live_issue_read_token_is_a_minted_app_token() -> None:
    live = _live_run_step()
    source = mapping(live["env"]).get("GH_TOKEN")
    assert source == "${{ steps.live-issues.outputs.token }}"
    # No stored personal token: any secret named *_READ_TOKEN is a regression.
    workflow = (WORKSPACE / ".github/workflows/ci.yml").read_text()
    assert not re.search(r"secrets\.\w*_READ_TOKEN\b", workflow)
    assert "TBHBDEV_LIVE_GITHUB_READ_TOKEN" not in workflow


_LIVE_SETTINGS = {
    "GH_TOKEN": "gh-value",
    "TBHBDEV_LIVE_ISSUES_BOT": "issues-bot",
    "TBHBDEV_LIVE_REQUESTS_BOT": "requests-bot",
    "TBHBDEV_LIVE_ISSUES_WRITE_TOKEN": "issues-write-value",
    "TBHBDEV_LIVE_REQUESTS_WRITE_TOKEN": "requests-write-value",
}


def _run_live_step(
    tmp_path: Path, summary: str, **settings: str
) -> subprocess.CompletedProcess[str]:
    # The fake Bazel prints a pytest summary, as `--test_output=all` does.
    fake_bazel = f"bazel() {{ printf '%s\\n' {shlex.quote(summary)}; }}\n"
    return run_shell(
        _live_run_step(),
        fake_bazel,
        check=False,
        cwd=tmp_path,
        HOME=str(tmp_path),
        RUNNER_TEMP=str(tmp_path),
        XDG_DATA_HOME=str(tmp_path / "data"),
        ISSUE_CHECKS_SCAN_CONFIG="",
        **{**_LIVE_SETTINGS, **settings},
    )


def test_ci_live_step_runs_when_every_case_passes(tmp_path: Path) -> None:
    result = _run_live_step(tmp_path, "===== 9 passed in 41.20s =====")
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("name", sorted(_LIVE_SETTINGS))
def test_ci_live_step_fails_by_name_on_a_missing_setting(
    tmp_path: Path, name: str
) -> None:
    result = _run_live_step(tmp_path, "===== 9 passed in 1s =====", **{name: ""})
    assert result.returncode == 1
    assert name in result.stdout
    assert all(value not in result.stdout for value in _LIVE_SETTINGS.values())


@pytest.mark.parametrize(
    "summary",
    ["===== 1 skipped in 2.36s =====", "===== 8 passed, 1 skipped in 3s =====", ""],
)
def test_ci_live_step_fails_when_the_suite_skips_or_runs_nothing(
    tmp_path: Path, summary: str
) -> None:
    result = _run_live_step(tmp_path, summary)
    assert result.returncode == 1
    assert "skipped cases or ran none" in result.stdout
