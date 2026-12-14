# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Fixtures for the merge command's executable stand-ins."""

import os
import shlex
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from tbhbdev.testing.builders.merge_examples import SECTIONS
from tbhbdev.testing.fakes.merge_github import (
    COG,
    GH,
    GITLEAKS,
    Tools,
    amend,
    queue_data,
)
from tbhbdev.testing.fixtures.fake_tool import (
    link_git,
    write_test_hooks,
)

if TYPE_CHECKING:
    from pathlib import Path

# A stand-in for the host's private gitleaks config: it extends the committed
# config, defines the canary rule that marks it as the private one and adds one
# repository rule and one host rule.
PRIVATE_RULES = {
    "tbhb-private-canary": "merge-canary",
    "private-repo-1": "merge-repo",
    "tailnet-host-1": "merge-host",
}
POLICY = '[extend]\npath = ".gitleaks.toml"\n' + "".join(
    f'\n[[rules]]\nid = "{name}"\nregex = "{regex}"\n'
    for name, regex in PRIVATE_RULES.items()
)


def write_isolated_tool(script: Path, body: str) -> None:
    """Write a standard library stand-in that skips coverage startup."""
    source = script.with_name(script.name + ".py")
    source.write_text(body)
    python = shlex.quote(sys.executable)
    path = shlex.quote(str(source))
    script.write_text(f'#!/bin/sh\nexec {python} -I -S {path} "$@"\n')
    script.chmod(0o755)


@pytest.fixture
def tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tools:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    git_dir = tmp_path / "git"
    link_git(git_dir)
    cue = shutil.which("cue")
    assert cue is not None
    (bin_dir / "cue").symlink_to(cue)
    version = "1.2.3"
    for name, body in (("gh", GH), ("cog", COG), ("gitleaks", GITLEAKS)):
        write_isolated_tool(bin_dir / name, body.format(version=version))
    # One statement, not a loop: under Bazel's clean environment there is
    # nothing to remove, and a loop body that never runs is a missed branch.
    prefixes = ("CLAUDE", "CODEX", "ANTIGRAVITY", "GIT_")
    list(map(monkeypatch.delenv, [n for n in os.environ if n.startswith(prefixes)]))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{git_dir}")
    # The scan runs from the repository root and needs both configs.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".gitleaks.toml").write_text("")
    monkeypatch.chdir(repo)
    subprocess.run(["git", "init", "-q", "--template="], check=True)
    write_test_hooks(repo / ".git/hooks")
    private = tmp_path / ".config" / "gitleaks"
    private.mkdir(parents=True)
    (private / "private.toml").write_text(POLICY)
    made = Tools(bin_dir)
    made.view()
    return made


@pytest.fixture
def queued_tools(tools: Tools) -> Tools:
    tools.view(title="fix: tidy", body=SECTIONS, baseRefName="release/One")
    amend(
        tools,
        rules_out='[[{"type":"pull_request"}],'
        '[{"type":"merge_queue","parameters":{"merge_method":"MERGE"}}]]',
        queue_before_out=queue_data(
            removal={"id": "old", "reason": "An earlier removal"},
        ),
        queue_out=queue_data(state="OPEN", isInMergeQueue=True),
    )
    return tools
