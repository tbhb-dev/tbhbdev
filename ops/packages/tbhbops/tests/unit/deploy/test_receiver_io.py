"""Verify bounded input and signal handling."""

import io
import os
import signal
import sys

import pytest
from pytest_mock import MockerFixture

from tbhbops.deploy import receiver_io
from tbhbops.deploy.protocol import RefusalError


def test_bounded_input(mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    reader, writer = os.pipe()
    os.write(writer, b"input")
    os.close(writer)
    with os.fdopen(reader) as stdin:
        mocker.patch.object(sys, "stdin", stdin)
        assert receiver_io.stream(100) == b"input"
    reader, writer = os.pipe()
    os.write(writer, b"too much")
    os.close(writer)
    with os.fdopen(reader) as stdin:
        mocker.patch.object(sys, "stdin", stdin)
        with pytest.raises(RefusalError, match=r"^stream limit$"):
            receiver_io.stream(1)
    ticks = iter((0, 301))
    mocker.patch.object(receiver_io.time, "monotonic", lambda: next(ticks))
    reader, writer = os.pipe()
    os.close(writer)
    with os.fdopen(reader) as stdin:
        mocker.patch.object(sys, "stdin", stdin)
        with pytest.raises(RefusalError, match=r"^stream deadline$"):
            receiver_io.stream(100)


def test_signal_install_and_restore_exact_handlers(
    mocker: MockerFixture,
) -> None:
    if sys.platform == "win32":
        pytest.skip("Unix signals required")
    signals = receiver_io.Signals()
    previous = [signal.SIG_DFL, signal.SIG_IGN, signal.SIG_DFL, signal.SIG_IGN]
    install = mocker.patch.object(signal, "signal", side_effect=previous, autospec=True)
    signals.start()
    assert install.call_args_list == [
        mocker.call(getattr(signal, "SIGHUP", 0), signal.SIG_IGN),
        mocker.call(getattr(signal, "SIGPIPE", 0), signal.SIG_IGN),
        mocker.call(signal.SIGTERM, signals.stop),
        mocker.call(signal.SIGINT, signals.stop),
    ]
    assert signals.original == dict(
        zip(
            (
                getattr(signal, "SIGHUP", 0),
                getattr(signal, "SIGPIPE", 0),
                signal.SIGTERM,
                signal.SIGINT,
            ),
            previous,
            strict=True,
        )
    )
    install.reset_mock()
    install.side_effect = None
    signals.restore()
    assert install.call_args_list == [
        mocker.call(number, handler) for number, handler in signals.original.items()
    ]
    signals.check()
    signals.stop(signal.SIGTERM, None)
    assert signals.stopped is True
    with pytest.raises(InterruptedError, match=r"^stop signal$"):
        signals.check()


@pytest.mark.parametrize("limit", [3, 100000])
def test_stream_selector_and_read_bounds(
    mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch, limit: int
) -> None:
    mocker.patch.object(
        receiver_io.sys,
        "stdin",
        mocker.Mock(spec=io.TextIOWrapper, **{"fileno.return_value": 31}),
    )
    selector_type = mocker.patch.object(
        receiver_io.selectors, "DefaultSelector", autospec=True
    )
    mocker.patch.object(
        receiver_io.time, "monotonic", side_effect=[10, 11, 12], autospec=True
    )
    read = mocker.patch.object(
        receiver_io.os, "read", side_effect=[b"abc", b""], autospec=True
    )
    selector = selector_type.return_value.__enter__.return_value
    selector.select.return_value = [(31, receiver_io.selectors.EVENT_READ)]
    assert receiver_io.stream(limit) == b"abc"
    selector.register.assert_called_once_with(31, receiver_io.selectors.EVENT_READ)
    assert selector.select.call_args_list == [mocker.call(299), mocker.call(298)]
    assert read.call_args_list == [
        mocker.call(31, min(65536, limit + 1)),
        mocker.call(31, min(65536, limit - 2)),
    ]


@pytest.mark.parametrize("remaining", [0, -1, 1])
def test_stream_deadline_is_fail_closed(
    mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch, remaining: int
) -> None:
    mocker.patch.object(
        receiver_io.sys,
        "stdin",
        mocker.Mock(spec=io.TextIOWrapper, **{"fileno.return_value": 31}),
    )
    selector_type = mocker.patch.object(
        receiver_io.selectors, "DefaultSelector", autospec=True
    )
    mocker.patch.object(
        receiver_io.time, "monotonic", side_effect=[0, 300 - remaining], autospec=True
    )
    read = mocker.patch.object(receiver_io.os, "read", autospec=True)
    selector = selector_type.return_value.__enter__.return_value
    selector.select.return_value = ()
    with pytest.raises(RefusalError, match=r"^stream deadline$"):
        receiver_io.stream(3)
    read.assert_not_called()
    if remaining > 0:
        selector.select.assert_called_once_with(remaining)
    else:
        selector.select.assert_not_called()
