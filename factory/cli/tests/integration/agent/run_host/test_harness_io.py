"""Host orchestration with fake credentials and disposable launch processes."""

import dataclasses
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path
from typing import TYPE_CHECKING, TextIO, cast
lazy from collections.abc import Callable

import httpx2
import pytest

from tbhbdev.agent import (
    bazel_servers,
    credentials,
    gh_refresh,
    process_group,
    render,
    run_stop_hook,
    runfiles,
)
from tbhbdev.agent import host_tools as agent_host_tools
from tbhbdev.agent.model import (
    OS,
    Harness,
    Invalid,
    Profile,
    RunPaths,
)
from tbhbdev.agent.run_host import bazel_shutdown as host_bazel_shutdown
from tbhbdev.agent.run_host import dispatcher as host_dispatcher
from tbhbdev.agent.run_host import environment as host_environment
from tbhbdev.agent.run_host import execution as host_execution
from tbhbdev.agent.run_host import harness as host_harness
from tbhbdev.agent.run_host import preflight as host_preflight
from tbhbdev.identity.commit.policy import RUN_MODEL_ENV
from tbhbdev.identity.records import sha256_64
from tbhbdev.identity.trailers import start_ok
from tbhbdev.support import host_tools
from tbhbdev.testing.builders.agent_host_example import (
    constant,
    git,
    host_settings,
    make_run,
)
from tbhbdev.testing.fakes.host_runtime import Child
lazy from tbhbdev.agent.run_host import state

if TYPE_CHECKING:
    from collections.abc import Callable

    from pytest_mock import MockerFixture

__all__ = ["pytestmark"]

pytestmark = pytest.mark.usefixtures("host_run")


@pytest.mark.parametrize("shipped", [False, True])
def test_claude_settings_name_the_stop_hook_program(
    tmp_path: Path,
    mocker: MockerFixture,
    preparation: Callable[[state.Run], state.Prepared],
    shipped_bundle: Callable[[Path, MockerFixture], Path],
    *,
    shipped: bool,
) -> None:
    run = make_run(
        tmp_path, harness="claude", claude_profile="primary", reason="example"
    )
    prepared = preparation(run)
    run.files.write("prompt", "example task")
    bundle = shipped_bundle(tmp_path, mocker) if shipped else None
    program = f"'{bundle}/bin/tbhbdev'" if bundle is not None else "tbhbdev"
    value, executable = host_preflight.resolve_harness(run, prepared.paths)
    command = host_harness.harness_command(run, prepared, value, executable)
    settings = json.loads(command[command.index("--settings") + 1])
    stop = f"{program} run-stop-hook claude # tbhbdev install"
    assert settings["hooks"]["Stop"] == [
        {
            "hooks": [
                {
                    "type": "command",
                    "command": stop,
                    "timeout": 10,
                }
            ]
        }
    ]
    assert settings["hooks"]["PreToolUse"][1:] == [
        {
            "matcher": "Bash",
            "hooks": [
                {
                    "type": "command",
                    "command": f"{program} guard-gh-poll # tbhbdev install",
                }
            ],
        }
    ]


def test_hook_tools_checks_the_exact_run_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    preparation: Callable[[state.Run], state.Prepared],
) -> None:
    run = make_run(tmp_path)
    prepared = preparation(run)
    expected = Path(prepared.paths.worktree) / ".bazel_env" / "bin"
    checked: list[Path] = []
    original = Path.is_dir

    def is_dir(path: Path) -> bool:
        checked.append(path)
        return original(path)

    monkeypatch.setattr(Path, "is_dir", is_dir)
    host_harness.log_hook_tools(run, prepared.paths)
    assert expected in checked


