"""Host orchestration with fake credentials and disposable launch processes."""

import dataclasses
import json
import os
import re
import select
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from contextlib import ExitStack
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast
from unittest.mock import Mock

import pytest

from tbhbdev import secrets
from tbhbdev.agent import (
    credentials,
    process_group,
    push,
    render,
    rescue,
    runfiles,
    shims,
    worktree_checkout,
    worktree_hooks,
)
from tbhbdev.agent.model import Harness, Invalid, Policy
from tbhbdev.agent.run_host import auth as host_auth
from tbhbdev.agent.run_host import dispatcher as host_dispatcher
from tbhbdev.agent.run_host import environment as host_environment
from tbhbdev.agent.run_host import execution as host_execution
from tbhbdev.agent.run_host import harness as host_harness
from tbhbdev.agent.run_host import intake as host_intake
from tbhbdev.agent.run_host import preflight as host_preflight
from tbhbdev.agent.run_host import workspace as host_workspace
from tbhbdev.agent.worktree import git as worktree_git
from tbhbdev.testing.builders.agent_host_example import (
    commit,
    constant,
    git,
    local_mirror_fetches,
    make_run,
    preparation,
    repository,
)
from tbhbdev.testing.fakes.host_runtime import Child, HostRuntime
from tbhbdev.testing.files import read_jsonl
lazy from tbhbdev.agent.run_host import state

if TYPE_CHECKING:
    from collections.abc import Callable

    from pytest_mock import MockerFixture

    type _BazelRun = Callable[..., tuple[state.Run, state.Prepared]]
    type _Runtime = Callable[[HostRuntime], HostRuntime]

__all__ = ["pytestmark"]

pytestmark = pytest.mark.usefixtures("host_run")


@pytest.mark.parametrize(
    ("reason", "rc"),
    [
        ("no agent slot available (max_concurrent_runs=2)", 200),
        ("remaining agent capacity is reserved for reviews", 201),
    ],
)
def test_execute_records_slot_refusal(
    tmp_path: Path, mocker: MockerFixture, reason: str, rc: int
) -> None:
    run = make_run(tmp_path)
    message = f"{run.host.name}: {reason}"
    error = host_execution.admission.SlotFullError(message)
    mocker.patch.object(
        host_execution.admission, "reserve", autospec=True, side_effect=error
    )
    mocker.patch.object(host_execution.sweep_first, "run_sweep", autospec=True)

    assert host_execution.execute(run, "example") == rc
    assert run.files.path("exit_code").read_text() == f"{rc}\n"
    assert run.files.path("phase").read_text() == "ended"
    assert run.files.path("log").read_text() == f"run refused: {message}\n"
    assert not run.files.path("launched").exists()


