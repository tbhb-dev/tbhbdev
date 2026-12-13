# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Loopback HTTP test doubles for the ops o11y admin transport."""

import io
from unittest.mock import Mock

import pytest


def connection(monkeypatch: pytest.MonkeyPatch, response: io.BytesIO) -> Mock:
    """Stub `LocalAdminHttp`'s `HTTPConnection` to return `response`."""
    instance = Mock()
    instance.getresponse.return_value = response
    constructor = Mock(return_value=instance)
    monkeypatch.setattr("tbhbops_cli.o11y.http.HTTPConnection", constructor)
    return constructor


class Response(io.BytesIO):
    """Minimal HTTPResponse double backed by an in-memory buffer."""

    status = 201
    length: int | None = None
