"""Transport failures and bounds, without reaching an external host."""

import asyncio
import dataclasses
import pwd
import shlex
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, TypedDict

import pytest

from tbhbdev.agent import model, transport
from tbhbdev.agent.decisions.remote import remote_run
from tbhbdev.support import ssh
from tbhbdev.testing.builders.agent import (
    AFAKT,
    LINUX,
    settings,
    trusted_executables,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable

pytestmark = pytest.mark.usefixtures("isolated_home")  # noqa: V107


class ReadTimeout(TypedDict, total=False, closed=True):
    timeout: float


@pytest.fixture(autouse=True)
def fixed_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    trusted_executables(monkeypatch)


def fixed_reading(monkeypatch: pytest.MonkeyPatch, payload: str) -> None:
    def shell(*_args: object, **_kwargs: object) -> str:
        return payload

    monkeypatch.setattr(transport, "shell", shell)


@pytest.mark.parametrize(("timeout", "expected"), [(1.5, 1.5), (0, 0.001), (-1, 0.001)])
def test_transport_bounds(
    monkeypatch: pytest.MonkeyPatch, timeout: float, expected: float
) -> None:
    async def run(args: tuple[str, ...], data: bytes) -> tuple[int, bytes, bytes]:
        expected_argv = shlex.split(
            "/usr/bin/ssh -o BatchMode=yes -o ConnectTimeout=15 "
            "-o ServerAliveInterval=30 "
            "-o ServerAliveCountMax=3 -l agent example-linux"
        )
        assert args == (*expected_argv, "/bin/bash -c true")
        assert data == b"owner-1\nexample"
        return 0, b"example-output\xff", b""

    async def wait_for(
        future: Awaitable[tuple[int, bytes, bytes]], seconds: float
    ) -> tuple[int, bytes, bytes]:
        assert seconds == expected
        return await future

    monkeypatch.setattr(asyncio, "wait_for", wait_for)
    monkeypatch.setattr(ssh, "execute", run)
    stdin = transport.Stdin("owner-1", b"example")
    assert (
        transport.call(settings(), LINUX, ("true",), stdin, timeout=timeout)
        == "example-output\ufffd"
    )


def test_failed_fetch_shows_git_error_without_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fail(_args: tuple[str, ...], _data: bytes) -> tuple[int, bytes, bytes]:
        error = (
            "fatal: unable to access "
            "'https://x-access-token:example-secret@github.com/example-org/r.git/'"
            ": couldn't find remote ref refs/heads/example-missing\n"
        )
        return 128, b"", error.encode()

    monkeypatch.setattr(ssh, "execute", fail)
    with pytest.raises(ssh.TransportError) as caught:
        transport.call(settings(), LINUX, ("true",))
    assert isinstance(caught.value, transport.RemoteExitError)
    message = str(caught.value)
    assert message.startswith("example-linux: remote command failed (128): fatal:")
    assert "couldn't find remote ref refs/heads/example-missing" in message
    assert "example-secret" not in message


def test_failed_remote_step_shows_every_stderr_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fail(_args: tuple[str, ...], _data: bytes) -> tuple[int, bytes, bytes]:
        error = (
            "Warning: Permanently added 'github.com' to the list of known hosts.\n"
            "git@github.com: Permission denied (publickey).\n"
            "fatal: Could not read from remote repository.\n"
        )
        return 128, b"", error.encode()

    monkeypatch.setattr(ssh, "execute", fail)
    with pytest.raises(ssh.TransportError) as caught:
        transport.call(settings(), LINUX, ("true",))
    message = str(caught.value)
    assert "Permission denied (publickey)." in message
    assert "fatal: Could not read from remote repository." in message


def test_remote_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fail(_args: tuple[str, ...], _data: bytes) -> tuple[int, bytes, bytes]:
        return 255, b"private remote output", b""

    monkeypatch.setattr(ssh, "execute", fail)
    with pytest.raises(ssh.TransportError) as caught:
        transport.call(settings(), LINUX, ("true",))
    assert not isinstance(caught.value, transport.RemoteExitError)
    assert str(caught.value) == "example-linux: remote command failed (255)"


@pytest.mark.parametrize("timeout", [None, 7.5])
def test_shell_forwards_inputs(
    monkeypatch: pytest.MonkeyPatch, timeout: float | None
) -> None:
    def call(
        config: model.Settings,
        host: model.Host,
        command: tuple[str, ...],
        stdin: transport.Stdin | None,
        *,
        timeout: float,
    ) -> str:
        assert config == settings()
        assert host == LINUX
        assert command == ("/bin/sh", "-c", "example")
        assert stdin == transport.Stdin("owner-1", b"payload")
        assert timeout == (7.5 if custom else 30)
        return "output"

    custom = timeout is not None
    monkeypatch.setattr(transport, "call", call)
    kwargs: dict[str, float] = {} if timeout is None else {"timeout": timeout}
    assert (
        transport.shell(
            settings(),
            LINUX,
            "example",
            transport.Stdin("owner-1", b"payload"),
            **kwargs,
        )
        == "output"
    )


def test_shell_default_data(monkeypatch: pytest.MonkeyPatch) -> None:
    def call(
        _config: model.Settings,
        _host: model.Host,
        _command: tuple[str, ...],
        stdin: transport.Stdin | None,
        *,
        timeout: float,
    ) -> str:
        assert stdin is None
        assert timeout == 30
        return ""

    monkeypatch.setattr(transport, "call", call)
    assert transport.shell(settings(), LINUX, "true") == ""


@pytest.mark.parametrize("timeout", [None, 7.5])
@pytest.mark.parametrize("answer", [False, True])
def test_read_budget(
    monkeypatch: pytest.MonkeyPatch, timeout: float | None, answer: bool
) -> None:
    def shell(
        config: model.Settings,
        host: model.Host,
        script: str,
        stdin: transport.Stdin | None,
        *,
        timeout: float,
    ) -> str:
        assert config == settings()
        assert host == LINUX
        assert script == remote_run.read(
            "example", settings().sockets_dir, answer=answer
        )
        assert stdin == transport.Stdin("example-owner")
        assert timeout == (7.5 if custom else 30)
        return "66696e6973686564\n30\n1\n0\nanswer\n"

    custom = timeout is not None
    monkeypatch.setattr(transport, "shell", shell)
    kwargs: ReadTimeout = {} if timeout is None else {"timeout": timeout}
    assert transport.read(
        settings(),
        LINUX,
        ("example", "example-owner"),
        answer=answer,
        **kwargs,
    ) == transport.Reading("finished", 0, launched=True, session=False, text="answer\n")


def test_call_uses_fixed_connection_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    config = settings()

    async def run(args: tuple[str, ...], data: bytes) -> tuple[int, bytes, bytes]:
        expected = shlex.split(
            "/usr/bin/ssh -o BatchMode=yes -o ConnectTimeout=15 "
            "-o ServerAliveInterval=30 "
            "-o ServerAliveCountMax=3 -l agent example-linux"
        )
        assert args == (*expected, "/bin/bash -c true")
        assert data == b""
        return 0, b"", b""

    async def wait_for(
        future: Awaitable[tuple[int, bytes, bytes]], seconds: float
    ) -> tuple[int, bytes, bytes]:
        assert seconds == 30
        return await future

    monkeypatch.setattr(asyncio, "wait_for", wait_for)
    monkeypatch.setattr(ssh, "execute", run)
    assert transport.call(config, LINUX, ("true",)) == ""


def log_in(monkeypatch: pytest.MonkeyPatch, account: str) -> None:
    def getpwuid(_uid: int) -> SimpleNamespace:
        return SimpleNamespace(pw_name=account)

    monkeypatch.setattr(pwd, "getpwuid", getpwuid)


@pytest.mark.parametrize("state", [None, "", "/example/state"])
def test_a_host_for_afakt_is_this_machine(
    monkeypatch: pytest.MonkeyPatch, state: str | None
) -> None:
    async def run(args: tuple[str, ...], data: bytes) -> tuple[int, bytes, bytes]:
        assert args == (
            "/usr/bin/env",
            "-i",
            f"HOME={Path.home()}",
            "USER=agent",
            "LOGNAME=agent",
            "SHELL=/bin/bash",
            "PATH=/usr/bin:/bin:/usr/sbin:/sbin",
            *([f"XDG_STATE_HOME={state}"] if state else []),
            "/bin/bash",
            "-c",
            "cd && exec /bin/sh -c 'echo $HOME'",
        )
        assert data == b"owner-1\n"
        return 0, b"example-output", b""

    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    if state is not None:
        monkeypatch.setenv("XDG_STATE_HOME", state)
    monkeypatch.setattr(ssh, "execute", run)
    log_in(monkeypatch, "agent")
    host = dataclasses.replace(LINUX, afakt=AFAKT)
    stdin = transport.Stdin("owner-1")
    output = transport.shell(settings(), host, "echo $HOME", stdin)
    assert output == "example-output"


def test_a_host_for_afakt_refuses_another_account(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log_in(monkeypatch, "ops")
    host = dataclasses.replace(LINUX, afakt=AFAKT)
    with pytest.raises(model.Invalid, match="account 'ops' can't start it for 'agent'"):
        transport.shell(settings(), host, "true")


@pytest.mark.parametrize("rc", ["0", "1", "255", "255\n"])
@pytest.mark.parametrize("phase", ["running", "a" * 32, "running\n"])
def test_valid_status_boundaries(
    monkeypatch: pytest.MonkeyPatch, rc: str, phase: str
) -> None:
    payload = f"{phase.encode().hex()}\n{rc.encode().hex()}\n1\n0\n\0answer\tline\x1b\n"
    fixed_reading(monkeypatch, payload)
    reading = transport.read(
        settings(),
        LINUX,
        ("sample", "example-owner"),
    )
    assert reading.exit_code == int(rc)
    assert reading.phase == phase.removesuffix("\n")
    assert reading.text == "answer\tline\n"


@pytest.mark.parametrize(
    ("phase", "rc", "field"),
    [
        ("RUNNING", "30", "phase"),
        ("", "30", "phase"),
        ("a" * 33, "30", "phase"),
        ("running", "", "exit_code"),
        ("running", b"-1".hex(), "exit_code"),
        ("running", b"0000".hex(), "exit_code"),
        ("running", b"1\n0".hex(), "exit_code"),
    ],
)
def test_invalid_status_fields_have_a_named_error(
    monkeypatch: pytest.MonkeyPatch, phase: str, rc: str, field: str
) -> None:
    payload = f"{phase.encode().hex()}\n{rc}\n1\n0\n"
    fixed_reading(monkeypatch, payload)
    with pytest.raises(model.Invalid, match=f"^sample: {field}=invalid$"):
        transport.read(
            settings(),
            LINUX,
            ("sample", "example-owner"),
        )


def test_collision_is_not_a_transport_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    async def refuse(_args: tuple[str, ...], _data: bytes) -> tuple[int, bytes, bytes]:
        return 73, b"untrusted output", b""

    monkeypatch.setattr(ssh, "execute", refuse)
    with pytest.raises(transport.CollisionError) as caught:
        transport.call(settings(), LINUX, ("true",))
    assert str(caught.value) == "example-linux: run name collision"
    assert not isinstance(caught.value, ssh.TransportError)


@pytest.mark.parametrize(("answer", "idle"), [("1\n", True), ("0\n", False)])
def test_log_idle_reads_the_probe_answer(
    monkeypatch: pytest.MonkeyPatch, answer: str, idle: bool
) -> None:
    def shell(
        _config: model.Settings,
        _host: model.Host,
        script: str,
        stdin: transport.Stdin | None,
    ) -> str:
        assert script == remote_run.log_idle("sample", 2)
        assert stdin == transport.Stdin("example-owner")
        return answer

    monkeypatch.setattr(transport, "shell", shell)
    target = ("sample", "example-owner")
    assert transport.log_idle(settings(), LINUX, target) is idle


@pytest.mark.parametrize("session", ["0", "1"])
def test_read_absent_rc_and_default_view(
    monkeypatch: pytest.MonkeyPatch, session: str
) -> None:
    def shell(
        _config: model.Settings,
        _host: model.Host,
        script: str,
        stdin: transport.Stdin | None,
        *,
        timeout: float,
    ) -> str:
        assert script == remote_run.read("sample", settings().sockets_dir, answer=False)
        assert stdin == transport.Stdin("example-owner")
        assert timeout == 30
        return f"72756e6e696e67\n-\n0\n{session}\n"

    monkeypatch.setattr(transport, "shell", shell)
    assert transport.read(
        settings(),
        LINUX,
        ("sample", "example-owner"),
    ) == transport.Reading(
        "running", None, launched=False, session=session == "1", text=""
    )


@pytest.mark.parametrize("field", ["phase", "exit_code"])
def test_read_invalid_utf8_status(monkeypatch: pytest.MonkeyPatch, field: str) -> None:
    phase = "ff" if field == "phase" else b"finished".hex()
    rc = "ff" if field == "exit_code" else "30"
    fixed_reading(monkeypatch, f"{phase}\n{rc}\n0\n0\n")
    with pytest.raises(model.Invalid, match=f"^sample: {field}=invalid$"):
        transport.read(
            settings(),
            LINUX,
            ("sample", "example-owner"),
        )


def test_read_terminal_uses_terminal_script(monkeypatch: pytest.MonkeyPatch) -> None:
    def shell(_c: object, _h: object, script: str, *_a: object, **_kw: object) -> str:
        assert script == remote_run.terminal("sample", settings().sockets_dir)
        return '656e646564\n30\n1\n0\n{"outcome":"success"}\n'

    monkeypatch.setattr(transport, "shell", shell)
    got = transport.read(settings(), LINUX, ("sample", "example-owner"), terminal=True)
    assert got.text == '{"outcome":"success"}\n'
