"""Host orchestration with fake credentials and disposable launch processes."""

import dataclasses
import getpass
import hashlib
import os
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tbhbdev import secrets
from tbhbdev.agent import (
    admission,
    bazel_servers,
    credentials,
    process_group,
    push,
    runfiles,
)
from tbhbdev.agent.bundle import home
from tbhbdev.agent.model import Harness, Invalid, RunPaths
from tbhbdev.agent.run_host import auth as host_auth
from tbhbdev.agent.run_host import bazel_cache as host_bazel_cache
from tbhbdev.agent.run_host import harness as host_harness
from tbhbdev.agent.run_host import state, sweep_first
from tbhbdev.agent.run_host.auth import finish_auth
from tbhbdev.agent.run_host.state import Prepared
from tbhbdev.support import host_tools
from tbhbdev.testing.builders.agent_host_example import (
    isolate_host_git,
    make_run,
)
from tbhbdev.testing.builders.credential_values import VALUES
from tbhbdev.testing.fakes.child import Child

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from contextlib import AbstractContextManager

    from pytest_mock import MockerFixture

    from tbhbdev.agent.run_host.state import Run

__all__ = [
    "agent_suffix_case",
    "bazel_base_path",
    "codex_auth",
    "fake_host_bin",
    "fake_secrets",
    "host_run",
    "make_bazel_base",
    "make_bazel_run",
    "make_host_runtime",
    "make_shipped_bundle",
    "preparation",
]


def _harness_without_push(
    run: Run,
    prepared: Prepared,
    stack: ExitStack,
    harness: Callable[[Run, Prepared, ExitStack], int],
) -> int:
    return harness(run, prepared, stack)


@pytest.fixture(params=["regular", "symlinked"])
def fake_host_bin(tmp_path: Path, request: pytest.FixtureRequest) -> Path:
    directory = tmp_path / "host-bin"
    directory.mkdir()
    binary = directory / "multicall"
    binary.write_bytes(b"binary")
    binary.chmod(0o755)
    for name in ("true", "env"):
        path = directory / name
        if request.param == "symlinked":
            path.symlink_to(binary.name)
        else:
            path.write_bytes(b"binary")
            path.chmod(0o755)
    return directory


@pytest.fixture
def fake_secrets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    fake_host_bin: Path,
) -> None:
    def read(ref: str, *, resolve: object = None) -> str:
        del resolve
        return VALUES[ref]

    def no_sweep(_run: object) -> None:
        return None

    def installation(
        _references: object,
        _repository: str,
        _permissions: dict[str, str] | None = None,
    ) -> str:
        return "example-installation-credential"

    operator_home = runfiles.private_dir(tmp_path / "operator-home")
    gitleaks = operator_home / ".local" / "bin" / "gitleaks"
    gitleaks.parent.mkdir(parents=True, exist_ok=True)
    gitleaks.write_bytes(b"binary")
    gitleaks.chmod(0o755)
    monkeypatch.setenv("HOME", str(operator_home))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    for name in ("CACHE", "DATA"):
        monkeypatch.setenv(f"XDG_{name}_HOME", str(tmp_path / name.lower()))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "runtime"))
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    isolate_host_git(tmp_path, monkeypatch)
    mocker.patch.object(admission, "ROOT", autospec=False, new=tmp_path / "admission")
    # A launch must never start a real sweep here; test_sweep_first_io restores it.
    mocker.patch.object(sweep_first, "run_sweep", autospec=False, new=no_sweep)
    mocker.patch.object(secrets, "read", autospec=False, new=read)
    mocker.patch.object(
        credentials, "installation_token", autospec=False, new=installation
    )

    real_resolve = host_tools.resolve

    def resolve(
        name: str, path: str | None = None, *, follow_symlinks: bool = True
    ) -> str:
        if follow_symlinks and name not in (
            "codex",
            "claude",
            "agy",
            "agy-agent",
            "prek",
        ):
            return real_resolve(name, path)
        if Path(name).is_absolute():
            return str(Path(name).resolve() if follow_symlinks else Path(name))
        return str(fake_host_bin / ("env" if name == "env" else "true"))

    binary = fake_host_bin / "codex"
    binary.write_bytes(b"binary")
    binary.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake_host_bin}:{os.environ['PATH']}")
    mocker.patch.object(host_tools, "resolve", autospec=False, new=resolve)


@pytest.fixture
def host_run(
    mocker: MockerFixture, fake_secrets: None, agent_suffix_case: None
) -> None:
    """Isolate host commands and check portable run-file spelling."""
    del fake_secrets, agent_suffix_case

    def no_servers(_uid: int) -> str:
        return ""

    mocker.patch.object(bazel_servers, "listing", autospec=False, new=no_servers)
    original_copy = runfiles.copy_final

    def copy(source: Path, destination: Path) -> None:
        assert source.name == "out.final"
        assert destination.name.endswith(".out.final")
        original_copy(source, destination)

    mocker.patch.object(runfiles, "copy_final", autospec=False, new=copy)
    mocker.patch.object(push, "run", autospec=False, new=_harness_without_push)