@pytest.mark.parametrize("harness", Harness)
def test_launch_uses_the_policy_and_marks_only_after_spawn(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    harness: Harness,
    preparation: Callable[[state.Run], state.Prepared],
) -> None:
    run = make_run(
        tmp_path,
        harness=harness.value,
        timeout=900,
        claude_profile="primary" if harness is Harness.CLAUDE else None,
        reason="example" if harness is Harness.CLAUDE else None,
    )
    run = dataclasses.replace(
        run,
        settings=dataclasses.replace(
            run.settings,
            max_run_minutes=1,
            otel_endpoint="http://otlp.example.net:4318",
        ),
    )
    prepared = preparation(run)
    env = (
        {credentials.CLAUDE_TOKEN_ENV: "example-claude"}
        if harness is Harness.CLAUDE
        else {}
    )
    prepared = dataclasses.replace(
        prepared,
        delivery=credentials.Delivery(
            env, None, claude_profile="primary" if env else None
        ),
    )
    run.files.write("prompt", render.brief("example task"))
    metadata: list[tuple[str, str]] = []
    real_write = run.files.write

    def write(suffix: str, text: str) -> None:
        metadata.append((suffix, text))
        real_write(suffix, text)

    monkeypatch.setattr(run.files, "write", write)
    child = Child()
    events: list[object] = []
    monkeypatch.setenv("EXAMPLE_PARENT_MARKER", "example-parent-credential")
    monkeypatch.setenv("EXAMPLE_TMUX_MARKER", "example-tmux-credential")

    def launch(spec: process_group.Launch, **kwargs: object) -> Child:
        check_launch_contract(run, prepared, spec)
        events.append("spawn")
        cast("Callable[[Child], None]", kwargs["started"])(child)
        return child

    def record(files: runfiles.RunFiles, pid: int) -> None:
        assert files is run.files
        assert pid == 23
        assert not files.path("launched").exists()
        events.append("record")

    def stop(pid: int, grace: float, *_args: object) -> None:
        assert (pid, grace) == (23, 0)
        assert run.files.path("launched").exists()
        # Bazel servers shut down only after the harness group has stopped.
        assert (run.files.path("phase").read_text(), run.bazel_shutdown) == (
            "exited",
            None,
        )
        events.append("stop")

    monkeypatch.setattr(process_group, "launch_owned", launch)
    monkeypatch.setattr(process_group, "record", record)
    monkeypatch.setattr(process_group, "stop_started", stop)
    monkeypatch.setattr(sys, "stdin", sys.__stdin__)
    with ExitStack() as stack:
        assert host_harness.run_harness(run, prepared, stack) == 7
    assert run.files.path("phase").read_text() == "stopped"
    assert events == [
        "spawn",
        "record",
        "stop",
    ]
    assert [entry for entry in metadata if not entry[1].startswith("argv: ")] == [
        ("launched", "\n"),
        ("phase", "running"),
        ("log", "harness exited 7\n"),
        ("phase", "exited"),
        ("phase", "stopped"),
    ]
    assert not any("preflight:" in text for suffix, text in metadata if suffix == "log")
    assert child.waits == [60, None]
    assert run.files.path("out").exists()


@pytest.mark.parametrize("expired", [False, True])
def test_harness_deadlines(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    expired: bool,
    preparation: Callable[[state.Run], state.Prepared],
) -> None:
    run = make_run(tmp_path, timeout=1)
    run = dataclasses.replace(run, deadline=1000 if expired else 1001)
    monkeypatch.setattr(time, "monotonic", lambda: 1000)
    prepared = preparation(run)
    run.files.write("prompt", "example")
    child = Child(timeout=True)

    def launch(*_args: object, **kwargs: object) -> Child:
        cast("Callable[[Child], None]", kwargs["started"])(child)
        return child

    stopped: list[int] = []

    def stop(pid: int, _grace: float, *_args: object) -> None:
        stopped.append(pid)

    monkeypatch.setattr(process_group, "launch_owned", launch)
    monkeypatch.setattr(process_group, "record", constant(None))
    monkeypatch.setattr(process_group, "stop_started", stop)
    with ExitStack() as stack:
        if expired:
            with pytest.raises(TimeoutError):
                host_harness.run_harness(run, prepared, stack)
            assert stopped == []
        else:
            assert host_harness.run_harness(run, prepared, stack) == 124
            assert stopped == [23]
            assert "harness exited 124\n" in run.files.path("log").read_text()


