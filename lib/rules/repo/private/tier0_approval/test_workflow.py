# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import re
from pathlib import Path
from typing import cast

import pytest
import yaml

from repo.private.tier0_approval import tier2_map

# The root AGENTS.md sits above the lib/rules module, and the workflow beside it
# under .github. A Bazel run stages both at the root of the copied tree, so this
# finds them there and in a full checkout alike.
ROOT = next(
    parent
    for parent in Path(tier2_map.__file__).parents
    if (parent / "AGENTS.md").is_file() and (parent / "MODULE.bazel").is_file()
)
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "tier0-approval.yml"
TEXT = WORKFLOW_PATH.read_text(encoding="utf-8")
WORKFLOW = cast("dict[str | bool, object]", yaml.safe_load(TEXT))
GLOBS = tier2_map.tier2_paths((ROOT / "AGENTS.md").read_text("utf-8")).splitlines()
MAP_COMMAND = "python3 lib/rules/repo/private/tier0_approval/tier2_map.py AGENTS.md"

type Step = dict[str, object]


def jobs() -> dict[str, dict[str, object]]:
    return cast("dict[str, dict[str, object]]", WORKFLOW["jobs"])


def steps() -> list[Step]:
    return [
        step for job in jobs().values() for step in cast("list[Step]", job["steps"])
    ]


def step_named(fragment: str) -> Step:
    (step,) = (s for s in steps() if fragment in str(s.get("run", "")))
    return step


def test_tier2_paths_come_from_the_map_only() -> None:
    run = str(step_named("tier2_map.py")["run"])
    assert MAP_COMMAND in run
    assert re.search(r'\[\[ -n "?\$\{?paths\}?"? \]\]', run)
    # The one place a glob is typed is the argument naming the source file.
    assert not [glob for glob in GLOBS if glob in TEXT.replace(MAP_COMMAND, "")]
    deny = str(step_named("DENY_PATHS=")["run"])
    assert '"$TIER2_PATHS"' in deny
    env = cast("dict[str, str]", step_named("DENY_PATHS=")["env"])
    assert env["TIER2_PATHS"].startswith("${{ steps.")


def test_mode_is_the_evaluate_literal() -> None:
    step = step_named("DENY_PATHS=")
    assert cast("dict[str, str]", step["env"])["MODE"] == "evaluate"
    assert "inputs." not in TEXT
    assert "vars." not in TEXT


@pytest.mark.parametrize(
    "forbidden",
    [
        "gh pr review",
        "--approve",
        "enqueue",
        "merge",
        "secrets.",
        "environment:",
    ],
)
def test_the_workflow_only_reports(forbidden: str) -> None:
    assert forbidden not in TEXT.lower()


def test_the_trigger_is_workflow_run_alone() -> None:
    # YAML reads the bare key `on` as true.
    triggers = cast("dict[str, object]", WORKFLOW[True])
    assert list(triggers) == ["workflow_run"]
    assert "pull_request" not in TEXT.replace("'pull_request'", "")


def test_job_permissions_are_read_only() -> None:
    assert WORKFLOW["permissions"] == {}
    for job in jobs().values():
        permissions = cast("dict[str, str]", job["permissions"])
        assert permissions
        assert set(permissions.values()) == {"read"}
    assert "write" not in TEXT


def test_no_step_checks_out_the_pull_request() -> None:
    checkouts = [
        s for s in steps() if str(s.get("uses", "")).startswith("actions/checkout")
    ]
    assert checkouts
    for step in checkouts:
        options = cast("dict[str, object]", step["with"])
        assert options["persist-credentials"] is False
        assert "ref" not in options
        assert "repository" not in options
    assert "head_sha" not in TEXT
    assert "head_branch" not in TEXT