@pytest.mark.parametrize("hook_tools", ["missing", "directory", "file"])
def test_preflight_prepares_and_stops_signing_without_launch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    hook_tools: str,
) -> None:
    run = make_run(tmp_path)
    (run.home / ".bazel_env" / "bin").mkdir(parents=True)
    prepared = dataclasses.replace(
        preparation(run),
        delivery=credentials.Delivery({}, "example-key", claude_profile=None),
    )
    events: list[str] = []
    original_harness = host_harness.run_harness

    def harness(
        value: state.Run,
        ready: state.Prepared,
        stack: ExitStack,
        *,
        preflight_only: bool = False,
    ) -> int:
        assert isinstance(stack, ExitStack)
        assert preflight_only is True
        return original_harness(value, ready, stack, preflight_only=preflight_only)

    def prepare(operation: Callable[[], object], *_args: object) -> object:
        events.append("prepare")
        return operation()

    def workspace(value: state.Run) -> state.Prepared:
        assert value is run
        events.append("workspace")
        tools = Path(prepared.paths.worktree) / ".bazel_env" / "bin"
        tools.parent.mkdir()
        if hook_tools == "directory":
            tools.mkdir()
        elif hook_tools == "file":
            tools.touch()
        return prepared

    def sign(key: str, tmpdir: Path, deadline: float) -> Child:
        assert (key, tmpdir, deadline) == ("example-key", run.tmpdir, run.deadline)
        events.append("sign")
        return Child()

    def stop(child: Child) -> bool:
        assert child.pid == Child.pid
        events.append("stop")
        return True

    def command(
        value: state.Run,
        ready: state.Prepared,
        policy: Policy,
        executable: str,
        *,
        plan: tuple[str, Path] | None = None,
    ) -> tuple[str, ...]:
        assert (value is run, ready is prepared, plan) == (True, True, None)
        assert (bool(policy.env), Path(executable).is_absolute()) == (True, True)
        events.append("command")
        return (executable,)

    unexpected = Mock(side_effect=AssertionError("preflight must never launch or push"))
    monkeypatch.setattr(process_group, "prepare", prepare)
    monkeypatch.setattr(host_workspace, "prepare_workspace", workspace)
    monkeypatch.setattr(host_harness, "run_harness", harness)
    monkeypatch.setattr(credentials, "signing_agent", sign)
    monkeypatch.setattr(host_auth, "stop_agent", stop)
    monkeypatch.setattr(host_harness, "harness_command", command)
    monkeypatch.setattr(process_group, "launch_owned", unexpected)
    mocker.patch.object(push, "run", autospec=True, side_effect=unexpected)
    assert host_execution.execute(run, "example", preflight_only=True) == 0
    assert events == ["prepare", "workspace", "sign", "command", "stop"]
    status = (
        "present"
        if hook_tools == "directory"
        else "missing; commit hooks that call .bazel_env/bin will fail in this run"
    )
    assert run.files.path("log").read_text() == (
        "unsandboxed full access authorized_by=None\n"
        f"preflight: .bazel_env {status}\n"
        f"preflight ok: {run.home.parent / 'host-bin' / 'true'}\n"
    )
    assert run.files.path("exit_code").read_text() == "0\n"
    assert run.files.path("phase").read_text() == "ended"
    assert runfiles.latest(run.files.root)["example"]["exit_code"] == 0
    assert not run.files.path("launched").exists()


@pytest.mark.parametrize("phase", ["fetch", "secret"])
def test_startup_deadline_stops_the_recorded_setup_group(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture, phase: str
) -> None:
    run = make_run(tmp_path)
    _, clone = repository(run.home / "Code" / "github.com" / "tbhb-dev")
    clone.rename(clone.parent / "example-repo")
    local_mirror_fetches(monkeypatch, clone.parent / "origin")
    original = worktree_git.run

    def hang() -> str:
        code = (
            "import json, os, signal, sys; "
            "row = json.dumps([os.getpid(), os.getpgrp()]); "
            "os.write(int(sys.argv[1]), row.encode() + b'\\n'); "
            "signal.pause()"
        )
        return subprocess.check_output(
            [sys.executable, "-c", code, str(ready_write)],
            pass_fds=(ready_write,),
            text=True,
        )

    def clock() -> float:
        if not run.files.path("pgid").exists():
            return time.monotonic()
        assert select.select([ready_read], [], [], 5)[0], "setup child did not start"
        return run.deadline

    def git(path: Path, *args: str) -> str:
        return (
            hang()
            if phase == "fetch" and args[0] in ("fetch", "ls-remote")
            else original(path, *args)
        )

    def read(_reference: str, **_kwargs: object) -> str:
        return hang()

    monkeypatch.setattr(process_group, "boot_id", constant("example-boot"))
    monkeypatch.setattr(worktree_git, "run", git)
    monkeypatch.setattr(worktree_hooks, "verify_run_hooks", constant(None))
    if phase == "secret":
        prepared = preparation(run)
        monkeypatch.setattr(
            worktree_checkout, "create", constant(Path(prepared.paths.worktree))
        )
        mocker.patch.object(secrets, "read", autospec=True, side_effect=read)
    ready_read, ready_write = os.pipe()
    with os.fdopen(ready_read, "rb") as ready, os.fdopen(ready_write, "wb"):
        monkeypatch.setattr(
            process_group, "prepare", partial(process_group.prepare, clock=clock)
        )
        assert host_execution.execute(run, "example") == 124
        pid, group = json.loads(ready.readline())
    assert run.files.path("exit_code").read_text() == "124\n"
    assert not run.files.path("launched").exists()
    assert json.loads(run.files.path("pgid").read_text())["pgid"] == group
    assert process_group.leader_start(pid) is None
    assert process_group.leader_start(group) is None


