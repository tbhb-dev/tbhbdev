# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Verify real child process budgets, process groups, and transient unit cleanup."""

import os
import subprocess
import sys
import time
from typing import BinaryIO, TypedDict, Unpack, override

import pytest
from pytest_mock import MockerFixture

from tbhbops.deploy.command import Command, CommandError


class ChildOptions(TypedDict, total=False, closed=True):
    stdin: BinaryIO
    stdout: int
    stderr: int
    env: dict[str, str]
    start_new_session: bool


@pytest.fixture(autouse=True)
def real_command_children_have_private_groups(
    mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = subprocess.Popen

    def spawn(
        argv: list[str], **options: Unpack[ChildOptions]
    ) -> subprocess.Popen[bytes]:
        child = original(argv, **options)
        if sys.platform != "win32":
            try:
                group = os.getpgid(child.pid)
            except ProcessLookupError:
                # A short-lived child may exit before the parent checks it.
                assert child.poll() is not None
            else:
                if group != child.pid:
                    # Kill the individual child before a bad group can hang a cap
                    # or timeout test. The test verifies the real kernel group.
                    child.kill()
                    child.communicate()
                    pytest.fail("command child has no private process group")
        return child

    mocker.patch.object(subprocess, "Popen", spawn)


def test_command_empty_environment(
    mocker: MockerFixture,
) -> None:
    script = "import os,sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"
    popen = mocker.patch.object(
        subprocess, "Popen", wraps=subprocess.Popen, autospec=True
    )
    assert (
        Command()([sys.executable, "-S", "-c", script], b"input", timeout_s=1)
        == b"input"
    )
    assert popen.call_args.kwargs["env"] == {}
    assert popen.call_args.kwargs["start_new_session"] is True
    assert Command()(["/usr/bin/env"], timeout_s=1) == b""
    with pytest.raises(CommandError, match=r"^child command failed$"):
        Command()([sys.executable, "-c", "import sys; sys.exit(1)"], timeout_s=1)


@pytest.mark.parametrize("descriptor", [1, 2])
def test_command_caps_each_stream(descriptor: int) -> None:
    script = f"import os;\nwhile True: os.write({descriptor}, b'x' * 4096)"
    reason = "child stdout limit" if descriptor == 1 else "child stderr limit"
    started = time.monotonic()
    with pytest.raises(CommandError, match="^" + reason + "$"):
        Command()(
            [sys.executable, "-c", script],
            timeout_s=1,
            stdout_limit=1024,
            stderr_limit=2048,
        )
    assert time.monotonic() - started < 3


@pytest.mark.parametrize("closed", [False, True])
def test_command_deadline_also_applies_after_output_closes(closed: bool) -> None:
    script = (
        "import os; os.close(1); os.close(2); " if closed else ""
    ) + "import time; time.sleep(10)"
    started = time.monotonic()
    with pytest.raises(CommandError, match=r"^child command timeout$"):
        Command()([sys.executable, "-c", script], timeout_s=0.1)
    assert time.monotonic() - started < 3


@pytest.mark.parametrize("budget", ["cap", "timeout"])
def test_command_budget_stops_transient_unit(budget: str) -> None:
    stops: list[tuple[list[str], dict[str, object]]] = []

    class RecordingCommand(Command):
        @override
        def __call__(
            self,
            argv: list[str],
            data: bytes | None = None,
            *,
            timeout_s: float = 60,
            stdout_limit: int = 1024**2,
            stderr_limit: int = 1024**2,
            unit: str | None = None,
        ) -> bytes:
            if argv[0] == "/usr/bin/systemctl":
                stops.append(
                    (
                        argv,
                        {
                            "timeout_s": timeout_s,
                            "stdout_limit": stdout_limit,
                            "stderr_limit": stderr_limit,
                        },
                    )
                )
                return b"active\n" if len(stops) == 1 else b"inactive\n"
            return super().__call__(
                argv,
                data,
                timeout_s=timeout_s,
                stdout_limit=stdout_limit,
                stderr_limit=stderr_limit,
                unit=unit,
            )

    reason = "child stdout limit" if budget == "cap" else "child command timeout"
    script = (
        "print('too much')"
        if budget == "cap"
        else "import os,time; os.close(1); os.close(2); time.sleep(10)"
    )
    with pytest.raises(CommandError, match="^" + reason + "$"):
        RecordingCommand()(
            [sys.executable, "-c", script],
            stdout_limit=1,
            timeout_s=1 if budget == "cap" else 0.1,
            unit="tbhb-deploy-o11y",
        )
    show = [
        "/usr/bin/systemctl",
        "show",
        "--property=ActiveState",
        "--value",
        "tbhb-deploy-o11y",
    ]
    budget_args = {"timeout_s": 10, "stdout_limit": 1024**2, "stderr_limit": 1024**2}
    assert stops == [
        (show, budget_args),
        (["/usr/bin/systemctl", "stop", "tbhb-deploy-o11y"], budget_args),
        (show, budget_args),
    ]


def test_command_empty_stdin_and_independent_stream_boundaries() -> None:
    echo = [
        sys.executable,
        "-c",
        "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())",
    ]
    assert Command()(echo, timeout_s=1) == b""
    assert Command()(echo, b"", timeout_s=1) == b""
    script = "import os; os.write(1,b'ab'); os.write(2,b'data')"
    assert (
        Command()(
            [sys.executable, "-c", script], stdout_limit=2, stderr_limit=4, timeout_s=1
        )
        == b"ab"
    )
    for stdout_limit, stderr_limit, reason in [
        (1, 4, "child stdout limit"),
        (2, 3, "child stderr limit"),
    ]:
        with pytest.raises(CommandError, match="^" + reason + "$"):
            Command()(
                [sys.executable, "-c", script],
                stdout_limit=stdout_limit,
                stderr_limit=stderr_limit,
                timeout_s=1,
            )
