# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for the `loops` command: parsing, then the wiring with fakes."""

import signal
import threading
from typing import TYPE_CHECKING

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev.loops import command
from tbhbdev.support.process import Outcome, Result

if TYPE_CHECKING:
    from collections.abc import Callable
    from types import FrameType

type Handler = Callable[[int, FrameType | None], None]


def fake_signals(mocker: MockerFixture) -> dict[int, Handler]:
    """Record the handlers installed instead of installing them."""
    handlers: dict[int, Handler] = {}
    mocker.patch.object(
        command.signal, "signal", autospec=True, side_effect=handlers.setdefault
    )
    return handlers


def test_parses_run_heartbeat_with_the_default_interval() -> None:
    args = command.build_parser("loops").parse_args(["run", "heartbeat"])

    assert (args.verb, args.loop, args.interval) == ("run", "heartbeat", 60.0)


def test_parses_supervise_with_a_unit_and_an_interval() -> None:
    parser = command.build_parser("loops")
    args = parser.parse_args(["supervise", "loop@1.service", "--interval", "2.5"])

    assert (args.unit, args.interval) == ("loop@1.service", 2.5)


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["run"],
        ["supervise"],
        ["supervise", "--now"],
        ["supervise", "a b"],
        ["supervise", "loop.service", "--interval", "0"],
    ],
)
def test_refuses_what_it_cannot_run(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as refused:
        command.build_parser("loops").parse_args(argv)

    assert refused.value.code == 2


def test_heartbeat_stops_cleanly_when_the_signal_handler_runs(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    handlers = fake_signals(mocker)

    def wait(stop: threading.Event, _seconds: float) -> bool:
        handlers[signal.SIGTERM](signal.SIGTERM, None)
        return stop.is_set()

    mocker.patch.object(threading.Event, "wait", autospec=True, side_effect=wait)

    assert command.main(["run", "heartbeat"], "loops") == 0
    assert set(handlers) == {signal.SIGTERM, signal.SIGINT}
    assert '"loop": "heartbeat"' in capsys.readouterr().out


def test_supervise_reads_the_version_through_the_process_helper(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_signals(mocker)
    mocker.patch.object(threading.Event, "wait", autospec=True, return_value=True)
    run = mocker.patch.object(
        command.process,
        "run",
        autospec=True,
        return_value=Result(Outcome.OK, 0, b"tbhbdev 1 (abc)\n", b""),
    )

    assert command.main(["supervise", "loop.service"], "loops") == 0
    run.assert_called_once_with(["tbhbdev", "--version"], timeout=30)
    assert '"version": "tbhbdev 1 (abc)"' in capsys.readouterr().out
