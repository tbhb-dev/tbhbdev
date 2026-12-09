# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import os
import platform
import runpy
import shutil
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

import pytest
lazy from pytest_mock import MockerFixture

FAKE = r"""
import os
import shlex
import subprocess
import sys
from pathlib import Path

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

def candidates(*, batch):
    labels = [] if mode in ("empty", "only-new", "new-manual") else [
        "//go:cmd_test", "//go:lib_test",
    ]
    if not batch and mode in ("new", "new-and-affected", "only-new", "new-manual"):
        labels.append("//go:new_test")
    return labels

if os.path.basename(sys.argv[0]) == "td":
    targets = args[args.index("-targets") + 1]
    Path(os.environ["TD_TARGETS"]).write_text(targets, encoding="utf-8")
    if "-before-query-error-behavior=fatal" in args:
        assert set(shlex.split(targets[4:-1])) <= set(candidates(batch=True))
    if mode == "fail":
        subprocess.run(["git", "checkout", "-q", args[-1]], check=True)
        sys.exit(3)
    assert "-bazel-opts=--keep_going" in args
    if mode == "new-and-affected":
        print("//go:lib_test Changes: FileContents")
    elif mode != "new":
        print("//go:lib_test Changes: FileContents\n//go:cmd_test\n//go:lib_test")
elif args[0] == "cquery":
    if mode == "new-manual" and '"//go:new_test"' in args[-1]:
        print('{"results":[{"target":{"rule":{"attribute":'
              '[{"name":"tags","stringListValue":["manual"]}]}}}]}')
    else:
        print("[]" if mode == "bad-tags" else "{}")
elif "--consistent_labels" in args:
    if mode != "missing-check":
        for label in args[-1].split("set(")[1].rstrip(")").split():
            print("@@" + label)
elif "--output=streamed_jsonproto" in args:
    assert os.path.basename(os.getcwd()) == "sub"
    if mode == "base-fail" and args[0] == "--batch":
        sys.exit(6)
    if mode == "bad-json":
        print("invalid JSON")
else:
    for label in candidates(batch=args[0] == "--batch"):
        print(label)
"""


class Scratch(NamedTuple):
    repo: Path
    env: dict[str, str]
    base: str
    head: str

    def git(self, *args: str) -> str:
        cmd = [self.env["REAL_GIT"], *args]
        return subprocess.check_output(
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
            patch.setattr(sys, "path", [str(source), *sys.path])
            patch.chdir(self.repo / "sub")
            patch.setattr(os, "environ", self.env | overrides)
            runpy.run_module("affected_targets", run_name="__main__", alter_sys=True)


@pytest.fixture
def scratch(tmp_path: Path) -> Scratch:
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
        "TD_TARGETS": str(tmp_path / "td-targets"),
        "EVENT": "pull_request",
        "BAZEL_OPTS": "--config=ci\t--keep_going",
        "GITHUB_OUTPUT": str(tmp_path / "output"),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
    }
    checkout = Scratch(repo, env, "", "")
    checkout.git("init", "-q", "-b", "main")
    checkout.git("config", "user.name", "test")
    checkout.git("config", "user.email", "test@example.invalid")
    base = checkout.commit("sub/keep.txt")
    head = checkout.commit("guide.md")
    env.update(BASE_SHA=base, HEAD_SHA=head)
    return Scratch(repo, env, base, head)


def result(scratch: Scratch, **env: str) -> tuple[dict[str, str], str]:
    output = Path(scratch.env["GITHUB_OUTPUT"])
    output.write_text("", encoding="utf-8")
    scratch.run(**env)
    lines = output.read_text(encoding="utf-8").splitlines()
    values = dict(line.split("=", 1) for line in lines[:4])
    targets = Path(values["file"]).read_text(encoding="utf-8")
    assert lines[4] == f"targets<<{lines[-1]}"
    assert lines[5:-1] == targets.splitlines()
    assert scratch.git("rev-parse", "HEAD") == (env.get("HEAD_SHA") or scratch.head)
    assert scratch.git("status", "--porcelain") == ""
    assert scratch.git("worktree", "list", "--porcelain").count("worktree ") == 1
    return values, targets


def test_pull_request_twice(scratch: Scratch) -> None:
    first, targets = result(scratch)
    assert (first["all"], first["count"]) == ("false", "4")
    assert (
        targets
        == "//:gazelle_test\n//:gitleaks_history_test\n//go:cmd_test\n//go:lib_test\n"
    )
    log = Path(first["file"]).with_name("target-determinator.log")
    assert "//go:lib_test Changes: FileContents" in log.read_text(encoding="utf-8")
    second, _ = result(scratch, EVENT="push")
    assert first["file"] != second["file"]
    assert Path(first["file"]).read_text(encoding="utf-8") == targets
    summary = Path(scratch.env["GITHUB_STEP_SUMMARY"]).read_text(encoding="utf-8")
    assert "Selected 4 test targets" in summary


@pytest.mark.parametrize(("base", "count"), [("", "4"), ("HEAD", "1")])
def test_dispatch(scratch: Scratch, base: str, count: str) -> None:
    env = {"EVENT": "workflow_dispatch", "BASE_SHA": base}
    values, _ = result(scratch, **env, FAKE="empty" if base else "")
    assert values["count"] == count
    reason = (
        "no candidate tests in common between base and head"
        if base
        else f"target-determinator compared {scratch.base} with {scratch.head}"
    )
    assert values["reason"] == reason


