# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for bounded SSH execution without a remote connection."""

import asyncio
from typing import TYPE_CHECKING

import pytest

from tbhbdev.support import ssh

if TYPE_CHECKING:
    from pytest_mock import MockerFixture


class FakeProcess:
    def __init__(self, returncode: int, streams: tuple[bytes, bytes]) -> None:
        self.returncode = returncode
        self.streams = streams
        self.sent: list[bytes] = []

    async def communicate(self, data: bytes) -> tuple[bytes, bytes]:
        self.sent.append(data)
        return self.streams


@pytest.fixture(autouse=True)
def fixed_ssh(mocker: MockerFixture) -> None:
    mocker.patch.object(ssh, "executable", autospec=True, return_value="/usr/bin/ssh")


@pytest.mark.parametrize("exit_code", [0, 9])
def test_execute_forwards_stdin_and_preserves_result(
    mocker: MockerFixture, exit_code: int
) -> None:
    streams = (b"out", b"err")
    process = FakeProcess(exit_code, streams)
    spawn = mocker.patch.object(
        asyncio, "create_subprocess_exec", autospec=True, return_value=process
    )

    args = ("ssh", "example-linux")
    assert asyncio.run(ssh.execute(args, b"input")) == (exit_code, *streams)
    pipe = asyncio.subprocess.PIPE
    spawn.assert_awaited_once_with(*args, stdin=pipe, stdout=pipe, stderr=pipe)
    assert process.sent == [b"input"]


@pytest.mark.usefixtures("isolated_home")
def test_probe_preserves_nonzero_status_and_uses_default_timeout(
    mocker: MockerFixture,
) -> None:
    result = (7, b"out\n", b"err\n")
    execute = mocker.patch.object(ssh, "execute", autospec=True, return_value=result)
    wait_for = mocker.patch.object(
        asyncio, "wait_for", autospec=True, side_effect=asyncio.wait_for
    )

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
    mocker: MockerFixture, error: Exception
) -> None:
    mocker.patch.object(ssh, "execute", autospec=True, side_effect=error)
    with pytest.raises(
        ssh.TransportError, match="example-linux: transport failed"
    ) as caught:
        ssh.probe("example-linux", "true", account="agent", login_shell="bash")
    assert caught.value.__cause__ is error