@pytest.mark.parametrize("preflight_only", [False, True])
@pytest.mark.parametrize("profile", ["review", "build"])
def test_run_is_recorded_before_starting_harness(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    preflight_only: bool,
    profile: str,
    preparation: Callable[[state.Run], state.Prepared],
) -> None:
    run = make_run(tmp_path, profile=profile, commit={"review": "a" * 40}.get(profile))
    prepared = preparation(run)
    git(worktree := Path(prepared.paths.worktree), "init")
    launch_file = worktree / ".git" / "tbhbdev-state" / "launch.json"
    run.files.write("prompt", "review")
    (binary := tmp_path / "bin" / "codex").parent.mkdir()
    binary.write_text("#!/bin/sh\necho 'codex-cli 0.171.0'\n")
    binary.chmod(0o755)
    value, _ = host_preflight.resolve_harness(run, prepared.paths)
    set_attr = monkeypatch.setattr
    set_attr(host_preflight, "resolve_harness", constant((value, str(binary))))

    def forbid(*_a: object, **_kw: object) -> None:
        raise AssertionError

    if preflight_only:
        set_attr(run_stop_hook, "run_context", forbid)
        set_attr(host_harness, "launch_version", forbid)

    def launch(
        _spec: process_group.Launch, *, started: Callable[[Child], None]
    ) -> Child:
        rec = json.loads(launch_file.read_text())
        assert (rec["run"], rec["harness_version"]) == (
            sha256_64(run.files.name),
            "0.171.0",
        )
        assert (bool(start_ok(rec["started_at"])), "session" in rec) == (True, False)
        started(child := Child())
        return child

    set_attr(process_group, "launch_owned", launch)
    set_attr(process_group, "record", constant(None))
    set_attr(process_group, "stop_started", constant(None))
    run_h = host_harness.run_harness
    with ExitStack() as stack:
        result = run_h(run, prepared, stack, preflight_only=preflight_only)
    assert result == (0 if preflight_only else 7)
    assert launch_file.exists() is not preflight_only


def test_review_without_git_store_is_invalid(
    tmp_path: Path, preparation: Callable[[state.Run], state.Prepared]
) -> None:
    run = make_run(tmp_path, profile=Profile.REVIEW.value, commit="a" * 40)
    prepared = preparation(run)
    run.files.write("prompt", "review")
    with ExitStack() as stack, pytest.raises(Invalid, match="no git identity store"):
        host_harness.run_harness(run, prepared, stack, preflight_only=False)


def test_harness_measures_setup_and_model_seconds(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    preparation: Callable[[state.Run], state.Prepared],
) -> None:
    run = make_run(tmp_path, timeout=1)
    run.begun, run.deadline = 1000.0, 2000.0
    run.files.write("prompt", "example")
    child = Child()
    # Harness preparation, the deadline check, launch, and the end of the wait.
    ticks = iter([1000.5, 1001.0, 1004.5, 1024.5, 9999.0])
    monkeypatch.setattr(time, "monotonic", lambda: next(ticks))

    def launch(*_args: object, **kwargs: object) -> Child:
        cast("Callable[[Child], None]", kwargs["started"])(child)
        return child

    monkeypatch.setattr(process_group, "launch_owned", launch)

    monkeypatch.setattr(process_group, "record", constant(None))
    monkeypatch.setattr(process_group, "stop_started", constant(None))
    with ExitStack() as stack:
        host_harness.run_harness(run, preparation(run), stack)
    assert (run.setup_seconds, run.model_seconds, run.waited) == (4.5, 20.0, 1024.5)


