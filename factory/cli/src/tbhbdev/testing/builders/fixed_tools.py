"""The fixture that fixes the installed tools for argv tests."""

import pytest

from tbhbdev.testing.builders.agent import trusted_executables


@pytest.fixture
def fixed_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    trusted_executables(monkeypatch)