@pytest.mark.parametrize("kind", ["mirror-fetch", "filesystem"])
def test_preparation_failure_through_worker_preserves_exit_category(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    run = make_run(tmp_path)
    _, clone = repository(run.home / "Code" / "github.com" / "tbhb-dev")
    clone.rename(clone.parent / "example-repo")
    monkeypatch.setattr(process_group, "boot_id", constant("example-boot"))
    if kind == "mirror-fetch":
        local_mirror_fetches(monkeypatch, clone.parent / "origin")
        original_git = worktree_git.run

        def git(path: Path, *args: str, token: str | None = None) -> str:
            if path.name == "example-repo.git" and args[0] == "fetch":
                err = (
                    "fatal: https://x-access-token:SECRET@github.com/"
                    "tbhb-dev/example-repo.git\nprivate detail"
                )
                raise subprocess.CalledProcessError(128, ["git", *args], stderr=err)
            return original_git(path, *args, token=token)

        monkeypatch.setattr(worktree_hooks, "verify_run_hooks", constant(None))
        monkeypatch.setattr(worktree_git, "run", git)
        monkeypatch.setattr(credentials, "fetch_token", constant(None))
        expected_rc = host_execution.SUBPROCESS_ERROR_EXIT
        expected_log = (
            "run preparation failed at mirror fetch "
            "(https://github.com/tbhb-dev/example-repo.git): "
            "fatal: https://[redacted]@github.com/tbhb-dev/example-repo.git"
        )
    else:
        original_dir = runfiles.private_dir

        def fail_dir(path: Path) -> Path:
            if path.name == "example-repo.git":
                raise PermissionError(13, "Permission denied", "/private/mirror")
            return original_dir(path)

        monkeypatch.setattr(runfiles, "private_dir", fail_dir)
        expected_rc = host_execution.OS_ERROR_EXIT
        expected_log = (
            "run preparation failed at mirror directory: Permission denied: mirror"
        )
    assert host_execution.execute(run, "example") == expected_rc
    assert not run.files.path("launched").exists()
    assert run.files.path("exit_code").read_text() == f"{expected_rc}\n"
    log = run.files.path("log").read_text()
    assert "SECRET" not in log
    assert "private detail" not in log
    assert expected_log in log


def test_claude_review_reaches_preparation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = make_run(
        tmp_path,
        harness="claude",
        profile="review",
        commit="0" * 40,
        timeout=900,
        claude_profile="primary",
        reason="example review",
    )

    reached = []

    def prepare(*_args: object) -> None:
        reached.append(True)
        message = "preparation reached"
        raise Invalid(message)

    monkeypatch.setattr(process_group, "prepare", prepare)
    run.files.receive(run.request)
    assert host_execution.execute(run, "example") == host_execution.INVALID_EXIT
    assert run.files.path("exit_code").read_text() == f"{host_execution.INVALID_EXIT}\n"
    assert reached == [True]
    assert "preparation reached" in run.files.path("log").read_text()
    assert not (run.tmpdir / "ssh.sock").exists()
    assert not (run.home / ".codex").exists()
    assert runfiles.latest(run.files.root)["example"]["state"] == "ended"


def test_failed_launch_still_records_completion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = make_run(tmp_path)
    run.files.receive(run.request)
    prepared = preparation(run)
    monkeypatch.setattr(process_group, "prepare", constant(prepared))
    monkeypatch.setattr(process_group, "launch_owned", Mock(side_effect=OSError))
    assert host_execution.execute(run, "example") == host_execution.OS_ERROR_EXIT
    assert (
        run.files.path("exit_code").read_text() == f"{host_execution.OS_ERROR_EXIT}\n"
    )
    assert not run.files.path("launched").exists()


@pytest.mark.parametrize(
    ("error", "attr"),
    [
        (Invalid("invalid setup"), "INVALID_EXIT"),
        (OSError("os setup error"), "OS_ERROR_EXIT"),
        (ValueError("bad value"), "VALUE_ERROR_EXIT"),
        (subprocess.SubprocessError("git failed"), "SUBPROCESS_ERROR_EXIT"),
    ],
)
def test_setup_failure_records_distinct_exit_code_and_message(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    attr: str,
) -> None:
    assert (expected := getattr(host_execution, attr)) != 1
    run = make_run(tmp_path)

    def prepare(operation: Callable[[], object], *_args: object) -> object:
        return operation()

    monkeypatch.setattr(process_group, "prepare", prepare)
    monkeypatch.setattr(host_workspace, "prepare_workspace", Mock(side_effect=error))
    expected = getattr(host_execution, attr)
    assert host_execution.execute(run, "example") == expected
    assert run.files.path("exit_code").read_text() == f"{expected}\n"
    assert str(error) in run.files.path("log").read_text()


def test_execute_preserves_path_for_unsandboxed_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = make_run(tmp_path, unsandboxed=True, authorized_by="tbhb-dev/example-repo#1")
    account_path = str(tmp_path / "account-bin")
    monkeypatch.setenv("PATH", account_path)

    def execute(*_args: object, **_kwargs: object) -> int:
        assert os.environ["PATH"] == account_path
        return 7

    monkeypatch.setattr(host_execution, "_execute", execute)
    assert host_execution.execute(run, "task") == 7


@pytest.mark.parametrize(
    ("outcome", "rc"),
    [
        ("success", 0),
        ("failure", host_execution.OS_ERROR_EXIT),
        ("timeout", 124),
        ("exit", 7),
    ],
)
def test_exec_removes_its_pytest_tree_after_each_outcome(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, outcome: str, rc: int
) -> None:
    run = make_run(tmp_path, timeout=1)
    other_tree = tmp_path / "pytest-of-another-run"
    other_tree.mkdir()
    other_file = other_tree / "test-file"
    other_file.write_text("keep")
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    run_dirs: list[Path] = []
    test = tmp_path / "test_probe.py"
    test.write_text(
        "from pathlib import Path\n"
        "from os import environ\n"
        "def test_temp(tmp_path):\n"
        "    assert tmp_path.is_relative_to(Path(environ['TMPDIR']))\n"
        "    tmp_path.joinpath('test-file').write_text('example')\n"
    )

    def load(_args: object, directory: Path) -> tuple[state.Run, str]:
        run.tmpdir = runfiles.private_dir(directory / "tools")
        run_dirs.append(directory)
        return run, "example task"

    def prepare(*_args: object) -> state.Prepared:
        return preparation(run)

    def launch(spec: process_group.Launch, **kwargs: object) -> Child:
        assert (
            spec.env["TMPDIR"] == spec.env["PYTEST_DEBUG_TEMPROOT"] == str(run.tmpdir)
        )
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "--confcutdir",
                str(tmp_path),
                str(test),
            ],
            env={
                **os.environ,
                "TMPDIR": spec.env["TMPDIR"],
                "PYTEST_DEBUG_TEMPROOT": spec.env["PYTEST_DEBUG_TEMPROOT"],
                "PYTEST_ADDOPTS": "",
                "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
            },
            check=True,
            capture_output=True,
        )
        assert next(run.tmpdir.glob("pytest-of-*/pytest-*/test_temp0/test-file"))
        (run.tmpdir / "outside").symlink_to(other_tree, target_is_directory=True)
        if outcome == "failure":
            raise OSError
        child = Child(code=rc, timeout=outcome == "timeout")
        cast("Callable[[Child], None]", kwargs["started"])(child)
        return child

    monkeypatch.setattr(host_intake, "files_for", constant(run.files))
    monkeypatch.setattr(host_intake, "load", load)
    monkeypatch.setattr(host_preflight, "preflight", constant(None))
    monkeypatch.setattr(process_group, "prepare", prepare)
    monkeypatch.setattr(process_group, "launch_owned", launch)
    monkeypatch.setattr(process_group, "record", constant(None))
    monkeypatch.setattr(process_group, "stop_owned", constant(value=True))
    assert host_dispatcher.main(["example"], "run-host") == rc
    assert run.files.path("exit_code").read_text() == f"{rc}\n"
    assert len(run_dirs) == 1
    assert not run_dirs[0].exists()
    assert other_file.read_text() == "keep"


