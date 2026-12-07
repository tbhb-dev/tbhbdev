"""Exercise token refresh with absent and unresponsive servers."""

import socket
from typing import TYPE_CHECKING

import pytest

from tbhbdev.support import gh_refresh
from tbhbdev.support.model import Invalid

if TYPE_CHECKING:
    from pathlib import Path


def test_missing_or_dead_socket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GH_CONFIG_DIR", raising=False)
    gh_refresh.refresh_if_served()
    monkeypatch.setenv("GH_CONFIG_DIR", str(tmp_path))
    gh_refresh.refresh_if_served()
    with socket.socket(socket.AF_UNIX) as dead:
        dead.bind(str(tmp_path / gh_refresh.SOCKET_NAME))
    with pytest.raises(Invalid, match=gh_refresh.FRESH_REFUSAL):
        gh_refresh.refresh_if_served()
