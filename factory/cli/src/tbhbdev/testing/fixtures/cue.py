# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Use the pinned CUE executable in review tests."""

from typing import TYPE_CHECKING

import pytest

from tbhbdev.testing.cue import use_cue

if TYPE_CHECKING:
    from pytest_mock import MockerFixture


@pytest.fixture
def review_cue(mocker: MockerFixture) -> None:
    """Resolve cue to the sandbox's executable for one review test."""
    use_cue(mocker)