@pytest.mark.parametrize(
    "case",
    [
        (True, True, 7),
        (True, False, host_execution.INVALID_EXIT),
        (False, False, 7),
    ],
)
def test_run_builds_required_shims_before_harness(
    tmp_path: Path,
    mocker: MockerFixture,
    case: tuple[bool, bool, int],
    bazel_run: _BazelRun,
    host_runtime: _Runtime,
) -> None:
    hook_reference, enabled, expected = case
    run, prepared = bazel_run(tmp_path, create_base=True)
    run.host = dataclasses.replace(run.host, build_shims=enabled)
    prepared = dataclasses.replace(prepared, auth_before="example-before")
    base = prepared.bases[0]
    workspace = Path(prepared.paths.worktree)
    if hook_reference:
        (workspace / "prek.toml").write_text(".bazel_env/bin/cog")
    runtime = host_runtime(HostRuntime(run, prepared, None))
    mocker.patch.object(host_preflight, "preflight", autospec=True)
    which = mocker.patch.object(
        shutil, "which", autospec=True, return_value="/tools/bazelisk"
    )
    deadline = run.deadline
    ticks = iter([100, 130])
    mocker.patch.object(
        host_execution, "time", SimpleNamespace(monotonic=lambda: next(ticks))
    )

    def build(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        assert runtime.phases == ["check", "workspace", "shims"]
        assert runtime.events == []
        (workspace / ".bazel_env/bin").mkdir(parents=True)
        (workspace / ".bazel_env/bin/cog").touch()
        return subprocess.CompletedProcess([], 1, b"", b"")

    call = mocker.patch.object(subprocess, "run", autospec=True, side_effect=build)
    assert host_execution.execute(run, "example") == expected
    assert run.files.path("exit_code").read_text() == f"{expected}\n"
    assert not base.exists()
    if enabled:
        assert runtime.events == ["group-stopped", "auth"]
        assert runtime.phases == ["check", "workspace", "shims", "ended"]
        assert run.deadline == deadline + 30
        which.assert_called_once()
        call.assert_called_once_with(
            ["/tools/bazelisk", "run", "//:bazel_env"],
            input=None,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=shims.SHIM_SECONDS,
            cwd=workspace,
            env=None,
            pass_fds=(),
            check=False,
        )
    else:
        assert run.deadline == deadline
        which.assert_not_called()
        call.assert_not_called()
        if hook_reference:
            assert runtime.events == ["auth"]
            assert runtime.phases == ["check", "workspace", "ended"]
            assert (
                "hook shims: the hooks need Bazel shims and this host has "
                "build_shims = false; run on another host\n"
                in run.files.path("log").read_text()
            )
        else:
            assert runtime.events == ["group-stopped", "auth"]
            assert runtime.phases == ["check", "workspace", "brief", "ended"]


def test_preflight_skips_build_shims(
    tmp_path: Path, mocker: MockerFixture, host_runtime: _Runtime
) -> None:
    run = make_run(tmp_path, expect_commit=True)
    prepared = dataclasses.replace(preparation(run), auth_before="example-before")
    run_harness = host_harness.run_harness
    host_runtime(HostRuntime(run, prepared, None))
    (Path(prepared.paths.worktree) / "prek.toml").write_text(".bazel_env/bin/cog")

    def probe(
        actual: state.Run,
        ready: state.Prepared,
        stack: ExitStack,
        *,
        preflight_only: bool,
    ) -> int:
        assert actual is run
        assert ready is prepared
        assert isinstance(stack, ExitStack)
        assert preflight_only is True
        return 0

    build = mocker.patch.object(host_execution, "build_shims", autospec=True)
    mocker.patch.object(
        host_harness, "run_harness", autospec=run_harness, side_effect=probe
    )
    assert host_execution.execute(run, "example", preflight_only=True) == 0
    build.assert_not_called()


def test_codex_preflight_without_github_reference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = make_run(tmp_path)
    creds = tuple(dataclasses.replace(c, gh=None) for c in run.settings.credentials)
    run = dataclasses.replace(
        run, settings=dataclasses.replace(run.settings, credentials=creds)
    )
    prepared = preparation(run)
    original_command = host_harness.harness_command
    commands: list[tuple[str, ...]] = []

    def command(
        value: state.Run,
        ready: state.Prepared,
        policy: Policy,
        executable: str,
        *,
        plan: tuple[str, Path] | None = None,
    ) -> tuple[str, ...]:
        result = original_command(value, ready, policy, executable, plan=plan)
        overrides = "\n".join(
            value for index, value in enumerate(result) if result[index - 1] == "-c"
        )
        env = tomllib.loads(overrides)["shell_environment_policy"]["set"]
        assert env["GH_CONFIG_DIR"] == str(run.tmpdir / "gh")
        assert env["GH_CONFIG_DIR"] == f"{env['TMPDIR']}/gh"
        commands.append(result)
        return result

    monkeypatch.setattr(process_group, "prepare", constant(prepared))
    monkeypatch.setattr(host_harness, "harness_command", command)
    assert host_execution.execute(run, "example", preflight_only=True) == 0
    assert len(commands) == 1
    assert f"preflight ok: {commands[0][0]}\n" in run.files.path("log").read_text()
    assert run.files.path("exit_code").read_text() == "0\n"
    assert not run.files.path("launched").exists()


def test_a_spike_reports_into_an_excluded_folder_of_its_checkout(
    tmp_path: Path,
) -> None:
    run = make_run(tmp_path, role="spike")
    _, workspace = repository(tmp_path / "repository")
    exclude = workspace / ".git" / "info" / "exclude"
    for _ in range(2):
        host_execution.prepare_brief(
            run, workspace, "example task", preflight_only=True
        )
    folder = workspace / "spike-report"
    prompt = run.files.path("prompt").read_text()
    assert f"name the report `README.md`: {folder}\n" in prompt
    assert exclude.read_text().splitlines().count("/spike-report/") == 1
    (folder / "probe.py").write_text("print(1)\n")
    assert git(workspace, "status", "--porcelain") == ""


def test_a_spike_check_moves_the_report_and_needs_its_readme(tmp_path: Path) -> None:
    run = make_run(tmp_path, role="spike")
    workspace = tmp_path / "work"
    (workspace / "spike-report").mkdir(parents=True)
    ready = preparation(run)
    paths = dataclasses.replace(ready.paths, worktree=str(workspace))
    prepared = dataclasses.replace(ready, paths=paths)
    assert host_execution._check(run, prepared, 0) == 1  # noqa: SLF001
    report = run.files.path("report")
    assert report.is_dir()
    assert f"no README.md in {report}" in run.files.path("log").read_text()


@pytest.mark.parametrize("harness", Harness)
def test_the_brief_carries_the_harness_subagent_rule(
    tmp_path: Path, harness: Harness
) -> None:
    """Agy and Codex, whose controls are prompt-only gaps, get a rule in the brief."""
    run = make_run(
        tmp_path,
        harness=harness,
        timeout=60 if harness is Harness.AGY else None,
        claude_profile="primary" if harness is Harness.CLAUDE else None,
        reason="example reason" if harness is Harness.CLAUDE else None,
    )
    host_execution.prepare_brief(run, tmp_path, "example task", preflight_only=True)
    text = run.files.path("prompt").read_text()
    assert (render.AGY_SUBAGENTS in text) is (harness is Harness.AGY)
    assert (render.CODEX_SUBAGENTS in text) is (harness is Harness.CODEX)


@pytest.mark.parametrize(
    ("kind", "enabled", "selection"),
    [
        (kind, enabled, selection)
        for kind in ("build", "review", "ci_fix")
        for enabled, selection in (
            (False, "go"),
            (True, "go"),
            (True, "mixed"),
            (True, "python"),
            (True, "standalone"),
        )
    ]
    + [("read", True, "go"), ("review", True, "missing-base")],
)
def test_go_evaluation_brief(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    selection: str,
    *,
    enabled: bool,
) -> None:
    # Use a local checkout so the review and CI-fix cases see a real deletion.
    checkout, clone = repository(tmp_path / "repo")
    local_mirror_fetches(monkeypatch, checkout.parent / "origin")
    module = checkout / "factory/cli"
    package = module / "internal/example"
    package.mkdir(parents=True)
    (module / "go.mod").write_text("module example\n")
    (module / "BUILD.bazel").write_text('py_test(name = "python_test")\n')
    checks = module / "go_checks"
    checks.mkdir()
    (checks / "BUILD.bazel").write_text('go_fix_test(name = "go_fix_test")\n')
    (package / "BUILD.bazel").write_text('go_test(name = "example_test")\n')
    source = (checkout if selection == "standalone" else package) / "example.go"
    source.write_text("package example\n")
    base = commit(checkout, "add Go package")
    paths = []
    if selection != "python":
        source.unlink()
        paths.append(source.relative_to(checkout).as_posix())
    if selection in {"mixed", "python"}:
        (module / "example.py").write_text("# Python change\n")
        paths.append("factory/cli/example.py")
    head = commit(checkout, "change package")
    git(checkout, "push", "origin", "main", "HEAD:refs/heads/fix")
    pinned = kind in {"read", "review"}
    attributes = {"tbhb.brief.go-sections": "true"} if enabled else {}
    if enabled and kind in {"review", "ci_fix"} and selection != "missing-base":
        attributes["tbhb.brief.go-base"] = base
    run = make_run(
        tmp_path,
        profile=kind if pinned else "build",
        commit=head if pinned else None,
        role=kind,
        expect_commit=not pinned,
        attributes=attributes,
        fetch_refs=["refs/heads/fix"] if kind == "ci_fix" else [],
        start_ref="refs/heads/fix" if kind == "ci_fix" else None,
    )
    monkeypatch.setenv("HOME", str(run.home))
    if selection == "missing-base":
        with pytest.raises(Invalid, match="Go evaluation reviews and CI fixes need"):
            worktree_checkout.create(clone, run.files.name, run.request)
        return
    worktree = worktree_checkout.create(clone, run.files.name, run.request)
    text = "## Outcome\n\nKeep this task.\n\n## Verification\n\nKeep this check.\n" + (
        f"\n{'Starting points' if selection in {'go', 'standalone'} else 'Touches'}: "
        f"{', '.join(paths)}\n"
        if kind != "read"
        else ""
    )
    host_execution.prepare_brief(run, worktree, text, preflight_only=True)
    actual, _, _ = (
        run.files.path("prompt").read_text().partition("\n\n### Design report\n")
    )
    generic = render.brief(
        text,
        profile=run.request.profile,
        harness=run.request.harness,
        start_ref=run.request.start_ref,
    )
    if not enabled or selection == "python" or kind == "read":
        assert actual == (generic.rstrip("\n") if kind == "review" else generic)
        return
    section = actual.removeprefix(generic)
    assert section.startswith("\n\n## Go ")
    if selection == "standalone":
        assert "affected module declarations" not in section
        assert re.findall(r"`(//[^`]+)`", section) == ["//:gazelle_test"]
        return
    cited_docs = re.findall(r"`([^`]+\.md)`", section)
    assert "docs/standards/go.md" in cited_docs
    assert all(
        (Path(__file__).resolve().parents[6] / doc).is_file() for doc in cited_docs
    ), cited_docs
    assert "`factory/cli/go.mod`" in section
    assert "`//:gazelle_test`" in section
    assert {
        "build": "assumptions and witness",
        "review": "assigned tier and round",
        "ci_fix": "--test_output=errors",
    }[kind] in section


@pytest.mark.parametrize(
    ("failure", "code"),
    [
        (None, 7),
        ("timeout", 124),
        ("interrupt", 143),
        ("invalid", host_execution.INVALID_EXIT),
        ("os", host_execution.OS_ERROR_EXIT),
        ("auth", 1),
    ],
)
def test_finish_orders_cleanup_auth_agent_index_and_atomic_rc(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    host_runtime: _Runtime,
    failure: str | None,
    code: int,
) -> None:
    run = make_run(tmp_path)
    prepared = dataclasses.replace(
        preparation(run),
        auth_before="example-before",
        delivery=credentials.Delivery({}, "example-key", claude_profile=None),
    )
    runtime = host_runtime(HostRuntime(run, prepared, failure))
    observed = Mock()

    def publish(*_args: object) -> None:
        # Rescue runs before the wrapper writes the end.
        observed(ended=run.files.exit_code_path().exists())

    monkeypatch.setattr(rescue, "on_fault", publish)
    assert host_execution.execute(run, "example") == code
    observed.assert_called_once_with(ended=False)
    assert run.files.path("exit_code").read_text() == f"{code}\n"
    assert run.files.path("request.json").stat().st_mode & 0o777 == 0o600
    assert "example-key" not in run.files.path("request.json").read_text()
    if failure in (None, "auth"):
        assert runtime.events == [
            "agent-started",
            "group-stopped",
            "auth",
            "agent-stopped",
        ]
        line = runfiles.latest(run.files.root)["example"]
        assert line["worktree"] == prepared.paths.worktree
        assert line["state"] == "ended"
        assert line["exit_code"] == code
        assert line["trace_id"] == str(run.traceparent).split("-")[1]
        assert line["v"] == 2
    else:
        assert not run.files.path("launched").exists()
    assert runtime.phases == (
        ["check", "workspace", "brief", "ended"]
        if failure in (None, "auth")
        else ["check", "ended"]
    )
    messages = {
        "invalid": "safe preparation error\n",
        "os": "unprinted-error-material\n",
        "auth": "codex auth write-back failed\n",
    }
    notice = "unsandboxed full access authorized_by=None\n"
    assert run.files.path("log").read_text() == notice + messages.get(failure or "", "")
    if failure in (None, "auth"):
        assert run.files.path("prompt").read_text() == render.brief(
            "example",
            profile=run.request.profile,
            harness=run.request.harness,
        )
        entries = read_jsonl(run.files.root / runfiles.INDEX)
        assert entries[0]["worktree"] == prepared.paths.worktree
        assert entries[0]["state"] == "running"
        assert entries[0]["exit_code"] is None


def test_bazel_shims_use_the_configured_tool_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bazel_run: _BazelRun
) -> None:
    run, prepared = bazel_run(tmp_path)
    which = Mock(side_effect=[None, "/bin/bazel"])
    build = Mock()
    monkeypatch.setattr(shutil, "which", which)
    monkeypatch.setattr(shims, "build", build)
    host_execution.build_shims(run, Path(prepared.paths.worktree))
    build.assert_called_once_with(Path(prepared.paths.worktree), "/bin/bazel")
    assert which.call_args.kwargs["path"].endswith(
        ":" + host_environment.tool_path(run.settings, run.host, str(run.home))
    )


