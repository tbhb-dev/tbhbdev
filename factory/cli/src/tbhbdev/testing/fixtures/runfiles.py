# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Run-file protocol helpers shared across agent tests."""

from typing import TYPE_CHECKING

from tbhbdev.agent import runfiles

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture


def patch_runfile_suffix_case(mocker: MockerFixture) -> None:
    """Check run-file spelling on case-insensitive filesystems too."""
    original = runfiles.RunFiles.path

    def path(files: runfiles.RunFiles, suffix: str) -> Path:
        assert suffix == suffix.lower()
        return original(files, suffix)

    mocker.patch.object(runfiles.RunFiles, "path", autospec=True, side_effect=path)
