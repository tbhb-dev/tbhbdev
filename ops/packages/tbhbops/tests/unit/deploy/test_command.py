"""Test child command budgets and transient unit cleanup."""

import io
import selectors
import signal
import subprocess
import sys

import pytest
from pytest_mock import MockerFixture

from tbhbops.deploy import command as command_module
from tbhbops.deploy.command import Command, CommandError
from tbhbops.deploy.protocol import RefusalError


def test_command_default_budgets_and_remaining_wait(
    mocker: MockerFixture,
) -> None:
    mocker.patch.object(
        command_module.time, "monotonic", return_value=100, autospec=True
    )
    capture = mocker.patch.object(
        command_module, "capture", return_value=b"result", autospec=True
    )
    popen = mocker.patch.object(subprocess, "Popen", autospec=True)
    child = popen.return_value.__enter__.return_value
    child.returncode = 0
    assert Command()(["/command"]) == b"result"
    assert capture.call_args.args == (child.stdout, child.stderr, 160, 1024**2, 1024**2)
    child.wait.assert_called_once_with(timeout=60)
    assert popen.call_args.kwargs["stdout"] == subprocess.PIPE
    assert popen.call_args.kwargs["stderr"] == subprocess.PIPE
    assert popen.call_args.kwargs["start_new_session"] is True


def test_read_output_never_requests_more_than_remaining_cap_and_one_byte(
    mocker: MockerFixture,
) -> None:
    output = bytearray(b"ab")
    read = mocker.patch.object(
        command_module.os, "read", side_effect=[b"cd", b"e"], autospec=True
    )
    assert command_module.read_output(11, output, 4, stdout=True)
    assert output == b"abcd"
    with pytest.raises(CommandError, match=r"^child stdout limit$"):
        command_module.read_output(11, output, 4, stdout=True)
    assert read.call_args_list == [mocker.call(11, 3), mocker.call(11, 1)]
    assert output == b"abcd"


def test_capture_refuses_at_deadline_even_if_output_is_ready(
    mocker: MockerFixture,
) -> None:
    stdout = mocker.Mock(spec=io.BufferedReader)
    stderr = mocker.Mock(spec=io.BufferedReader)
    stdout.fileno.return_value, stderr.fileno.return_value = 11, 12
    mocker.patch.object(
        command_module.time, "monotonic", return_value=100, autospec=True
    )
    selector = mocker.patch.object(
        command_module.selectors, "DefaultSelector", autospec=True
    )
    selected = selector.return_value.__enter__.return_value
    closed: dict[int, object] = {}
    selected.get_map.side_effect = [{11: object()}, closed]
    selected.select.side_effect = AssertionError("expired deadline polled output")
    with pytest.raises(CommandError, match=r"^child command timeout$"):
        command_module.capture(stdout, stderr, 100, 10, 10)
    selected.select.assert_not_called()


@pytest.mark.parametrize("failure", [CommandError, OSError])
def test_unit_stop_failure_blocks_compensation(
    mocker: MockerFixture,
    failure: type[Exception],
) -> None:
    child = mocker.Mock(spec=subprocess.Popen, pid=123)
    command = Command()
    kill = mocker.patch.object(command_module.os, "killpg", autospec=True)
    stop = mocker.patch.object(Command, "__call__", side_effect=failure, autospec=True)
    with pytest.raises(
        RefusalError,
        match=r"^transient unit stop unconfirmed; compensation withheld$",
    ):
        command.terminate(child, "tbhb-deploy-o11y")
    if sys.platform != "win32":
        kill.assert_called_once_with(123, signal.SIGKILL)
    child.wait.assert_called_once_with()
    stop.assert_called_once_with(
        command,
        [
            "/usr/bin/systemctl",
            "show",
            "--property=ActiveState",
            "--value",
            "tbhb-deploy-o11y",
        ],
        timeout_s=10,
    )


def test_read_output_reports_eof_without_extending_output(
    mocker: MockerFixture,
) -> None:
    output = bytearray(b"before")
    mocker.patch.object(command_module.os, "read", return_value=b"", autospec=True)
    assert command_module.read_output(11, output, 10, stdout=True) is False
    assert output == b"before"