@pytest.fixture
def codex_auth() -> Callable[
    [Run, RunPaths, Path, Path], AbstractContextManager[RunPaths]
]:
    """Copy Codex auth into a private directory and write back refreshes on exit."""

    @contextmanager
    def open_auth(
        run: Run, paths: RunPaths, account_home: Path, root: Path
    ) -> Generator[RunPaths]:
        assert run.request.harness is Harness.CODEX
        directory = Path(paths.codex_home)
        assert directory.resolve().is_relative_to(root.resolve())
        runfiles.private_dir(directory)
        before = None
        try:
            before = credentials.auth_copy(
                account_home / ".codex" / "auth.json", directory / "auth.json"
            )
            yield paths
        finally:
            prepared = Prepared(
                paths,
                credentials.Delivery({}, None, claude_profile=None),
                before,
            )
            reason = finish_auth(dataclasses.replace(run, home=account_home), prepared)
            assert reason is None, reason
            assert not list(root.rglob("auth.json"))

    return open_auth


@pytest.fixture
def agent_suffix_case(mocker: MockerFixture) -> None:
    """Check run-file spelling on case-insensitive filesystems too."""
    original = runfiles.RunFiles.path

    def path(files: runfiles.RunFiles, suffix: str) -> Path:
        assert suffix == suffix.lower()
        return original(files, suffix)

    mocker.patch.object(runfiles.RunFiles, "path", autospec=True, side_effect=path)


def _shipped_bundle(tmp_path: Path, mocker: MockerFixture) -> Path:
    bundle = tmp_path / "state with spaces/agent-runs/n.cli"
    target = str(bundle / "lib/tbhbdev/__init__.py")
    mocker.patch.object(home, "module_file", autospec=True, return_value=target)
    return bundle


def _preparation(run: Run) -> Prepared:
    paths = RunPaths(
        str(run.home),
        str(runfiles.private_dir(run.home / "worktree")),
        str(run.tmpdir),
        str(runfiles.private_dir(run.tmpdir.parent / "codex")),
        str(run.tmpdir / "audit"),
    )
    return Prepared(paths, credentials.Delivery({}, None, claude_profile=None), None)


def _bazel_run(tmp_path: Path) -> tuple[state.Run, state.Prepared]:
    run = make_run(tmp_path)
    prepared = _preparation(run)
    bases = host_bazel_cache.bazel_bases(run.home, prepared.paths.worktree)
    return run, dataclasses.replace(prepared, bases=bases)


def _make_base(prepared: state.Prepared) -> Path:
    base = prepared.bases[0]
    base.mkdir(parents=True)
    return base


def _bazel_base(run: state.Run, worktree: Path) -> Path:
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
        self, run: state.Run, prepared: state.Prepared, stack: ExitStack
    ) -> int:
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
        mocker.patch.object(
            process_group, "prepare", autospec=True, side_effect=self.prepare
        )
        mocker.patch.object(
            host_harness, "run_harness", autospec=True, side_effect=self.harness
        )
        mocker.patch.object(
            credentials, "signing_agent", autospec=True, side_effect=self.sign
        )
        mocker.patch.object(
            credentials, "auth_write_back", autospec=True, side_effect=self.write_back
        )
        mocker.patch.object(
            host_auth, "stop_agent", autospec=True, side_effect=self.stop
        )
        mocker.patch.object(
            self.run.files, "write", autospec=True, side_effect=self.write
        )


@pytest.fixture
def make_shipped_bundle(tmp_path: Path, mocker: MockerFixture) -> Callable[[], Path]:
    return lambda: _shipped_bundle(tmp_path, mocker)


@pytest.fixture
def make_bazel_run() -> Callable[[Path], tuple[Run, Prepared]]:
    return _bazel_run


@pytest.fixture
def make_bazel_base() -> Callable[[Prepared], Path]:
    return _make_base


@pytest.fixture
def bazel_base_path() -> Callable[[Run, Path], Path]:
    return _bazel_base


@pytest.fixture
def preparation() -> Callable[[Run], Prepared]:
    return _preparation


@pytest.fixture
def make_host_runtime(
    mocker: MockerFixture,
) -> Callable[[Run, Prepared, str | None], HostRuntime]:
    def create(run: Run, prepared: Prepared, failure: str | None) -> HostRuntime:
        runtime = HostRuntime(run, prepared, failure)
        runtime.patch(mocker)
        return runtime

    return create
