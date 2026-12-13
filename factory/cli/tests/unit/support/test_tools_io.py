# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for shared CLI tools."""

import re
import subprocess
import sys
from pathlib import Path
lazy from collections.abc import Callable

import pytest
from fake_tool import write_fake
from unit.pull_request import pr_test_support
from unit.pull_request.pr_test_support import TOOL_VERSIONS, World, pin_vale

from tbhbdev.support import gh_command, tools, vale

draft_world = pr_test_support.draft_world
host_names = pr_test_support.host_names
world = pr_test_support.world


def worktree_tool(
    world: World,
    name: str,
    body: str = "raise SystemExit('unexpected shim invocation')",
) -> Path:
    shim = world.root / ".bazel_env" / "bin" / name
    shim.parent.mkdir(parents=True, exist_ok=True)
    write_fake(shim, body)
    return shim


def test_find_tool_prefers_the_worktree_shim_to_path(draft_world: World) -> None:
    shim = worktree_tool(draft_world, "vale", f"print({TOOL_VERSIONS['vale']!r})")
    write_fake(draft_world.bin / "vale", "print('0.0.0')")
    assert tools.find_tool("vale") == str(shim)


def test_find_tool_prefers_the_raw_gitleaks_shim(draft_world: World) -> None:
    worktree_tool(draft_world, "gitleaks")
    shim = worktree_tool(draft_world, "gitleaks-raw")
    assert tools.find_tool("gitleaks", unwrapped=True) == str(shim)


