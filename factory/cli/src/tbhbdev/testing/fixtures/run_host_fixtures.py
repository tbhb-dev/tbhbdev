"""Host orchestration with fake credentials and disposable launch processes."""

import dataclasses
import getpass
import hashlib
import os
import subprocess
from contextlib import ExitStack
from pathlib import Path
from typing import TYPE_CHECKING
lazy from collections.abc import Callable

import pytest

from tbhbdev.agent import credentials, process_group, push, runfiles
from tbhbdev.agent.bundle import home
from tbhbdev.agent.model import (
    Invalid,
    RunPaths,
)
from tbhbdev.agent.run_host import auth as host_auth
from tbhbdev.agent.run_host import bazel_cache as host_bazel_cache
from tbhbdev.agent.run_host import bazel_shutdown as host_bazel_shutdown
from tbhbdev.agent.run_host import harness as host_harness
from tbhbdev.agent.run_host import state
from tbhbdev.support import host_tools
from tbhbdev.testing.builders.agent_host_example import make_run

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

HOST_FIXTURES = pytest.mark.usefixtures("host_run")


def shipped_bundle(tmp_path: Path, mocker: MockerFixture) -> Path:
    bundle = tmp_path / "state with spaces/agent-runs/n.cli"
    module_path = str(bundle / "lib/tbhbdev/__init__.py")
    mocker.patch.object(home, "module_file", autospec=True, return_value=module_path)
    return bundle


def preparation(run: state.Run) -> state.Prepared:
    paths = RunPaths(
        str(run.home),
        str(runfiles.private_dir(run.home / "worktree")),
        str(run.tmpdir),
        str(runfiles.private_dir(run.tmpdir.parent / "codex")),
        str(run.tmpdir / "audit"),
    )
    return state.Prepared(
        paths,
        credentials.Delivery({}, None, claude_profile=None),
        None,
    )


class Child:
    pid = 23

    def __init__(self, code: int = 7, *, timeout: bool = False) -> None:
        self.code = code
        self.timeout = timeout
        self.waits: list[int | None] = []

    def poll(self) -> int:
        return self.code

    def wait(self, timeout: int | None = None) -> int:
        self.waits.append(timeout)
        if self.timeout and len(self.waits) == 1:
            assert timeout is not None
            command = "example-harness"
            raise subprocess.TimeoutExpired(command, timeout)
        return self.code


def bazel_run(tmp_path: Path) -> tuple[state.Run, state.Prepared]:
    run = make_run(tmp_path)
    prepared = preparation(run)
    bases = host_bazel_cache.bazel_bases(run.home, prepared.paths.worktree)
    return run, dataclasses.replace(prepared, bases=bases)


def make_base(prepared: state.Prepared) -> Path:
    base = prepared.bases[0]
    base.mkdir(parents=True)
    return base


def stop_and_clean(run: state.Run, prepared: state.Prepared) -> dict[str, int]:
    return host_bazel_cache.cleanup_bazel(
        run, prepared, host_bazel_shutdown.shutdown_bazel(run, prepared)
    )


def bazel_base(run: state.Run, worktree: Path) -> Path:
    name = hashlib.md5(
        os.path.realpath(worktree).encode(), usedforsecurity=False
    ).hexdigest()
    return run.home / ".cache/bazel" / f"_bazel_{getpass.getuser()}" / name


class HostRuntime:
    def __init__(
        self, run: state.Run, prepared: state.Prepared, failure: str | None
    ) -> None:
        self.run, self.prepared, self.failure = run, prepared, failure
        self.events: list[str] = []
        self.phases: list[str] = []
        self.agent = Child()
        self.write_file = run.files.write

    def prepare(
        self,
        operation: Callable[[], object],
        files: runfiles.RunFiles,
        deadline: float,
        grace: float,
    ) -> state.Prepared:
        assert callable(operation)
        assert files is self.run.files
        assert deadline == self.run.deadline
        assert grace == self.run.settings.kill_grace_seconds
        if self.failure == "timeout":
            raise TimeoutError
        if self.failure == "interrupt":
            raise state.RunInterruptedError
        if self.failure == "invalid":
            message = "safe preparation error"
            raise Invalid(message)
        if self.failure == "os":
            message = "unprinted-error-material"
            raise OSError(message)
        return self.prepared

    def harness(
        self,
        run: state.Run,
        prepared: state.Prepared,
        stack: ExitStack,
        *,
        preflight_only: bool = False,
    ) -> int:
        del preflight_only
        assert run is self.run
        assert prepared is self.prepared
        assert isinstance(stack, ExitStack)
        self.events.append("group-stopped")
        return 7

    def sign(self, key: str, temp_dir: Path, deadline: float) -> Child:
        assert key == "example-key"
        assert temp_dir == self.run.tmpdir
        assert deadline == self.run.deadline
        self.events.append("agent-started")
        return self.agent

    def write_back(self, source: Path, destination: Path, before: str | None) -> None:
        assert source == self.run.home / ".codex" / "auth.json"
        assert destination == Path(self.prepared.paths.codex_home) / "auth.json"
        assert before == "example-before"
        self.events.append("auth")
        if self.failure == "auth":
            raise OSError

    def stop(self, agent: Child) -> None:
        assert agent is self.agent
        self.events.append("agent-stopped")

    def write(self, suffix: str, text: str) -> None:
        if suffix == "phase":
            self.phases.append(text)
        if suffix == "rc":
            assert self.phases[-1] == "ended"
            entry = runfiles.latest(self.run.files.root).get("example")
            assert entry is None or entry["rc"] is None
        self.write_file(suffix, text)

    def patch(self, mocker: MockerFixture) -> None:
        mocker.patch.object(process_group, "prepare", autospec=False, new=self.prepare)
        mocker.patch.object(
            host_harness, "run_harness", autospec=False, new=self.harness
        )
        mocker.patch.object(credentials, "signing_agent", autospec=False, new=self.sign)
        mocker.patch.object(
            credentials, "auth_write_back", autospec=False, new=self.write_back
        )
        mocker.patch.object(host_auth, "stop_agent", autospec=False, new=self.stop)
        mocker.patch.object(self.run.files, "write", autospec=False, new=self.write)


def harness_without_push(
    run: state.Run,
    prepared: state.Prepared,
    stack: ExitStack,
    harness: Callable[[state.Run, state.Prepared, ExitStack], int],
) -> int:
    return harness(run, prepared, stack)


RESOLVE = host_tools.resolve


PUSH_RUN = push.run