def test_auth_skip_reason_is_logged_with_failure_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = make_run(tmp_path)
    prepared = preparation(run)
    monkeypatch.setattr(process_group, "prepare", constant(prepared))
    monkeypatch.setattr(host_harness, "run_harness", constant(0))
    monkeypatch.setattr(
        credentials, "auth_write_back", constant("unsafe auth skipped\n")
    )
    runfiles.atomic(Path(prepared.paths.codex_home) / "auth.json", "{}")
    assert host_execution.execute(run, "example") == 1
    assert "unsafe auth skipped" in run.files.path("log").read_text()


def test_unproven_harness_stop_keeps_rc_and_withholds_auth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = make_run(tmp_path)
    prepared = preparation(run)
    monkeypatch.setattr(process_group, "prepare", constant(prepared))
    policy = host_preflight.resolve_harness(run, prepared.paths)[0]
    monkeypatch.setattr(
        host_preflight, "resolve_harness", constant((policy, "/example/harness"))
    )
    child = Child()

    def launch(
        _spec: process_group.Launch, *, started: Callable[[Child], None]
    ) -> Child:
        started(child)
        return child

    monkeypatch.setattr(
        process_group, "stop_started", Mock(side_effect=PermissionError)
    )
    monkeypatch.setattr(process_group, "launch_owned", launch)
    monkeypatch.setattr(process_group, "record", constant(None))
    assert host_execution.execute(run, "example") == 7
    assert run.files.path("phase").read_text() == "unknown"
    assert run.files.path("exit_code").read_text() == "7\n"
    log = run.files.path("log").read_text().splitlines()
    assert log[0] == "unsandboxed full access authorized_by=None"
    assert log[1].startswith("argv: ")
    assert log[2:] == ["harness exited 7", "run group stop unproven; phase unknown"]
    assert not (run.home / ".codex" / "auth.json").exists()