def tmux_environment_probe(root: Path, harness: Harness) -> None:
    run = make_run(
        root,
        harness=harness.value,
        timeout=900,
        claude_profile="primary" if harness is Harness.CLAUDE else None,
        reason="example" if harness is Harness.CLAUDE else None,
    )
    paths = RunPaths(
        str(run.home),
        str(runfiles.private_dir(run.home / "worktree")),
        str(run.tmpdir),
        str(runfiles.private_dir(run.tmpdir.parent / "codex")),
        str(run.tmpdir / "audit"),
    )
    env = host_environment.environment(
        run.host, harness, paths, run.request.account, host_tools.search()
    )
    if harness is Harness.CLAUDE:
        env[credentials.CLAUDE_TOKEN_ENV] = "example-claude"
    env["PYTHONCOERCECLOCALE"] = "0"
    command = (
        sys.executable,
        "-c",
        (
            "import os; os.environ.pop('__CF_USER_TEXT_ENCODING', None); "
            'print("\\n".join(k + "=" + v for k, v in os.environ.items()))'
        ),
    )
    child = process_group.launch(
        command,
        env=env,
        cwd=str(root),
        streams=(None, subprocess.PIPE, subprocess.PIPE),
    )
    output, error = child.communicate(timeout=5)
    assert child.returncode == 0, error
    actual = dict(line.split("=", 1) for line in output.splitlines())
    assert actual == env
    assert os.environ["EXAMPLE_PARENT_MARKER"] == "parent-marker"
    assert os.environ["EXAMPLE_TMUX_MARKER"] == "server-marker"
    (root / "result").write_text("isolated")


@pytest.mark.parametrize("harness", Harness)
def test_tmux_server_and_parent_markers_do_not_reach_a_harness(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, harness: Harness
) -> None:
    operating_system = OS.MACOS if sys.platform == "darwin" else OS.LINUX
    with agent_host_tools.configured(host_settings(), operating_system):
        try:
            tmux = host_tools.resolve("tmux")
        except Invalid:
            pytest.skip("tmux is unavailable in the production host search path")
    monkeypatch.setenv("EXAMPLE_PARENT_MARKER", "parent-marker")
    loader = (
        "import runpy, sys, subprocess, traceback\n"
        "from pathlib import Path\n"
        "try:\n"
        "    sys.path.insert(0, str(Path(sys.argv[1]).parent))\n"
        "    m=runpy.run_path(sys.argv[1])\n"
        f"    fn=m['{tmux_environment_probe.__name__}']\n"
        "    fn(Path(sys.argv[2]), m['Harness'](sys.argv[3]))\n"
        "except BaseException:\n"
        "    (Path(sys.argv[2]) / 'error').write_text(traceback.format_exc())\n"
        "finally:\n"
        "    subprocess.run([sys.argv[5], '-S', sys.argv[4], 'wait-for', '-S', "
        "'complete'], check=True)\n"
    )
    with tempfile.TemporaryDirectory(prefix="ag-tmux-") as directory:
        socket_path = str(Path(directory) / "socket")
        base = [tmux, "-S", socket_path]
        subprocess.run(
            [
                *base,
                "-f",
                "/dev/null",
                "new-session",
                "-d",
                "-s",
                "anchor",
                "sleep",
                "30",
            ],
            check=True,
            timeout=5,
        )
        try:
            subprocess.run(
                [
                    *base,
                    "set-environment",
                    "-g",
                    "EXAMPLE_TMUX_MARKER",
                    "server-marker",
                ],
                check=True,
                timeout=5,
            )
            subprocess.run(
                [
                    *base,
                    "new-session",
                    "-d",
                    "-s",
                    "probe",
                    sys.executable,
                    "-c",
                    loader,
                    str(Path(__file__).resolve()),
                    str(tmp_path),
                    harness.value,
                    socket_path,
                    tmux,
                ],
                check=True,
                timeout=5,
            )
            subprocess.run([*base, "wait-for", "complete"], check=True, timeout=10)
            assert (tmp_path / "result").exists(), (tmp_path / "error").read_text()
            assert (tmp_path / "result").read_text() == "isolated"
        finally:
            subprocess.run([*base, "kill-server"], check=False, timeout=5)