def test_command_wait_never_extends_an_expired_budget(
    mocker: MockerFixture,
) -> None:
    mocker.patch.object(
        command_module.time, "monotonic", side_effect=[100, 161], autospec=True
    )
    mocker.patch.object(
        command_module, "capture", return_value=b"result", autospec=True
    )
    popen = mocker.patch.object(subprocess, "Popen", autospec=True)
    child = popen.return_value.__enter__.return_value
    child.returncode = 0
    assert Command()(["/command"]) == b"result"
    child.wait.assert_called_once_with(timeout=0)


def test_terminate_still_stops_unit_when_the_child_has_exited(
    mocker: MockerFixture,
) -> None:
    child = mocker.Mock(spec=subprocess.Popen, pid=123)
    mocker.patch.object(
        command_module.os, "killpg", side_effect=ProcessLookupError, autospec=True
    )
    stop = mocker.patch.object(
        Command, "__call__", return_value=b"inactive\n", autospec=True
    )
    command = Command()
    command.terminate(child, "tbhb-deploy-o11y")
    child.wait.assert_called_once_with()
    stop.assert_called_once_with(
        command,
        [
            "/usr/bin/systemctl",
            "show",
            "--property=ActiveState",
            "--value",
            "tbhb-deploy-o11y",
        ],
        timeout_s=10,
    )


@pytest.mark.parametrize("open_stream", [False, True])
def test_capture_unregisters_only_streams_that_reached_eof(
    mocker: MockerFixture, open_stream: bool
) -> None:
    stdout = mocker.Mock(spec=io.BufferedReader)
    stderr = mocker.Mock(spec=io.BufferedReader)
    stdout.fileno.return_value, stderr.fileno.return_value = 11, 12
    key = mocker.Mock(spec=selectors.SelectorKey, fd=11)
    mocker.patch.object(
        command_module.time, "monotonic", return_value=100, autospec=True
    )
    selector = mocker.patch.object(
        command_module.selectors, "DefaultSelector", autospec=True
    )
    mocker.patch.object(
        command_module, "read_output", return_value=open_stream, autospec=True
    )
    selected = selector.return_value.__enter__.return_value
    closed: dict[int, object] = {}
    selected.get_map.side_effect = [{11: object()}, closed]
    selected.select.return_value = [(key, 1)]
    assert command_module.capture(stdout, stderr, 101, 10, 10) == b""
    if open_stream:
        selected.unregister.assert_not_called()
    else:
        selected.unregister.assert_called_once_with(11)


@pytest.mark.parametrize(
    ("outputs", "reason"),
    [
        ([CommandError], "transient unit stop unconfirmed; compensation withheld"),
        ([OSError], "transient unit stop unconfirmed; compensation withheld"),
        (
            [b"active\n", CommandError],
            "transient unit stop unconfirmed; compensation withheld",
        ),
        (
            [b"active\n", b"", OSError],
            "transient unit stop unconfirmed; compensation withheld",
        ),
        (
            [b"active\n", b"", b"active\n"],
            "transient unit is not inactive; compensation withheld",
        ),
        (
            [b"active\n", b"", b"deactivating\n"],
            "transient unit is not inactive; compensation withheld",
        ),
        (
            [b"active\n", b"", b""],
            "transient unit is not inactive; compensation withheld",
        ),
    ],
)
def test_unit_stop_requires_confirmed_inactivity(
    mocker: MockerFixture, outputs: list[bytes | type[Exception]], reason: str
) -> None:
    mocker.patch.object(Command, "__call__", side_effect=outputs, autospec=True)
    with pytest.raises(RefusalError) as caught:
        Command().stop_unit("tbhb-deploy-o11y")
    assert str(caught.value) == reason


@pytest.mark.parametrize("active", [False, True])
def test_unit_stop_waits_with_bounded_commands(
    mocker: MockerFixture, active: bool
) -> None:
    unit = "tbhb-deploy-o11y"
    unit_command = Command()
    query = mocker.call(
        unit_command,
        ["/usr/bin/systemctl", "show", "--property=ActiveState", "--value", unit],
        timeout_s=10,
    )
    outputs = [b"active\n", b"", b"inactive\n"] if active else [b"inactive\n"]
    command = mocker.patch.object(
        Command, "__call__", side_effect=outputs, autospec=True
    )
    unit_command.stop_unit(unit)
    expected = [query]
    if active:
        expected.extend(
            [
                mocker.call(
                    unit_command, ["/usr/bin/systemctl", "stop", unit], timeout_s=10
                ),
                query,
            ]
        )
    assert command.call_args_list == expected
