# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for pull request retitle."""

from typing import TYPE_CHECKING

from tbhbdev.testing.fixtures import pr_test_support
from tbhbdev.testing.fixtures.fake_tool import PR_ORIGIN as ORIGIN
from tbhbdev.testing.fixtures.pr_test_support import (
    World,
    branch_cases,
    gh_argvs,
    run_main,
)

if TYPE_CHECKING:
    import pytest

host_names = pr_test_support.host_names
world = pr_test_support.world

REPO = "github.com/tbhb-dev/example"


def retitle_cases() -> dict[str, dict[str, object]]:
    return {
        f"repo view {ORIGIN}": branch_cases()["repo view"],
        "repo view tbhb-dev/example": {"rc": 0, "stdout": "PUBLIC\n", "stderr": ""},
    }


def test_retitle_changes_only_the_title(world: World) -> None:
    world.fake("gh", cases=retitle_cases())
    assert run_main("retitle", "45", "refactor: move the helper") == 0
    assert gh_argvs(world)[-1] == [
        *["pr", "edit", "45", "--repo", REPO],
        *["--title", "refactor: move the helper"],
    ]
    assert world.calls("gh")[-1]["stdin"] == ""


def test_retitle_leaves_the_body_and_labels_alone(world: World) -> None:
    world.fake("gh", cases=retitle_cases())
    assert run_main("retitle", "45", "refactor: move the helper") == 0
    edits = [argv for argv in gh_argvs(world) if argv[:2] == ["pr", "edit"]]
    assert len(edits) == 1
    flags = {word for word in edits[0] if word.startswith("--")}
    assert flags == {"--repo", "--title"}
    assert all(argv[:2] != ["pr", "view"] for argv in gh_argvs(world))


def test_retitle_scans_the_title_for_secrets(world: World) -> None:
    world.fake("gh", cases=retitle_cases())
    assert run_main("retitle", "45", "refactor: move the helper") == 0
    scan = world.calls("gitleaks")
    assert [call["stdin"] for call in scan] == ["refactor: move the helper\n\n"]


def test_retitle_refuses_a_title_that_is_not_conventional(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.fake("cog", rc=1, stderr="Error: Missing commit type\n")
    assert run_main("retitle", "45", "Add thing") == 1
    assert "Missing commit type" in capsys.readouterr().err
    assert world.calls("gh") == []


def test_retitle_refuses_a_title_over_the_limit(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_main("retitle", "45", "feat: " + "x" * 59) == 1
    assert "title is 65 characters; the limit is 64" in capsys.readouterr().err
    assert world.calls("gh") == []
