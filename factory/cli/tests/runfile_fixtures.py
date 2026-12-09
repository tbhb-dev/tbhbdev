# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Fixtures for the agent run-file protocol."""

from typing import TYPE_CHECKING

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev.agent import runfiles

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def agent_suffix_case(mocker: MockerFixture) -> None:
    """Check run-file spelling on case-insensitive filesystems too."""
    original = runfiles.RunFiles.path

    def path(files: runfiles.RunFiles, suffix: str) -> Path:
        assert suffix == suffix.lower()
        return original(files, suffix)

    mocker.patch.object(runfiles.RunFiles, "path", autospec=True, side_effect=path)
