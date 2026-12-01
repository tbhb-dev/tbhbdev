# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import re
from pathlib import Path
from typing import cast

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
# `bazel run` starts a tool in its runfiles, so run_under returns it to the
# checkout, where AGENTS.md is and the decision file is written.
RUN = 'bazel run --config=ci --run_under="cd $PWD &&" @tbhb_rules//repo/private'
MAP_COMMAND = f"{RUN}:tier2_map -- AGENTS.md"
APPROVAL_COMMAND = f"{RUN}:tier0_approval_run"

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


def test_python_tool_launchers_do_not_shadow_package_entries() -> None:
    package = Path(__file__).parents[1]
    build = (package / "BUILD.bazel").read_text(encoding="utf-8")
    names = re.findall(r'(?m)^python_tool\([^)]*?\bname\s*=\s*"([^"]+)"', build)
    collisions = set(names).intersection(entry.name for entry in package.iterdir())
    assert not collisions


def test_tier2_paths_come_from_the_map_only() -> None:
    run = str(step_named(":tier2_map")["run"])
    assert MAP_COMMAND in run
    assert re.search(r'\[\[ -n "?\$\{?paths\}?"? \]\]', run)
    # The one place a glob is typed is the argument naming the source file.
    assert not [glob for glob in GLOBS if glob in TEXT.replace(MAP_COMMAND, "")]
    deny = str(step_named("DENY_PATHS=")["run"])
    assert '"$TIER2_PATHS"' in deny
    env = cast("dict[str, str]", step_named("DENY_PATHS=")["env"])
    assert env["TIER2_PATHS"].startswith("${{ steps.")


def test_the_tools_run_through_bazel_not_python() -> None:
    assert "python3" not in TEXT
    assert APPROVAL_COMMAND in str(step_named("DENY_PATHS=")["run"])
    (setup,) = (s for s in steps() if "setup-bazel-ci" in str(s.get("uses")))
    assert steps().index(setup) < steps().index(step_named(":tier2_map"))


def test_mode_is_the_enforce_literal() -> None:
    step = step_named("DENY_PATHS=")
    assert cast("dict[str, str]", step["env"])["MODE"] == "enforce"
    assert "inputs." not in TEXT
    assert "vars." not in TEXT


def test_the_app_token_comes_from_the_approver_secrets() -> None:
    (mint,) = (s for s in steps() if "create-github-app-token" in str(s.get("uses")))
    options = cast("dict[str, str]", mint["with"])
    assert options["client-id"] == "${{ secrets.PIN_APPROVER_CLIENT_ID }}"
    assert options["private-key"] == "${{ secrets.PIN_APPROVER_PRIVATE_KEY }}"
    permissions = {k: v for k, v in options.items() if k.startswith("permission-")}
    assert permissions == {"permission-pull-requests": "write"}
    assert sorted(set(re.findall(r"secrets\.(\w+)", TEXT))) == [
        "PIN_APPROVER_CLIENT_ID",
        "PIN_APPROVER_PRIVATE_KEY",
    ]


def credentials(step: Step) -> dict[str, str]:
    env = cast("dict[str, str]", step["env"])
    return {k: v for k, v in env.items() if k.endswith("TOKEN")}


def test_only_the_approval_step_gets_the_app_token() -> None:
    output = "steps.app.outputs.token"
    holders = [s for s in steps() if output in str(s)]
    assert holders == [step_named("DENY_PATHS=")]
    assert credentials(holders[0]) == {
        "GH_TOKEN": "${{ " + output + " }}",
        "ACTIONS_TOKEN": "${{ github.token }}",
    }
    assert TEXT.count(output) == 1


def test_the_queue_step_follows_an_approve_decision_with_the_job_token() -> None:
    step = step_named("gh pr merge")
    assert step["if"] == "steps.decision.outputs.decision == 'approve'"
    assert credentials(step) == {"GH_TOKEN": "${{ github.token }}"}
    run = str(step["run"])
    assert '--match-head-commit "$HEAD_SHA"' in run
    # main allows only the merge method, so the queue never squashes or defers.
    assert "--merge" in run
    assert "--squash" not in run
    assert "--auto" not in run
    assert steps().index(step) == steps().index(step_named("DENY_PATHS=")) + 1
    # Neither the module nor any other step merges or reviews through the CLI.
    assert [s for s in steps() if "gh pr merge" in str(s.get("run", ""))] == [step]
    assert "gh pr review" not in TEXT
    assert "--approve" not in TEXT


def test_the_jobs_run_only_for_the_default_branch_workflow_run() -> None:
    for job in jobs().values():
        condition = str(job["if"])
        assert "github.event.workflow_run.event == 'pull_request'" in condition
        assert "github.event.repository.default_branch" in condition
        assert "github.ref" in condition


def test_the_trigger_is_workflow_run_alone() -> None:
    # YAML reads the bare key `on` as true.
    triggers = cast("dict[str, object]", WORKFLOW[True])
    assert list(triggers) == ["workflow_run"]
    assert "pull_request" not in TEXT.replace("'pull_request'", "")


def test_job_permissions_are_the_least_that_queue_needs() -> None:
    assert WORKFLOW["permissions"] == {}
    for job in jobs().values():
        assert job["permissions"] == {
            "actions": "read",
            "checks": "read",
            "contents": "write",
            "pull-requests": "write",
        }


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
    assert "workflow_run.head_sha" not in TEXT
    assert "workflow_run.head_branch" not in TEXT
