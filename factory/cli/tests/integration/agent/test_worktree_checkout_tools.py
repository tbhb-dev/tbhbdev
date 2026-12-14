"""Check tool repair when preparing a build workspace."""

import os
from pathlib import Path

import pytest

from tbhbdev.agent import worktree_checkout
from tbhbdev.testing.builders.agent_host_example import (
    commit,
    constant,
    git,
    repository,
    run_request,
)
from tbhbdev.testing.fixtures.fake_tool import write_fake


def pinned_ruff_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, dict[str, str], str]:
    seed, clone = repository(tmp_path)
    (seed / "mise.toml").write_text('[tools]\nruff = "9.9.8"\n')
    commit(seed, "old ruff pin")
    git(seed, "push", "origin", "HEAD:refs/heads/old-pins")
    (seed / "mise.toml").write_text('[tools]\nruff = "9.9.9"\n')
    head = commit(seed, "raise the ruff pin")
    git(seed, "push", "origin", "main")
    old = tmp_path / "data/mise/installs/ruff/9.9.8/ruff"
    old.parent.mkdir(parents=True)
    write_fake(old, "", version="9.9.8")
    tools = tmp_path / ".local/bin"
    tools.mkdir(parents=True)
    (tools / "ruff").symlink_to(old)
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(
        worktree_checkout.worktree_hooks, "verify_run_hooks", constant(None)
    )
    return clone, {"PATH": str(tools)}, head


def test_review_start_accepts_pins_that_differ_from_the_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone, env, head = pinned_ruff_checkout(tmp_path, monkeypatch)
    called = tmp_path / "called"
    write_fake(Path(env["PATH"]) / "mise", f"open({str(called)!r}, 'w').close()\n")
    request = run_request(profile="review", commit=head)
    path = worktree_checkout.create(clone, "review-pins", request, hook_env=env)
    assert git(path, "rev-parse", "HEAD") == head
    assert not called.exists()
    assert not (tmp_path / "state/tbhbdev/agent-runs/review-pins.log").exists()


@pytest.mark.parametrize(
    "result", ["failed", "lookup failed", "wrong version", "installed"]
)
def test_build_start_repairs_pins_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, result: str
) -> None:
    clone, env, _ = pinned_ruff_checkout(tmp_path, monkeypatch)
    link = Path(env["PATH"]) / "ruff"
    old = link.readlink()
    binary = tmp_path / "data/mise/installs/ruff/9.9.9/.mise-bins/ruff"
    commands = tmp_path / "commands"
    worktree = clone / ".worktrees/agent-build-pins"
    version = "9.9.8" if result == "wrong version" else "9.9.9"
    launcher = f"#!/bin/sh\necho ruff {version}\n"
    write_fake(
        link.with_name("mise"),
        "from pathlib import Path\n"
        "import sys\n"
        f"assert Path.cwd() == Path({str(worktree)!r})\n"
        f"with open({str(commands)!r}, 'a') as log:\n"
        "    print(' '.join(sys.argv[1:]), file=log)\n"
        f"tool = Path({str(binary)!r})\n"
        "match sys.argv[1:]:\n"
        "    case ['install', 'ruff@9.9.9']:\n"
        f"        if {result!r} == 'failed': sys.exit(1)\n"
        "        tool.parent.mkdir(parents=True)\n"
        f"        tool.write_text({launcher!r})\n"
        "        tool.chmod(0o755)\n"
        "    case ['which', 'ruff', '--tool=ruff@9.9.9']:\n"
        f"        if {result!r} == 'lookup failed': sys.exit(1)\n"
        "        print(tool)\n"
        "    case _: sys.exit(1)\n",
    )
    request = run_request()
    if result == "installed":
        assert worktree_checkout.create(clone, "build-pins", request, hook_env=env)
        assert worktree_checkout.create(clone, "again", request, hook_env=env)
        assert not (tmp_path / "state/tbhbdev/agent-runs/again.log").exists()
    else:
        with pytest.raises(worktree_checkout.Invalid) as caught:
            worktree_checkout.create(clone, "build-pins", request, hook_env=env)
        assert str(caught.value) == (
            "pinned check tools: ruff reports 9.9.8, expected pinned version 9.9.9. "
            "Run `tbhbdev install` from a checkout at the run's starting ref."
        )
        assert not worktree.exists()
    lines = (
        (tmp_path / "state/tbhbdev/agent-runs/build-pins.log").read_text().splitlines()
    )
    assert len(lines) == 1
    assert "pinned check tools" in lines[0]
    expected = {
        "failed": "could not be installed: mise install exited",
        "lookup failed": "mise which exited",
        "wrong version": "pins still differ",
        "installed": "installed",
    }
    assert expected[result] in lines[0]
    assert commands.read_text().splitlines().count("install ruff@9.9.9") == 1
    assert link.readlink() == old
    assert old.is_file()


def test_build_starts_at_both_installed_versions_without_mise(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone, env, _ = pinned_ruff_checkout(tmp_path, monkeypatch)
    link = Path(env["PATH"]) / "ruff"
    binary = link.readlink().parent.with_name("9.9.9") / "ruff"
    binary.parent.mkdir()
    write_fake(binary, "", version="9.9.9")
    link.unlink()
    link.symlink_to(binary)
    called = tmp_path / "called"
    write_fake(
        link.with_name("mise"),
        f"open({str(called)!r}, 'w').close()\nraise SystemExit(1)\n",
    )
    ref = "refs/heads/old-pins"
    for name, request in (
        ("new-pins", run_request()),
        ("old-pins", run_request(start_ref=ref, fetch_refs=[ref])),
    ):
        assert worktree_checkout.create(clone, name, request, hook_env=env)
        assert not (tmp_path / f"state/tbhbdev/agent-runs/{name}.log").exists()
    assert not called.exists()
    assert link.readlink() == binary
