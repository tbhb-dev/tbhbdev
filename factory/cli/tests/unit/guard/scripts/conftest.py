# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Temporary home and repository markers for script guard tests."""

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pytest_mock import MockerFixture, MockType


@pytest.fixture(autouse=True)
def is_dir(tmp_path: Path, mocker: MockerFixture) -> MockType:
    """`Path.is_dir` hides repository markers outside the test's temporary tree.

    The temporary directory can itself sit under a repository or a harness
    marker. Neither belongs to the HOME and repositories the test constructs.
    """
    real = Path.is_dir

    def directory(path: Path) -> bool:
        if path.name == ".git" and not path.is_relative_to(tmp_path):
            return False
        return real(path)

    return mocker.patch.object(Path, "is_dir", autospec=True, side_effect=directory)


@pytest.fixture(autouse=True)
def is_file(tmp_path: Path, mocker: MockerFixture) -> MockType:
    """`Path.is_file` hides repository markers outside the test's temporary tree."""
    real = Path.is_file

    def file(path: Path) -> bool:
        if path.name == ".git" and not path.is_relative_to(tmp_path):
            return False
        return real(path)

    return mocker.patch.object(Path, "is_file", autospec=True, side_effect=file)


@pytest.fixture
def home(tmp_path: Path) -> Path:
    path = tmp_path / "home"
    (path / "work").mkdir(parents=True)
    return path


@pytest.fixture
def libexec(home: Path) -> Path:
    path = home / ".local" / "libexec" / "tbhb"
    path.mkdir(parents=True)
    return path
