# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Use the pinned CUE executable in review tests."""

import shutil
from pathlib import Path

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev import cue_runtime

_REVIEW_CUE = Path(shutil.which("cue") or cue_runtime.resolve())


@pytest.fixture
def review_cue(mocker: MockerFixture) -> None:
    # Bazel supplies the pinned tool on PATH in its test sandbox.
    mocker.patch.object(cue_runtime, "resolve", autospec=True, return_value=_REVIEW_CUE)