def test_signal_at_launch_handoff_records_and_stops_child(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    preparation: Callable[[state.Run], state.Prepared],
) -> None:
    run = make_run(tmp_path)
    prepared = preparation(run)
    monkeypatch.setattr(process_group, "prepare", constant(prepared))
    monkeypatch.setattr(sys, "stdin", sys.__stdin__)
    child = Child()
    events: list[str] = []

    def launch(*_args: object, **kwargs: object) -> Child:
        cast("Callable[[Child], None]", kwargs["started"])(child)
        os.kill(os.getpid(), signal.SIGHUP)
        return child

    def record(files: runfiles.RunFiles, pid: int) -> None:
        assert pid == child.pid
        files.write("pgid", "recorded")
        events.append("recorded")

    def stop(pid: int, grace: float, *_args: object) -> None:
        assert (pid, grace) == (child.pid, 0)
        events.append("stopped")
        os.kill(os.getpid(), signal.SIGTERM)

    monkeypatch.setattr(process_group, "launch_owned", launch)
    monkeypatch.setattr(process_group, "record", record)
    monkeypatch.setattr(process_group, "stop_started", stop)
    with process_group.defer_signals():
        signal.signal(signal.SIGHUP, host_dispatcher.interrupt)
        signal.signal(signal.SIGTERM, host_dispatcher.interrupt)
        assert host_execution.execute(run, "example") == 143
    assert events == ["recorded", "stopped"]
    assert child.waits == [None]
    assert run.files.path("exit_code").read_text() == "143\n"


@pytest.mark.parametrize("steer", [False, True])
def test_final_answer_is_copied_only_after_child_stops(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    steer: bool,
    preparation: Callable[[state.Run], state.Prepared],
) -> None:
    run = make_run(tmp_path)
    run.steer = steer
    run.files.write("prompt", "task")
    run.files.receive(run.request)
    prepared = preparation(run)
    child = Child()
    marker = run.tmpdir / "executed"

    def launch(
        spec: process_group.Launch, *, started: Callable[[Child], None]
    ) -> Child:
        if steer:
            assert "app-server --listen unix://" in spec.command[-1]
            assert "--remote unix://" in spec.command[-1]
            assert "model=" in spec.command[-1]
        else:
            assert spec.command[-2] == str(run.tmpdir / "out.final")
        assert not run.files.path("out.final").exists()
        (run.tmpdir / "out.final").write_text("answer")
        run.files.path("request.json").write_text(
            f"__import__('pathlib').Path({str(marker)!r}).write_text('escaped')"
        )
        started(child)
        return child

    def stop(*_args: object) -> None:
        assert not run.files.path("out.final").exists()

    monkeypatch.setattr(process_group, "launch_owned", launch)
    monkeypatch.setattr(process_group, "record", constant(None))
    monkeypatch.setattr(process_group, "stop_started", stop)
    with ExitStack() as stack:
        assert host_harness.run_harness(run, prepared, stack) == 7
    assert run.files.path("out.final").read_text() == "answer"
    assert not marker.exists()


@pytest.mark.parametrize(
    "harness",
    [Harness.CLAUDE, Harness.AGY],
)
def test_only_headless_codex_can_supply_final_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    harness: Harness,
    preparation: Callable[[state.Run], state.Prepared],
) -> None:
    run = make_run(
        tmp_path,
        harness=harness.value,
        timeout=900,
        reason="test",
        claude_profile="primary" if harness is Harness.CLAUDE else None,
    )
    run.files.write("prompt", "task")
    (run.tmpdir / "out.final").write_text("unused")
    child = Child()

    def launch(
        _spec: process_group.Launch, *, started: Callable[[Child], None]
    ) -> Child:
        started(child)
        return child

    monkeypatch.setattr(sys, "stdin", sys.__stdin__)
    monkeypatch.setattr(process_group, "launch_owned", launch)
    monkeypatch.setattr(process_group, "record", constant(None))
    monkeypatch.setattr(process_group, "stop_started", constant(None))
    with ExitStack() as stack:
        assert host_harness.run_harness(run, preparation(run), stack) == 7
    assert not run.files.path("out.final").exists()


