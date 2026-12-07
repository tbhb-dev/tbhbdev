# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for pull request tools."""

lazy from pathlib import Path

import pytest
from fake_tool import (
    write_fake,
)
from unit.pull_request import pr_test_support
from unit.pull_request.pr_test_support import (
    World,
    pin_vale,
    run_main,
    write_draft,
)

from tbhbdev.pinned_tools import pins as tool_pins
from tbhbdev.pull_request import github as pr_github
from tbhbdev.pull_request import tools as pr_tools

host_names = pr_test_support.host_names
world = pr_test_support.world


def test_gh_dry_run_reports_success_and_no_output(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert pr_github.invoke_gh(["gh", "pr"], "b\n", dry_run=True) == (0, "")
    assert capsys.readouterr().out == "gh pr\n\nb\n"


@pytest.mark.parametrize("pin", [None, '{"vale": ""}', '{"vale": 123}', "{}", "{"])
def test_tool_version_pin_must_be_readable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pin: str | None
) -> None:
    path = tmp_path / "pins.json"
    monkeypatch.setattr(tool_pins, "VERSIONS", path)
    if pin is not None:
        path.write_text(pin)
    with pytest.raises(SystemExit, match=r"vale version pin.*pins.json"):
        tool_pins.pinned_version("vale")


def test_pr_check_runs_the_pinned_vale(
    world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pinned = pin_vale(world, monkeypatch, tmp_path)
    log = tmp_path / "pinned-vale.log"
    record = f"open({str(log)!r}, 'a').write(sys.argv[0] + '\\n')"
    write_fake(pinned, f"import sys\n{record}\nprint('{{}}')")
    write_fake(world.bin / "vale", "raise SystemExit('the older vale on PATH ran')")
    write_draft(world)
    assert run_main("check") == 0
    assert str(pinned) in log.read_text()


@pytest.mark.parametrize("verb", ["check", "create"])
def test_pr_stops_at_the_first_missing_tool_before_reading_the_draft(
    world: World, verb: str
) -> None:
    (world.bin / "cog").unlink()
    (world.bin / "cspell").unlink()
    with pytest.raises(SystemExit) as error:
        run_main(verb)
    assert str(error.value) == "cog not found"


@pytest.mark.parametrize("verb", ["check", "create"])
def test_pr_refuses_to_run_without_scc(world: World, verb: str) -> None:
    (world.bin / "scc").unlink()
    write_draft(world)
    args = ("create", "--dry-run") if verb == "create" else ("check",)
    with pytest.raises(SystemExit, match="scc not found"):
        run_main(*args)


def test_create_reuses_the_tools_resolved_at_startup(world: World) -> None:
    gh = world.bin / "gh"
    installed_gh = gh.with_name("installed-gh")
    gh.rename(installed_gh)
    git = world.root.parent / "git_dir" / "git"
    installed_git = world.root.parent / "installed" / git.name
    installed_git.parent.mkdir()
    git.rename(installed_git)
    world.fake(
        "mise",
        cases={
            "which gh": {"rc": 0, "stdout": f"{installed_gh}\n", "stderr": ""},
            "which git": {"rc": 0, "stdout": f"{installed_git}\n", "stderr": ""},
        },
    )
    write_draft(world)
    assert run_main("create", "--dry-run") == 0
    assert [call["argv"] for call in world.calls("mise")] == [
        ["which", "git"],
        ["which", "gh"],
    ]
    installed_gh.rename(gh)
    assert pr_tools.find_tool("gh") == str(gh)


def test_create_needs_gh(world: World) -> None:
    (world.bin / "gh").unlink()
    write_draft(world)
    with pytest.raises(SystemExit) as error:
        run_main("create")
    assert str(error.value) == (
        "gh not found in .bazel_env, on PATH or through `mise which`; "
        "run `bazelisk run //:bazel_env` or `mise install`"
    )
