"""SSH signing key validation and disposable signing agent lifecycle."""

import dataclasses
import os
import signal
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from tbhbdev import secrets
from tbhbdev.agent import credentials, process_group
from tbhbdev.agent.model import Invalid
from tbhbdev.support import host_tools
from tbhbdev.testing.builders.agent_host_example import (
    build_settings,
    constant,
    run_request,
)
from tbhbdev.testing.builders.credential_values import VALUES, reader

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from typing import BinaryIO


@pytest.fixture(autouse=True)
def fake_reader(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []
    monkeypatch.setattr(secrets, "read", reader(VALUES, calls))
    return calls


@pytest.mark.parametrize("source", ["file", "reference"])
def test_signing_key_is_loaded_over_stdin_and_agent_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, source: str, fake_reader: list[str]
) -> None:
    key = tmp_path / "disposable-key"
    subprocess.run(
        [
            "ssh-keygen",
            "-q",
            "-t",
            "ed25519",
            "-N",
            "",
            "-C",
            "example",
            "-f",
            str(key),
        ],
        check=True,
        timeout=10,
    )
    original = build_settings()
    config = dataclasses.replace(
        original,
        credentials=(
            dataclasses.replace(
                original.credentials[0],
                signing=str(key) if source == "file" else "example/signing/key",
            ),
        ),
    )
    monkeypatch.setitem(VALUES, "example/signing/key", key.read_text())
    with tempfile.TemporaryDirectory(prefix="ag-test-") as directory:
        tmpdir = Path(directory)
        delivery = credentials.deliver(run_request(), config, tmpdir)
        assert delivery.signing == key.read_text()
        assert delivery.signing is not None
        assert ("example/signing/key" in fake_reader) is (source == "reference")
        agent = credentials.signing_agent(
            delivery.signing, tmpdir, time.monotonic() + 5
        )
        try:
            env = {"SSH_AUTH_SOCK": str(tmpdir / "ssh.sock")}
            result = subprocess.check_output(
                [host_tools.resolve("ssh-add"), "-L"],
                env=env,
                text=True,
                timeout=5,
            )
            assert result.strip() == key.with_suffix(".pub").read_text().strip()
            assert agent.poll() is None
            assert {p.name for p in tmpdir.iterdir()} == {"ssh.sock", "gh", "docker"}
        finally:
            process_group.stop_started(agent.pid, 0)
            agent.wait(timeout=5)
        assert agent.returncode is not None


@pytest.mark.parametrize("exited", [False, True])
def test_signing_agent_start_failure_is_bounded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, exited: bool
) -> None:
    class Agent:
        pid = 23

        def poll(self) -> int | None:
            return 1 if exited else None

        def wait(self) -> int:
            return 1

    agent = Agent()

    def start(*_args: object, **_kwargs: object) -> Agent:
        return agent

    monkeypatch.setattr(subprocess, "Popen", start)
    stops: list[tuple[int, float]] = []

    def stop(pid: int, grace: float, reap: Callable[[], object] | None = None) -> bool:
        assert reap == agent.poll
        stops.append((pid, grace))
        return True

    monkeypatch.setattr(process_group, "stop_started", stop)
    with pytest.raises(Invalid if exited else TimeoutError) as caught:
        credentials.signing_agent("example-key", tmp_path, time.monotonic() - 1)
    assert str(caught.value) == ("run signing agent could not start" if exited else "")
    assert stops == [(23, 0)]


