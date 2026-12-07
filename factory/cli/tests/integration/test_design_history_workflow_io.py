"""Verify that the design history workflow publishes a nightly report."""

from pathlib import Path

import yaml


def test_design_history_runs_nightly_outside_required_ci() -> None:
    workflows = Path(__file__).resolve().parents[4] / ".github/workflows"
    workflow = yaml.safe_load((workflows / "design-history.yml").read_text())
    assert set(workflow[True]) == {"schedule"}  # YAML 1.1 reads `on` as true.
    checkout, _, generate, upload = workflow["jobs"]["design-history"]["steps"]
    assert checkout["with"]["fetch-depth"] == 0
    assert "//factory/cli/cmd/gometrics:report" in generate["run"]
    assert "--since=90.days --no-merges" in generate["run"]
    assert ":history_report -- factory/cli go-head.json history.z" in generate["run"]
    assert upload["with"]["path"] == "design-history.md"
    ci = yaml.safe_load((workflows / "ci.yml").read_text())
    assert "design-history" not in ci["jobs"]["conclusion"]["needs"]
