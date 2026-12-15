"""Host orchestration with fake credentials and disposable launch processes."""

import dataclasses
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent import credentials, runfiles
from tbhbdev.agent.model import Harness
from tbhbdev.agent.run_host.auth import finish_auth
from tbhbdev.agent.run_host.state import Prepared
from tbhbdev.testing.fixtures.host_fixtures import (
    fake_host_bin,
    fake_secrets,
    host_run,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from contextlib import AbstractContextManager

    from pytest_mock import MockerFixture

    from tbhbdev.agent.model import RunPaths
    from tbhbdev.agent.run_host.state import Run

__all__ = [
    "agent_suffix_case",
    "codex_auth",
    "fake_host_bin",
    "fake_secrets",
    "host_run",
]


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