@pytest.mark.parametrize(
    "error",
    [None, subprocess.CalledProcessError, subprocess.TimeoutExpired, FileNotFoundError],
)
@pytest.mark.parametrize("remaining", [-1, 8])
def test_signing_delivery_uses_private_stdin_and_a_dedicated_group(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    error: type[Exception] | None,
    remaining: int,
) -> None:
    events: list[str] = []
    key = "example-key"
    socket = tmp_path / "ssh.sock"

    class Agent:
        pid = 23

        def poll(self) -> None:
            return None

        def wait(self) -> int:
            events.append("wait")
            return 0

    agent = Agent()

    def spawn(command: list[str], **kwargs: object) -> Agent:
        assert command == [
            host_tools.resolve("ssh-agent"),
            "-D",
            "-a",
            str(socket),
        ]
        assert kwargs == {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "start_new_session": True,
            "text": True,
        }
        events.append("spawn")
        return agent

    def ready(actual: object, path: Path, deadline: float) -> None:
        assert actual is agent
        assert path == socket
        assert deadline == 10
        events.append("ready")

    def add(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        assert command == [host_tools.resolve("ssh-add"), "-"]
        assert kwargs == {
            "input": key.encode(),
            "cwd": None,
            "env": {"SSH_AUTH_SOCK": str(socket)},
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "pass_fds": (),
            "check": False,
            "timeout": max(0, remaining),
        }
        events.append("add")
        if error is subprocess.TimeoutExpired:
            raise subprocess.TimeoutExpired(command, max(0, remaining))
        if error is FileNotFoundError:
            raise FileNotFoundError
        return subprocess.CompletedProcess(
            command, 1 if error is subprocess.CalledProcessError else 0
        )

    def stop(group: int, grace: float, *_args: object) -> None:
        assert (group, grace) == (23, 0)
        assert all(
            signal.getsignal(s) == signal.SIG_IGN for s in process_group.INTERRUPTS
        )
        events.append("stop")

    monkeypatch.setattr(subprocess, "Popen", spawn)
    monkeypatch.setattr(credentials, "agent_ready", ready)
    monkeypatch.setattr(subprocess, "run", add)
    monkeypatch.setattr(time, "monotonic", lambda: 10 - remaining)
    monkeypatch.setattr(process_group, "stop_started", stop)
    if error is not None:
        with pytest.raises(error):
            credentials.signing_agent(key, tmp_path, 10)
    else:
        assert credentials.signing_agent(key, tmp_path, 10) is agent
    assert events == ["spawn", "ready", "add", *(["stop", "wait"] if error else [])]


def test_signer_cleanup_denial_keeps_original_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Agent:
        pid = 23

        def poll(self) -> None:
            return None

        def wait(self) -> None:
            pytest.fail("an unproven group must not cause an unbounded wait")

    def failed(*_args: object) -> None:
        message = "startup error"
        raise Invalid(message)

    monkeypatch.setattr(subprocess, "Popen", constant(Agent()))
    monkeypatch.setattr(credentials, "agent_ready", failed)
    monkeypatch.setattr(process_group, "stop_started", constant(value=False))
    with pytest.raises(Invalid, match=r"^startup error$"):
        credentials.signing_agent("example-key", tmp_path, 10)


@pytest.mark.parametrize("expired", [False, True])
def test_signing_socket_wait_obeys_deadline_and_interval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, expired: bool
) -> None:
    socket = tmp_path / "ssh.sock"
    events: list[float] = []

    class Agent:
        def poll(self) -> None:
            return None

    agent = Agent()

    def pause(duration: float) -> None:
        assert duration == 0.01
        events.append(duration)
        socket.touch()

    monkeypatch.setattr(time, "monotonic", lambda: 10 if expired else 2)
    monkeypatch.setattr(time, "sleep", pause)
    if expired:
        with pytest.raises(TimeoutError):
            credentials.agent_ready(cast("subprocess.Popen[str]", agent), socket, 10)
    else:
        credentials.agent_ready(cast("subprocess.Popen[str]", agent), socket, 10)
    assert events == ([] if expired else [0.01])


@pytest.mark.parametrize(
    "attack",
    [
        "group",
        "world",
        "owner",
        "symlink",
        "fifo",
        "directory",
        "missing",
        "oversized",
        "unicode",
    ],
)
def test_signing_file_refuses_unsafe_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, attack: str
) -> None:
    key = tmp_path / "key"
    key.write_text("example-key")
    key.chmod(0o600)
    if attack in ("group", "world"):
        key.chmod(0o640 if attack == "group" else 0o604)
    elif attack == "owner":
        monkeypatch.setattr(os, "getuid", constant(os.getuid() + 1))
    elif attack in ("symlink", "fifo", "directory", "missing"):
        key.rename(tmp_path / "saved")
        if attack == "symlink":
            key.symlink_to(tmp_path / "saved")
        elif attack == "fifo":
            os.mkfifo(key, 0o600)
        elif attack == "directory":
            key.mkdir(mode=0o700)
    elif attack == "oversized":
        key.write_bytes(b"k" * (64 * 1024 + 1))
    else:
        key.write_bytes(b"\xff")
    original = build_settings()
    config = dataclasses.replace(
        original,
        credentials=(dataclasses.replace(original.credentials[0], signing=str(key)),),
    )
    with pytest.raises(Invalid) as caught:
        credentials.deliver(run_request(), config, tmp_path / "run")
    assert str(caught.value) == (
        "signing key file exceeds 64 KiB"
        if attack == "oversized"
        else "signing key file cannot be read"
        if attack in ("symlink", "missing", "unicode", "directory")
        else "signing key file must be an owned private regular file"
    )


@pytest.mark.parametrize("permission", [0o001, 0o002, 0o004, 0o010, 0o020, 0o040])
def test_signing_file_refuses_every_external_permission(
    tmp_path: Path, permission: int
) -> None:
    key = tmp_path / "key"
    key.write_text("example-key")
    key.chmod(0o600 | permission)
    with pytest.raises(Invalid, match="owned private regular file"):
        credentials.signing_key(str(key))


def test_signing_file_accepts_size_limit_with_safe_open_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = tmp_path / "key"
    text = "k" * (64 * 1024)
    key.write_text(text)
    key.chmod(0o600)
    original = os.open
    original_fdopen = os.fdopen
    calls: list[str] = []

    def opened(source: str, flags: int) -> int:
        assert source == str(key)
        assert flags == os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        calls.append(source)
        return original(source, flags)

    @contextmanager
    def open_binary(fd: int, mode: str) -> Generator[BinaryIO]:
        assert mode == "rb"
        with original_fdopen(fd, mode) as incoming:
            original_read = incoming.read

            def bounded(size: int) -> bytes:
                assert size == 64 * 1024 + 1
                data = original_read(size)
                assert isinstance(data, bytes)
                return data

            monkeypatch.setattr(incoming, "read", bounded)
            yield incoming

    monkeypatch.setattr(os, "open", opened)
    monkeypatch.setattr(os, "fdopen", open_binary)
    assert credentials.signing_key(str(key)) == text
    assert calls == [str(key)]
