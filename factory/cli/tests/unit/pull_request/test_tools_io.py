# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for pull request tools."""

import sys
from pathlib import Path

import pytest
from fake_tool import (
    write_fake,
)
from unit.pull_request import pr_test_support
from unit.pull_request.pr_test_support import (
    TOOL_VERSIONS,
    World,
    run_main,
    write_draft,
)

from tbhbdev.pinned_tools import pins as tool_pins
from tbhbdev.pull_request import github as pr_github
from tbhbdev.pull_request import tools as pr_tools

draft_world = pr_test_support.draft_world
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


def worktree_tool(
    world: World,
    name: str,
    body: str = "raise SystemExit('unexpected shim invocation')",
) -> Path:
    shim = world.root / ".bazel_env" / "bin" / name
    shim.parent.mkdir(parents=True, exist_ok=True)
    write_fake(shim, body)
    return shim


def pin_vale(world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Pin vale in the checkout's mise.toml and point mise at an empty data dir."""
    (world.root / "mise.toml").write_text('[tools]\nvale = "3.28.1"\n')
    monkeypatch.setenv("MISE_DATA_DIR", str(tmp_path / "mise"))
    pinned = tmp_path / "mise" / "installs" / "vale" / "3.28.1" / "vale"
    pinned.parent.mkdir(parents=True)
    return pinned


def test_find_tool_prefers_the_worktree_shim_to_path(draft_world: World) -> None:
    shim = worktree_tool(draft_world, "vale", f"print({TOOL_VERSIONS['vale']!r})")
    write_fake(draft_world.bin / "vale", "print('0.0.0')")
    assert pr_tools.find_tool("vale") == str(shim)


def test_find_tool_prefers_the_raw_gitleaks_shim(draft_world: World) -> None:
    worktree_tool(draft_world, "gitleaks")
    shim = worktree_tool(draft_world, "gitleaks-raw")
    assert pr_tools.find_tool("gitleaks", unwrapped=True) == str(shim)


def test_find_tool_runs_the_pinned_tool_before_an_older_one_on_path(
    draft_world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pinned = pin_vale(draft_world, monkeypatch, tmp_path)
    write_fake(pinned, "print('{}')")
    write_fake(draft_world.bin / "vale", "print('vale version 3.25.1')")
    assert pr_tools.find_tool("vale") == str(pinned)


def test_find_tool_installs_the_missing_pinned_tool(
    draft_world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pin_vale(draft_world, monkeypatch, tmp_path)
    installed = tmp_path / "elsewhere" / "vale"
    installed.parent.mkdir()
    write_fake(installed, "print('{}')")
    draft_world.fake(
        "mise",
        cases={"which vale": {"rc": 0, "stdout": f"{installed}\n", "stderr": ""}},
    )
    assert pr_tools.find_tool("vale") == str(installed)
    assert [call["argv"] for call in draft_world.calls("mise")] == [
        ["install", "vale@3.28.1"],
        ["which", "vale", "--tool=vale@3.28.1"],
    ]


def test_find_tool_stops_with_the_resolver_message_without_mise(
    draft_world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pin_vale(draft_world, monkeypatch, tmp_path)
    draft_world.fake("mise", rc=1, stderr="no network")
    with pytest.raises(SystemExit) as error:
        pr_tools.find_tool("vale")
    assert str(error.value) == (
        f"vale 3.28.1 (pinned in {draft_world.root / 'mise.toml'}) is not installed "
        "and could not be installed: mise install exited 1: no network"
    )


@pytest.mark.parametrize("name", ["gh", "git"])
def test_find_tool_keeps_the_path_lookup_for_gh_and_git(
    draft_world: World, name: str
) -> None:
    (draft_world.root / "mise.toml").write_text(f'[tools]\n{name} = "0.0.1"\n')
    found = pr_tools.find_tool(name)
    assert Path(found).name == name
    assert draft_world.calls("mise") == []


def test_find_tool_falls_back_to_mise_for_gh(
    draft_world: World, tmp_path: Path
) -> None:
    (draft_world.bin / "gh").unlink()
    installed = tmp_path / "installed" / "gh"
    installed.parent.mkdir()
    write_fake(installed, "print('ok')")
    draft_world.fake("mise", stdout=f"{installed}\n")
    assert pr_tools.find_tool("gh") == str(installed)
    assert draft_world.calls("mise")[0]["argv"] == ["which", "gh"]


def test_find_tool_prefers_the_worktree_shim_to_mise_for_gh(
    draft_world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    shim = worktree_tool(draft_world, "gh")
    (draft_world.bin / "gh").unlink()
    draft_world.fake("mise", stdout="/mise/gh\n")
    monkeypatch.chdir(draft_world.root / ".github")
    assert pr_tools.find_tool("gh") == str(shim)
    assert draft_world.calls("mise") == []


def test_find_tool_missing(draft_world: World) -> None:
    (draft_world.bin / "gh").unlink()
    with pytest.raises(SystemExit, match=r"gh not found in \.bazel_env"):
        pr_tools.find_tool("gh")
    draft_world.fake("mise", rc=1, stderr="not installed")
    with pytest.raises(SystemExit, match="gh not found"):
        pr_tools.find_tool("gh")
    draft_world.fake("mise", rc=0, stdout="\n")
    with pytest.raises(SystemExit, match="gh not found"):
        pr_tools.find_tool("gh")


def test_find_tool_names_an_unpinned_missing_tool(draft_world: World) -> None:
    del draft_world
    with pytest.raises(SystemExit, match=r"^absent_tool not found$"):
        pr_tools.find_tool("absent_tool")


def test_find_tools_returns_each_path(world: World) -> None:
    shim = worktree_tool(world, "cog")
    (world.bin / "cog").unlink()
    leak = worktree_tool(world, "gitleaks-raw")
    (world.bin / "gitleaks").unlink()
    assert pr_tools.find_tools(["cog", "vale", "gitleaks"], unwrapped={"gitleaks"}) == {
        "cog": str(shim),
        "vale": str(world.bin / "vale"),
        "gitleaks": str(leak),
    }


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


def test_run_gives_the_child_no_terminal(world: World) -> None:
    del world
    done = pr_tools.run(
        [
            str(Path(sys.executable)),
            "-c",
            "import sys;print(sys.stdin.isatty(), repr(sys.stdin.read()))",
        ]
    )
    assert done.stdout == "False ''\n"
    done = pr_tools.run(
        [sys.executable, "-c", "import sys;print(sys.stdin.read())"], stdin="hi"
    )
    assert done.stdout == "hi\n"


def test_run_uses_the_given_directory(tmp_path: Path) -> None:
    done = pr_tools.run(
        [sys.executable, "-c", "import os;print(os.getcwd())"], cwd=tmp_path
    )
    assert done.stdout.strip() == str(tmp_path.resolve())


@pytest.fixture
def hooked(world: World, monkeypatch: pytest.MonkeyPatch) -> World:
    (world.root / "sub").mkdir()
    monkeypatch.chdir(world.root)
    return world


def test_root_outside_a_repository_is_the_directory_given(
    hooked: World, tmp_path: Path
) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    assert Path.cwd() == hooked.root
    assert pr_tools.root(elsewhere) == elsewhere


def test_run_refreshes_gh_token_before_invoking_gh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gh, rf = tmp_path / "gh", pr_tools.gh_refresh
    events: list[int] = []
    write_fake(gh, "print('ok')")
    refusal = rf.credentials.FRESH_REFUSAL
    monkeypatch.setattr(rf, "refresh_if_served", lambda: events.append(1))
    assert (pr_tools.run([str(gh), "pr", "create"]).stdout, events) == ("ok\n", [1])

    def refuse() -> None:
        raise pr_tools.Invalid(refusal)

    monkeypatch.setattr(rf, "refresh_if_served", refuse)
    with pytest.raises(SystemExit, match=refusal):
        pr_tools.run([str(gh), "pr", "create"])