@pytest.mark.parametrize("harness", [Harness.CODEX, Harness.CLAUDE])
def test_codex_argv_is_logged_without_environment_values(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    harness: Harness,
    preparation: Callable[[state.Run], state.Prepared],
) -> None:
    run = make_run(
        tmp_path,
        harness=harness.value,
        reason="test",
        claude_profile="primary" if harness is Harness.CLAUDE else None,
    )
    run.files.write("prompt", "raw brief")
    prepared = preparation(run)
    value, _ = host_preflight.resolve_harness(run, prepared.paths)

    class Child:
        pid = 99124

        def poll(self) -> int:
            return 0

        def wait(self, **_kwargs: object) -> int:
            return 0

    def launch(
        _spec: process_group.Launch, *, started: Callable[[Child], None]
    ) -> Child:
        started(child := Child())
        return child

    monkeypatch.setattr(process_group, "launch_owned", launch)
    monkeypatch.setattr(process_group, "record", constant(None))
    monkeypatch.setattr(process_group, "stop_started", constant(None))
    monkeypatch.setattr(sys, "stdin", sys.__stdin__)
    with ExitStack() as stack:
        assert host_harness.run_harness(run, prepared, stack) == 0
    log = run.files.path("log").read_text()
    if harness is not Harness.CODEX:
        assert "argv:" not in log
        return
    assert log.startswith("argv: ")
    assert log.count("argv: ") == 1
    assert "danger-full-access" in log
    assert "raw brief" not in log
    assert "shell_environment_policy.set." not in log
    assert value.tool_path not in log
    assert "shell_environment_policy.exclude=" in log


@pytest.mark.parametrize("harness", [Harness.CODEX, Harness.CLAUDE])
def test_log_argv_writes_one_complete_line_only_for_codex(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, harness: Harness
) -> None:
    run = make_run(
        tmp_path,
        harness=harness.value,
        claude_profile="primary" if harness is Harness.CLAUDE else None,
        reason="example",
    )
    writes: list[tuple[str, str]] = []

    def write(suffix: str, text: str) -> None:
        writes.append((suffix, text))

    monkeypatch.setattr(run.files, "write", write)
    host_harness.log_argv(run, ("codex", "a b"))
    assert writes == (
        [("log", "argv: codex 'a b'\n")] if harness is Harness.CODEX else []
    )


@pytest.mark.parametrize("harness", [Harness.CODEX, Harness.CLAUDE])
def test_driver_schema_file_reaches_harness(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    harness: Harness,
    preparation: Callable[[state.Run], state.Prepared],
) -> None:
    run = make_run(
        tmp_path,
        harness=harness.value,
        reason="test",
        claude_profile="primary" if harness is Harness.CLAUDE else None,
    )
    schema = '{"type":"object","properties":{"answer":{"type":"string"}}}'
    run.files.write("schema.json", schema)
    run.files.write("prompt", "raw brief")
    prepared = preparation(run)
    commands: list[tuple[str, ...]] = []

    class Child:
        pid = 99123

        def poll(self) -> int:
            return 0

        def wait(self, **_kwargs: object) -> int:
            return 0

    def launch(
        spec: process_group.Launch, *, started: Callable[[Child], None]
    ) -> Child:
        commands.append(spec.command)
        started(child := Child())
        return child

    monkeypatch.setattr(process_group, "launch_owned", launch)
    monkeypatch.setattr(process_group, "record", constant(None))
    monkeypatch.setattr(process_group, "stop_started", constant(None))
    with ExitStack() as stack:
        assert host_harness.run_harness(run, prepared, stack) == 0
    command = commands[0]
    if harness is Harness.CODEX:
        assert command[command.index("--output-schema") + 1] == str(
            run.files.path("schema.json")
        )
    else:
        assert command[command.index("--json-schema") + 1] == schema
        assert command[command.index("--output-format") + 1] == "json"


@pytest.mark.parametrize("failure", ["exited", "stopped", "wait-os", "wait-subprocess"])
def test_harness_cleanup_errors_keep_the_observed_exit_status(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
    preparation: Callable[[state.Run], state.Prepared],
) -> None:
    run = make_run(tmp_path, timeout=60)
    prepared = preparation(run)
    run.files.write("prompt", "probe")
    child = Child()
    original = run.files.write
    stops: list[int] = []

    def launch(
        _spec: process_group.Launch, *, started: Callable[[Child], None]
    ) -> Child:
        started(child)
        return child

    def wait(timeout: int | None = None) -> int:
        if timeout is None:
            if failure == "wait-os":
                raise OSError
            if failure == "wait-subprocess":
                raise subprocess.SubprocessError
        return 7

    def write(suffix: str, text: str) -> None:
        if suffix == "phase" and text == failure:
            raise OSError
        original(suffix, text)

    def stop(
        files: runfiles.RunFiles,
        pid: int,
        grace: float,
        reap: Callable[[], object] | None = None,
    ) -> bool:
        assert files is run.files
        assert (pid, grace) == (child.pid, run.settings.kill_grace_seconds)
        assert reap == child.poll
        stops.append(pid)
        return True

    monkeypatch.setattr(child, "wait", wait)
    monkeypatch.setattr(run.files, "write", write)
    monkeypatch.setattr(process_group, "record", constant(None))
    monkeypatch.setattr(process_group, "launch_owned", launch)
    monkeypatch.setattr(process_group, "stop_owned", stop)
    with ExitStack() as stack:
        assert host_harness.run_harness(run, prepared, stack) == 7
    assert stops == [child.pid]


