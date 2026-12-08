# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for bounded SSH execution without a remote connection."""

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from tbhbdev.support import ssh


@pytest.fixture(autouse=True)
def fixed_ssh(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ssh, "executable", Mock(return_value="/usr/bin/ssh"))


@pytest.mark.parametrize("exit_code", [0, 9])
def test_execute_forwards_stdin_and_preserves_result(
    monkeypatch: pytest.MonkeyPatch, exit_code: int
) -> None:
    streams = (b"out", b"err")
    process = Mock(
        returncode=exit_code,
        communicate=AsyncMock(return_value=streams),
    )
    spawn = AsyncMock(return_value=process)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)

    args = ("ssh", "example-linux")
    assert asyncio.run(ssh.execute(args, b"input")) == (exit_code, *streams)
    pipe = asyncio.subprocess.PIPE
    spawn.assert_awaited_once_with(*args, stdin=pipe, stdout=pipe, stderr=pipe)
    process.communicate.assert_awaited_once_with(b"input")


@pytest.mark.usefixtures("isolated_home")
def test_probe_preserves_nonzero_status_and_uses_default_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = (7, b"out\n", b"err\n")
    execute = AsyncMock(return_value=result)
    wait_for = Mock(wraps=asyncio.wait_for)
    monkeypatch.setattr(ssh, "execute", execute)
    monkeypatch.setattr(asyncio, "wait_for", wait_for)

    assert (
        ssh.probe("example-linux", "echo hi", account="agent", login_shell="bash")
        == result
    )
    args = ssh.ssh_argv(
        "example-linux",
        ("/bin/sh", "-c", "echo hi"),
        account="agent",
        login_shell="bash",
    )
    execute.assert_awaited_once_with(args, b"")
    assert wait_for.call_args.args[1] == 30


@pytest.mark.parametrize("error", [OSError("example"), TimeoutError("example")])
@pytest.mark.usefixtures("isolated_home")
def test_probe_wraps_transport_exceptions(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    monkeypatch.setattr(ssh, "execute", AsyncMock(side_effect=error))
    with pytest.raises(
        ssh.TransportError, match="example-linux: transport failed"
    ) as caught:
        ssh.probe("example-linux", "true", account="agent", login_shell="bash")
    assert caught.value.__cause__ is error
