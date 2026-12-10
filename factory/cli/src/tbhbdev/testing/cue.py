"""Give pull request tests the sandbox's cue, not the pinned install."""

import shutil
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tbhbdev import cue_runtime

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

# Bazel supplies the pinned tool on PATH in its test sandbox.
CUE = Path(shutil.which("cue") or cue_runtime.resolve())


def use_cue(mocker: MockerFixture) -> None:
    """Resolve cue to the sandbox's executable, once per test."""
    if hasattr(cue_runtime.resolve, "assert_called"):
        return
    mocker.patch.object(cue_runtime, "resolve", autospec=True, return_value=CUE)


@pytest.fixture
def pr_cue(mocker: MockerFixture) -> None:
    """Resolve cue to the sandbox's executable for one test."""
    use_cue(mocker)