def test_find_tool_runs_the_pinned_tool_before_an_older_one_on_path(
    draft_world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pinned = pin_vale(draft_world, monkeypatch, tmp_path)
    write_fake(pinned, "print('{}')")
    write_fake(draft_world.bin / "vale", "print('vale version 3.25.1')")
    assert tools.find_tool("vale") == str(pinned)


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
    assert tools.find_tool("vale") == str(installed)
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
        tools.find_tool("vale")
    assert str(error.value) == (
        f"vale 3.28.1 (pinned in {draft_world.root / 'mise.toml'}) is not installed "
        "and could not be installed: mise install exited 1: no network"
    )


@pytest.mark.parametrize("name", ["gh", "git"])
def test_find_tool_keeps_the_path_lookup_for_gh_and_git(
    draft_world: World, name: str
) -> None:
    (draft_world.root / "mise.toml").write_text(f'[tools]\n{name} = "0.0.1"\n')
    found = tools.find_tool(name)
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
    assert tools.find_tool("gh") == str(installed)
    assert draft_world.calls("mise")[0]["argv"] == ["which", "gh"]


def test_find_tool_prefers_the_worktree_shim_to_mise_for_gh(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    shim = worktree_tool(world, "gh")
    (world.bin / "gh").unlink()
    world.fake("mise", stdout="/mise/gh\n")
    monkeypatch.chdir(world.root / ".github")
    assert tools.find_tool("gh") == str(shim)
    assert world.calls("mise") == []


def test_find_tool_missing(draft_world: World) -> None:
    (draft_world.bin / "gh").unlink()
    with pytest.raises(SystemExit, match=r"gh not found in \.bazel_env"):
        tools.find_tool("gh")
    draft_world.fake("mise", rc=1, stderr="not installed")
    with pytest.raises(SystemExit, match="gh not found"):
        tools.find_tool("gh")
    draft_world.fake("mise", rc=0, stdout="\n")
    with pytest.raises(SystemExit, match="gh not found"):
        tools.find_tool("gh")


def test_find_tool_names_an_unpinned_missing_tool(draft_world: World) -> None:
    del draft_world
    with pytest.raises(SystemExit, match=r"^absent_tool not found$"):
        tools.find_tool("absent_tool")


def test_find_tools_returns_each_path(world: World) -> None:
    shim = worktree_tool(world, "cog")
    (world.bin / "cog").unlink()
    leak = worktree_tool(world, "gitleaks-raw")
    (world.bin / "gitleaks").unlink()
    assert tools.find_tools(["cog", "vale", "gitleaks"], unwrapped={"gitleaks"}) == {
        "cog": str(shim),
        "vale": str(world.bin / "vale"),
        "gitleaks": str(leak),
    }


def test_run_gives_the_child_no_terminal(world: World) -> None:
    del world
    done = tools.run(
        [
            str(Path(sys.executable)),
            "-c",
            "import sys;print(sys.stdin.isatty(), repr(sys.stdin.read()))",
        ]
    )
    assert done.stdout == "False ''\n"
    done = tools.run(
        [sys.executable, "-c", "import sys;print(sys.stdin.read())"], stdin="hi"
    )
    assert done.stdout == "hi\n"


def test_run_uses_the_given_directory(tmp_path: Path) -> None:
    done = tools.run(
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
    assert tools.root(elsewhere) == elsewhere


def test_run_refreshes_gh_token_before_invoking_gh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gh, rf = tmp_path / "gh", tools.github_refresh
    events: list[int] = []
    write_fake(gh, "print('ok')")
    refusal = rf.FRESH_REFUSAL
    monkeypatch.setattr(rf, "refresh_if_served", lambda: events.append(1))
    assert (tools.run([str(gh), "pr", "create"]).stdout, events) == ("ok\n", [1])

    def refuse() -> None:
        raise rf.RefreshError(refusal)

    monkeypatch.setattr(rf, "refresh_if_served", refuse)
    with pytest.raises(SystemExit, match=refusal):
        tools.run([str(gh), "pr", "create"])


def fake_run(
    seen: list[tuple[list[str], str]], stdout: str, code: int = 0, stderr: str = ""
) -> Callable[..., subprocess.CompletedProcess[str]]:
    def run(
        argv: list[str], *, cwd: Path | None = None, **_kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        assert cwd is not None
        seen.append((argv, (cwd / vale.PATH).read_text()))
        assert all((cwd / name).is_symlink() for name in vale.CONFIGS)
        return subprocess.CompletedProcess(argv, code, stdout, stderr)

    return run


@pytest.fixture
def repo(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    (tmp_path / ".vale.ini").write_text("StylesPath = .vale\n")
    (tmp_path / ".vale").mkdir()
    (tmp_path / "MODULE.bazel").touch()
    monkeypatch.setattr(tools, "root", lambda _cwd=None: tmp_path)
    monkeypatch.setattr(vale, "installed_root", lambda: tmp_path)

    def find_tool(name: str, *, cwd: Path | None = None) -> str:
        assert cwd in {None, tmp_path}
        return f"/pin/{name}"

    monkeypatch.setattr(tools, "find_tool", find_tool)
    return tmp_path


@pytest.mark.usefixtures("repo")
def test_errors_reports_each_alert_at_error_level(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[list[str], str]] = []
    alerts = '{"text.md": [{"Line": 3, "Check": "project.Rule", "Message": "No."}]}'
    monkeypatch.setattr(tools, "run", fake_run(seen, alerts, code=1))
    assert vale.errors("one\ntwo\nthree\n") == [(3, "project.Rule: No.")]
    assert seen == [
        (
            ["/pin/vale", "--output=JSON", "--minAlertLevel=error", "text.md"],
            "one\ntwo\nthree\n",
        )
    ]


@pytest.mark.usefixtures("repo")
def test_errors_is_empty_for_clean_text(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tools, "run", fake_run([], "{}"))
    assert vale.errors("Fine.") == []


@pytest.mark.parametrize(
    ("stdout", "code", "stderr"),
    [
        ("", 2, "E100 bad config"),
        ("[]", 0, ""),
        ('{"text.md": [{}]}', 1, ""),
        ("{}", 2, ""),
    ],
)
@pytest.mark.usefixtures("repo")
def test_errors_refuses_when_vale_cannot_judge(
    monkeypatch: pytest.MonkeyPatch, stdout: str, code: int, stderr: str
) -> None:
    monkeypatch.setattr(tools, "run", fake_run([], stdout, code, stderr))
    with pytest.raises(vale.ValeError, match="vale failed"):
        vale.errors("Text.")


def test_errors_uses_the_installed_config_outside_a_checkout(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    # The working directory holds no Vale config; the installed copy does.
    monkeypatch.setattr(tools, "root", lambda _cwd=None: elsewhere)
    monkeypatch.setattr(vale, "installed_root", lambda: repo)
    monkeypatch.setattr(tools, "run", fake_run([], "{}"))
    assert vale.errors("Fine.") == []


def test_installed_root_copies_the_packaged_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    packaged = tmp_path / "packaged"
    (packaged / "styles" / "project").mkdir(parents=True)
    (packaged / "styles" / "project" / "Rule.yml").write_text("rule\n")
    (packaged / "vale.ini").write_text("StylesPath = .vale\n")
    (packaged / "mise.toml").write_text('[tools]\nvale = "3.0.0"\n')
    monkeypatch.setattr(vale, "PACKAGED", packaged)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    copy = vale.installed_root()
    assert copy.parent == tmp_path / "data" / "tbhbdev" / "vale"
    assert (copy / ".vale" / "project" / "Rule.yml").read_text() == "rule\n"
    assert (copy / ".vale.ini").read_text() == "StylesPath = .vale\n"
    assert "vale" in (copy / "mise.toml").read_text()
    assert vale.installed_root() == copy
    (copy / ".vale" / "Google").mkdir()
    (packaged / "mise.toml").write_text('[tools]\nvale = "3.1.0"\n')
    upgraded = vale.installed_root()
    assert upgraded != copy
    assert not (upgraded / ".vale" / "Google").exists()


def test_installed_root_is_keyed_by_the_bundled_vocabulary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    packaged = tmp_path / "packaged"
    vocab = packaged / "styles" / "config" / "vocabularies" / "project"
    vocab.mkdir(parents=True)
    (vocab / "accept.txt").write_text("alpha\n")
    (packaged / "vale.ini").write_text("StylesPath = .vale\n")
    (packaged / "mise.toml").write_text('[tools]\nvale = "3.0.0"\n')
    monkeypatch.setattr(vale, "PACKAGED", packaged)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    first = vale.installed_root()
    (vocab / "accept.txt").write_text("alpha\nbeta\n")
    second = vale.installed_root()
    assert second != first
    assert (
        second / ".vale" / "config" / "vocabularies" / "project" / "accept.txt"
    ).read_text() == "alpha\nbeta\n"


def test_installed_root_leaves_no_partial_tree_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    packaged = tmp_path / "packaged"
    packaged.mkdir()
    (packaged / "vale.ini").write_text("StylesPath = .vale\n")
    (packaged / "mise.toml").write_text('[tools]\nvale = "3.0.0"\n')
    monkeypatch.setattr(vale, "PACKAGED", packaged)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    parent = tmp_path / "data" / "tbhbdev" / "vale"
    with pytest.raises(FileNotFoundError):
        vale.installed_root()
    assert list(parent.iterdir()) == []
    (packaged / "styles").mkdir()
    copy = vale.installed_root()
    assert list(parent.iterdir()) == [copy]
    assert (copy / ".vale.ini").is_file()
    assert (copy / "mise.toml").is_file()


@pytest.mark.parametrize("winner", [True, False])
def test_installed_root_survives_a_failed_rename_only_after_a_winner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, winner: bool
) -> None:
    packaged = tmp_path / "packaged"
    (packaged / "styles").mkdir(parents=True)
    (packaged / "vale.ini").write_text("StylesPath = .vale\n")
    (packaged / "mise.toml").write_text('[tools]\nvale = "3.0.0"\n')
    monkeypatch.setattr(vale, "PACKAGED", packaged)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    real_replace = Path.replace

    def rename(self: Path, target: Path) -> Path:
        if winner:
            real_replace(self, target)
        msg = "rename failed"
        raise OSError(msg)

    monkeypatch.setattr(Path, "replace", rename)
    if winner:
        assert (vale.installed_root() / ".vale.ini").is_file()
    else:
        with pytest.raises(OSError, match="rename failed"):
            vale.installed_root()


def test_installed_root_syncs_styles_with_vale_itself(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (repo / ".vale.ini").write_text("StylesPath = .vale\nBasedOnStyles = Google\n")
    (repo / "MODULE.bazel").unlink()
    seen: list[list[str]] = []

    def run(
        argv: list[str], *, cwd: Path | None = None, **_kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        seen.append(argv)
        if argv[1:] == ["sync"]:
            assert cwd == repo
            (repo / ".vale" / "Google").mkdir()
        return subprocess.CompletedProcess(argv, 0, "{}", "")

    monkeypatch.setattr(tools, "run", run)
    assert vale.errors("Clean.\n") == []
    assert seen[0] == ["/pin/vale", "sync"]
    assert not any("bazelisk" in argv[0] for argv in seen)


def test_installed_root_refuses_when_vale_sync_fails(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (repo / ".vale.ini").write_text("StylesPath = .vale\nBasedOnStyles = Google\n")
    (repo / "MODULE.bazel").unlink()

    def run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, 1, "", "no net")

    monkeypatch.setattr(tools, "run", run)
    with pytest.raises(vale.ValeError, match=r"`vale sync` exited 1: no net"):
        vale.errors("Clean.\n")


def test_errors_refuses_without_any_config(repo: Path) -> None:
    (repo / ".vale.ini").unlink()
    (repo / ".vale").rmdir()
    with pytest.raises(vale.ValeError, match=r"missing lint config \.vale\.ini"):
        vale.errors("Text.")


@pytest.mark.parametrize(
    ("absent", "pattern"),
    [(".vale", r"missing lint config \.vale "), (".vale.ini", r"\.vale\.ini ")],
)
def test_errors_refuses_a_half_present_config(
    repo: Path, absent: str, pattern: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    if absent == ".vale":
        (repo / ".vale").rmdir()
    else:
        (repo / ".vale.ini").unlink()
    ran: list[tuple[list[str], str]] = []
    monkeypatch.setattr(tools, "run", fake_run(ran, "{}"))
    with pytest.raises(vale.ValeError, match=pattern):
        vale.errors("Text.")
    assert not ran


def test_errors_does_not_mix_a_half_present_config_with_the_installed_copy(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / ".vale").mkdir(parents=True)
    # The working checkout holds styles only; the installed copy is whole.
    monkeypatch.setattr(tools, "root", lambda _cwd=None: elsewhere)
    monkeypatch.setattr(vale, "installed_root", lambda: repo)
    message = rf"missing lint config \.vale\.ini in {elsewhere}"
    with pytest.raises(vale.ValeError, match=message):
        vale.errors("Text.")


def test_errors_resolves_bazelisk_from_the_selected_checkout(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (repo / ".vale.ini").write_text("StylesPath = .vale\nBasedOnStyles = Google\n")
    seen: list[list[str]] = []
    monkeypatch.setattr(tools, "run", styled_run(repo, seen, sync=True))
    where: dict[str, Path | None] = {}

    def find_tool(name: str, *, cwd: Path | None = None) -> str:
        where[name] = cwd
        return f"/pin/{name}"

    monkeypatch.setattr(tools, "find_tool", find_tool)
    vale.errors("Clean.\n")
    assert where["bazelisk"] == repo


def styled_run(
    repo: Path, seen: list[list[str]], *, sync: bool, vale_out: str = "{}"
) -> Callable[..., subprocess.CompletedProcess[str]]:
    def run(
        argv: list[str], *, cwd: Path | None = None, **_kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        seen.append(argv)
        if argv[1:] == ["query", "//:vale_sync"]:
            assert cwd == repo
            return subprocess.CompletedProcess(argv, 0, "//:vale_sync\n", "")
        if argv[1:] == ["run", "//:vale_sync"]:
            assert cwd == repo
            if sync:
                (repo / ".vale" / "Google").mkdir()
            return subprocess.CompletedProcess(argv, 0 if sync else 3, "", "no net")
        return subprocess.CompletedProcess(argv, 0, vale_out, "")

    return run


def test_errors_syncs_a_missing_style_once_then_lints(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (repo / ".vale.ini").write_text(
        "StylesPath = .vale\nBasedOnStyles = Vale, Google\n"
    )
    seen: list[list[str]] = []
    monkeypatch.setattr(tools, "run", styled_run(repo, seen, sync=True))
    assert vale.errors("Clean.\n") == []
    assert [argv[1] for argv in seen] == ["query", "run", "--output=JSON"]


def test_errors_leaves_text_unchecked_when_the_sync_fails(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (repo / ".vale.ini").write_text("StylesPath = .vale\nBasedOnStyles = Google\n")
    seen: list[list[str]] = []
    monkeypatch.setattr(tools, "run", styled_run(repo, seen, sync=False))
    with pytest.raises(vale.ValeError, match=r"missing from \.vale/: Google.*no net"):
        vale.errors("Clean.\n")
    assert [argv[1] for argv in seen] == ["query", "run"]


def test_gh_command_raises_one_error_with_the_exit_code_and_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    argv = ["/example/bin/gh", "pr", "view", "1"]

    def fail(
        command: list[str], **options: object
    ) -> subprocess.CompletedProcess[bytes]:
        assert command == argv
        assert options["text"] is False
        return subprocess.CompletedProcess(argv, 4, b"reply\n", b"denied\n")

    monkeypatch.setattr(subprocess, "run", fail)

    with pytest.raises(gh_command.GHCommandError, match="exit 4") as error:
        gh_command.run(argv, stdin=b"")

    assert error.value.returncode == 4
    assert error.value.stdout == b"reply\n"
    assert error.value.stderr == b"denied\n"


_TOP = Path(__file__).resolve().parents[5]


@pytest.mark.skipif(
    not (_TOP / ".vale.ini").is_file() or not (_TOP / "mise.toml").is_file(),
    reason="the repository's Vale files are not here",
)
def test_packaged_vale_config_matches_the_repository() -> None:
    packaged = vale.PACKAGED
    assert (packaged / vale.PACKAGED_INI).read_text() == (
        _TOP / ".vale.ini"
    ).read_text()
    pin = re.search(r'^vale = "(.+)"$', (_TOP / "mise.toml").read_text(), re.MULTILINE)
    assert pin
    assert pin[1] in (packaged / vale.PACKAGED_PINS).read_text()
    styles = packaged / vale.PACKAGED_STYLES
    # The tests, IMPORT-MAP and README beside the rules stay out of the wheel.
    kept = sorted(p.relative_to(styles) for p in styles.rglob("*") if p.is_file())
    assert kept
    for name in kept:
        # The end-of-file hook may add the final newline to the copy.
        copy = (styles / name).read_text().rstrip()
        assert copy == (_TOP / ".vale" / name).read_text().rstrip()
