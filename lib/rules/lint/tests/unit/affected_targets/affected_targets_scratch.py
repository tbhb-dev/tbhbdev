# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Scratch checkout and fake Bazel tools for the affected-targets runner."""

# ruff: noqa: INP001

import os
import runpy
import shutil
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

import pytest

FAKE = r"""
import os
import subprocess
import sys

args = sys.argv[1:]
if os.path.basename(sys.argv[0]) == "git":
    command = [os.environ["REAL_GIT"], *args]
    if os.getenv("BREAK_GIT") in args:
        if "remove" in args:
            subprocess.run(command, check=True)
        sys.exit(6)
    os.execv(command[0], command)
assert not any("GITHUB_" + key in os.environ for key in
               ("OUTPUT", "STEP_SUMMARY", "ENV", "PATH", "STATE"))
assert sys.stdin.read() == ""
mode = os.getenv("FAKE", "")
if os.path.basename(sys.argv[0]) == "td":
    if mode == "fail":
        subprocess.run(["git", "checkout", "-q", args[-1]], check=True)
        sys.exit(3)
    assert "-bazel-opts=--keep_going" in args
    print("//go:lib_test Changes: FileContents\n//go:cmd_test\n//go:lib_test")
elif args[0] == "cquery":
    print("[]" if mode == "bad-tags" else "{}")
elif "--consistent_labels" in args:
    if mode != "missing-check":
        print("@@//:gazelle_test")
elif "--output=streamed_jsonproto" in args:
    assert os.path.basename(os.getcwd()) == "sub"
    if mode == "base-fail" and args[0] == "--batch":
        sys.exit(6)
    if mode == "bad-json":
        print("invalid JSON")
else:
    if mode != "empty" and (mode != "new" or args[0] != "--batch"):
        print("//go:cmd_test\n//go:lib_test")
"""


class Scratch(NamedTuple):
    repo: Path
    env: dict[str, str]
    base: str
    head: str

    def git(self, *args: str) -> str:
        cmd = [self.env["REAL_GIT"], *args]
        return subprocess.check_output(  # noqa: S603
            cmd, cwd=self.repo, env=self.env, text=True
        ).strip()

    def commit(self, name: str) -> str:
        (self.repo / name).touch()
        self.git("add", name)
        self.git("-c", "commit.gpgsign=false", "commit", "-qm", name)
        return self.git("rev-parse", "HEAD")

    def run(self, **overrides: str) -> None:
        source = Path.cwd() / ".github/actions/affected-targets"
        with pytest.MonkeyPatch.context() as patch:
            patch.syspath_prepend(source)
            patch.chdir(self.repo / "sub")
            patch.setattr(os, "environ", self.env | overrides)
            runpy.run_module("affected_targets", run_name="__main__", alter_sys=True)


def scratch_repo(tmp_path: Path) -> Scratch:
    repo = tmp_path / "repo"
    (repo / "sub").mkdir(parents=True)
    tools = tmp_path / "bin"
    tools.mkdir()
    (tools / "python3").symlink_to(sys.executable)
    td = tools / "td"
    td.write_text(f"#!/usr/bin/env python3\n{FAKE}", encoding="utf-8")
    td.chmod(0o755)
    (tools / "bazelisk").symlink_to(td)
    git = shutil.which("git")
    if not git:
        pytest.fail("Git is required")
    env = os.environ | {
        "REAL_GIT": git,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CEILING_DIRECTORIES": str(tmp_path),
        "PATH": os.pathsep.join((str(tools), os.environ["PATH"])),
        "RUNNER_TEMP": str(tmp_path),
        "TD": str(td),
        "EVENT": "pull_request",
        "BAZEL_OPTS": "--config=ci\t--keep_going",
        "GITHUB_OUTPUT": str(tmp_path / "output"),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
    }
    scratch = Scratch(repo, env, "", "")
    scratch.git("init", "-q", "-b", "main")
    scratch.git("config", "user.name", "test")
    scratch.git("config", "user.email", "test@example.invalid")
    base = scratch.commit("sub/keep.txt")
    head = scratch.commit("guide.md")
    env.update(BASE_SHA=base, HEAD_SHA=head)
    return Scratch(repo, env, base, head)