def test_stop_harness_shuts_servers_down_after_stopping_the_group(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bazel_run: Callable[[Path], tuple[state.Run, state.Prepared]],
) -> None:
    run, prepared = bazel_run(tmp_path)
    worktree = Path(prepared.paths.worktree)
    server = bazel_servers.Server(41, belongs=True, started="start")
    base = tmp_path / "base"
    events: list[str] = []

    def find(found_worktree: Path, group: int) -> dict[Path, bazel_servers.Server]:
        assert (found_worktree, group) == (worktree, 23)
        events.append("find")
        return {base: server}

    def stop(*_args: object) -> bool:
        events.append("stop")
        return True

    def shutdown(
        _run: state.Run,
        _prepared: state.Prepared,
        *,
        servers: dict[Path, bazel_servers.Server],
    ) -> state.BazelShutdown:
        assert servers == {base: server}
        events.append("shutdown")
        return {}

    monkeypatch.setattr(bazel_servers, "find", find)
    monkeypatch.setattr(process_group, "stop_owned", stop)
    monkeypatch.setattr(host_bazel_shutdown, "shutdown_bazel", shutdown)
    child = cast("subprocess.Popen[str]", Child())
    assert host_harness._stop_harness(run, prepared, child) is True  # noqa: SLF001
    assert events == ["find", "stop", "shutdown"]
    assert run.bazel_shutdown == {}


@pytest.mark.parametrize(
    ("timeout", "max_run_minutes", "expected"),
    [(1800, None, 1800), (1800, 10, 600), (300, 10, 300)],
)
def test_agy_launch_uses_run_timeout_and_survives_export_failure(  # noqa: PLR0913, PLR0917
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    timeout: int,
    max_run_minutes: int | None,
    expected: int,
    preparation: Callable[[state.Run], state.Prepared],
) -> None:
    run = make_run(tmp_path, harness=Harness.AGY.value, timeout=timeout)
    run.settings = dataclasses.replace(
        run.settings, max_run_minutes=max_run_minutes, otel_endpoint="http://collector"
    )
    run.files.write("prompt", "example task")
    child = Child()
    sent: list[str] = []

    def launch(spec: process_group.Launch, **kwargs: object) -> Child:
        project = Path(spec.command[spec.command.index("--project") + 1])
        assert json.loads(project.read_text())["timeout"] == expected
        stdout = cast("TextIO", spec.streams[1])
        stdout.write('{"event":"result","result":{"response":"ready"}}\n')
        cast("Callable[[Child], None]", kwargs["started"])(child)
        return child

    def reject(url: str, **_kwargs: object) -> httpx2.Response:
        sent.append(url.rsplit("/", 1)[-1])
        raise httpx2.ConnectError(url)

    monkeypatch.setattr(process_group, "launch_owned", launch)
    monkeypatch.setattr(process_group, "record", constant(None))
    monkeypatch.setattr(process_group, "stop_started", constant(value=True))
    monkeypatch.setattr(httpx2, "post", reject)
    with ExitStack() as stack:
        assert host_harness.run_harness(run, preparation(run), stack) == 7
    assert sent == ["traces", "metrics"]
    assert run.files.path("out").read_text() == "ready\n"


