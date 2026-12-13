"""Host orchestration with fake credentials and disposable launch processes."""

from typing import TYPE_CHECKING

import pytest
from host_fixtures import (
    fake_host_bin,
    fake_secrets,
    host_run,
)

from tbhbdev.agent import runfiles

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture

__all__ = [
    "agent_suffix_case",
    "fake_host_bin",
    "fake_secrets",
    "host_run",
]


@pytest.fixture
def agent_suffix_case(mocker: MockerFixture) -> None:
    """Check run-file spelling on case-insensitive filesystems too."""
    original = runfiles.RunFiles.path

    def path(files: runfiles.RunFiles, suffix: str) -> Path:
        assert suffix == suffix.lower()
        return original(files, suffix)

    mocker.patch.object(runfiles.RunFiles, "path", autospec=True, side_effect=path)