@pytest.mark.parametrize(
    ("env", "reason"),
    [
        ({"EVENT": "push"}, "a 'push' event tests everything"),
        ({"EVENT": "schedule", "BASE_SHA": ""}, "the base '' is missing"),
        ({"EVENT": ""}, "a '' event tests everything"),
        ({"HEAD_SHA": ""}, "no event head"),
        ({"BASE_SHA": ""}, "the base '' is missing"),
        ({"EVENT": "workflow_dispatch", "BASE_SHA": "missing"}, "the dispatch base"),
        ({"TIMEOUT_MINUTES": "1.5"}, "is not a whole number"),
        ({"FAKE": "fail"}, "target-determinator failed with exit status 3"),
        ({"FAKE": "base-fail"}, "base candidate tests failed with exit status 6"),
        ({"FAKE": "bad-json"}, "candidate tests failed with exit status 1"),
        ({"FAKE": "bad-tags"}, "tags are unreadable"),
        ({"FAKE": "missing-check"}, "workspace checks failed with exit status 1"),
        ({"TIMEOUT_SECONDS": "-1"}, "timed out after -1 seconds"),
        ({"TD": "/missing/target-determinator"}, "exit status 127"),
    ],
)
def test_fallback(scratch: Scratch, env: dict[str, str], reason: str) -> None:
    values, _ = result(scratch, **env)
    assert (values["all"], values["count"]) == ("true", "all")
    assert reason in values["reason"]


@pytest.mark.parametrize(
    ("mode", "existing"), [("new", ""), ("new-and-affected", "//go:lib_test\n")]
)
def test_added_test_selects_itself(scratch: Scratch, mode: str, existing: str) -> None:
    values, targets = result(scratch, FAKE=mode)
    assert values["all"] == "false"
    assert (
        targets
        == f"//:gazelle_test\n//:gitleaks_history_test\n{existing}//go:new_test\n"
    )
    assert values["count"] == str(len(targets.splitlines()))
    requested = Path(scratch.env["TD_TARGETS"]).read_text(encoding="utf-8")
    assert requested == 'set("//go:cmd_test" "//go:lib_test")'


def test_only_new_test_skips_determinator(scratch: Scratch) -> None:
    values, targets = result(scratch, FAKE="only-new")
    assert (values["all"], values["count"]) == ("false", "3")
    assert values["reason"] == "no candidate tests in common between base and head"
    assert targets == "//:gazelle_test\n//:gitleaks_history_test\n//go:new_test\n"
    assert not Path(scratch.env["TD_TARGETS"]).exists()


def test_new_manual_test_falls_back(scratch: Scratch) -> None:
    values, _ = result(scratch, FAKE="new-manual")
    assert values["all"] == "true"
    assert (
        values["reason"]
        == "an affected test is tagged manual, or its tags are unreadable"
    )


def test_checkout_behind_event_head(scratch: Scratch) -> None:
    scratch.git("checkout", "-q", scratch.base)
    values, _ = result(scratch)
    assert values["all"] == "true"
    assert values["reason"].endswith(f"is not the event's head {scratch.head}")


@pytest.mark.parametrize(
    ("step", "reason"),
    [
        ("diff", "git diff failed"),
        ("--show-prefix", "locating the Bazel workspace"),
        ("remove", "removing the base worktree"),
    ],
)
def test_git_failure(scratch: Scratch, step: str, reason: str) -> None:
    Path(scratch.env["TD"]).with_name("git").symlink_to("td")
    values, _ = result(scratch, BREAK_GIT=step)
    assert values["all"] == "true"
    assert reason in values["reason"]


def test_config_and_hidden_changes(scratch: Scratch) -> None:
    scratch.git("update-index", "--assume-unchanged", "guide.md")
    values, _ = result(scratch)
    assert "flagged index entries" in values["reason"]
    head = scratch.commit("MODULE.bazel")
    values, _ = result(scratch, HEAD_SHA=head)
    assert values["reason"] == "MODULE.bazel changed"


def test_download_unavailable(scratch: Scratch, mocker: MockerFixture) -> None:
    mocker.patch.object(platform, "system", autospec=True, return_value="Darwin")
    del scratch.env["TD"]
    values, _ = result(scratch)
    assert values["reason"] == "target-determinator is unavailable on this runner"


@pytest.mark.parametrize(
    ("no_checkout", "message"),
    [
        (True, "no Git checkout, so the event's head can't be verified"),
        (False, "bazel-opts must be one line"),
    ],
)
def test_hard_failure(
    scratch: Scratch,
    no_checkout: bool,
    message: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    if no_checkout:
        repo = Path(scratch.env["RUNNER_TEMP"])
        (repo / "sub").mkdir()
        scratch = scratch._replace(repo=repo)
    with pytest.raises(SystemExit) as error:
        scratch.run(BAZEL_OPTS="--config=ci\n--keep_going")
    assert error.value.code == 1
    assert capsys.readouterr().err == f"affected-targets: {message}; stopping\n"
    assert not Path(scratch.env["GITHUB_OUTPUT"]).exists()