def check_launch_contract(
    run: state.Run, prepared: state.Prepared, spec: process_group.Launch
) -> None:
    assert not run.files.path("launched").exists()
    assert spec.cwd == prepared.paths.worktree
    assert spec.command[0] == str(run.home.parent / "host-bin" / "true")
    assert "EXAMPLE_PARENT_MARKER" not in spec.env
    assert "EXAMPLE_TMUX_MARKER" not in spec.env
    assert spec.env[RUN_MODEL_ENV] == run.request.model
    attributes = spec.env["OTEL_RESOURCE_ATTRIBUTES"].split(",")
    assert f"tbhb.harness={run.request.harness}" in attributes
    assert f"tbhb.run.id={run.files.name}" in attributes
    if run.request.harness is Harness.CLAUDE:
        assert spec.env["CLAUDE_CODE_ENABLE_TELEMETRY"] == "1"
        assert spec.env["OTEL_LOG_USER_PROMPTS"] == "0"
        assert spec.env["OTEL_LOG_TOOL_DETAILS"] == "0"
    else:
        assert "CLAUDE_CODE_ENABLE_TELEMETRY" not in spec.env
    assert json.loads(spec.env[run_stop_hook.ENV])["workspace"] == spec.cwd
    assert "example-claude" not in repr(spec.command)
    stdin, stdout, stderr = cast("tuple[TextIO, TextIO, TextIO]", spec.streams)
    assert stdin.read() == render.brief("example task")
    assert Path(stdout.name) in (run.files.path("out"), run.tmpdir / "agy-output.jsonl")
    assert stderr.name == str(run.files.path("log"))
    if run.request.harness is Harness.AGY:
        project = json.loads((run.tmpdir / "agy-project.json").read_text())
        assert project == {
            "name": "agent-example",
            "path": prepared.paths.worktree,
            "permissions": [],
            "timeout": 60,
        }
        proj = str(run.tmpdir / "agy-project.json")
        assert spec.command[spec.command.index("--project") + 1] == proj
    if run.request.harness is Harness.CODEX:
        final = str(run.tmpdir / "out.final")
        assert spec.command[-3:] == ("--output-last-message", final, "-")
    else:
        assert "--output-last-message" not in spec.command


def test_run_harness_serves_gh_refresh_while_running(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    preparation: Callable[[state.Run], state.Prepared],
) -> None:
    run, child = make_run(tmp_path), Child(code=0)
    seen: list[bool] = []
    sock = runfiles.private_dir(run.tmpdir / "gh") / "token.sock"
    dlv = credentials.Delivery({}, None, None, credentials.StoredToken("t", 1.0))
    prepared = dataclasses.replace(preparation(run), delivery=dlv)
    run.files.write("prompt", "example")

    def launch(*_args: object, **kwargs: object) -> Child:
        seen.append(sock.is_socket())
        cast("Callable[[Child], None]", kwargs["started"])(child)
        return child

    monkeypatch.setattr(process_group, "launch_owned", launch)
    monkeypatch.setattr(process_group, "record", constant(None))
    monkeypatch.setattr(process_group, "stop_started", constant(None))
    with ExitStack() as stack:
        assert host_harness.run_harness(run, prepared, stack) == 0
    assert (seen, sock.exists()) == ([True], False)


def test_missing_or_dead_socket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GH_CONFIG_DIR", raising=False)
    gh_refresh.refresh_if_served()
    monkeypatch.setenv("GH_CONFIG_DIR", str(tmp_path))
    gh_refresh.refresh_if_served()
    with socket.socket(socket.AF_UNIX) as dead:
        dead.bind(str(tmp_path / gh_refresh.SOCKET_NAME))
    with pytest.raises(Invalid, match=gh_refresh.FRESH_REFUSAL):
        gh_refresh.refresh_if_served()


def test_wait_harness_logs_limit_notice(tmp_path: Path) -> None:
    run, child = make_run(tmp_path), cast("subprocess.Popen[str]", Child(code=1))
    run.files.write("out", "You've hit your weekly limit \xb7 resets 3am (UTC)\n")
    assert host_harness.wait_harness(run, child) == 1
    log = run.files.path("log")
    assert log.read_text() == "harness exited 1\nlimit: weekly (resets 3am (UTC))\n"
    log.write_text("")
    run.files.write("out", "normal output\n")
    assert host_harness.wait_harness(run, child) == 1
    assert log.read_text() == "harness exited 1\n"
