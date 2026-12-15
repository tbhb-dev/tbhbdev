# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# gazelle:include_pytest_conftest false

"""Tests for shared tenacity retry configurations."""

import pytest

from tbhbdev.support import retries


def _raise(error: Exception) -> None:
    raise error


def test_backoff_retries_matching_exceptions_and_caps_wait() -> None:
    sleeps: list[float] = []
    attempts = 0
    policy = retries.backoff(OSError, attempts=4, initial=0.5, maximum=1.5, jitter=0.0)

    for attempt in policy.copy(sleep=sleeps.append):
        with attempt:
            attempts += 1
            if attempts < 3:
                _raise(OSError("transient"))

    assert attempts == 3
    assert sleeps == [0.5, 1.0]

    sleeps.clear()
    exhausted = 0

    def always_fail() -> None:
        nonlocal exhausted
        exhausted += 1
        _raise(OSError("down"))

    with pytest.raises(OSError, match="down"):
        policy.copy(sleep=sleeps.append)(always_fail)

    assert exhausted == 4
    assert sleeps == [0.5, 1.0, 1.5]


def test_backoff_adds_bounded_jitter_and_stops_on_unmatched_exception() -> None:
    sleeps: list[float] = []
    policy = retries.backoff((OSError, TimeoutError))

    with pytest.raises(TimeoutError, match="timed out"):
        policy.copy(sleep=sleeps.append)(_raise, TimeoutError("timed out"))

    assert len(sleeps) == 2
    assert 0.5 <= sleeps[0] <= 1.5
    assert 1.0 <= sleeps[1] <= 2.0

    sleeps.clear()
    calls = 0

    def fail_value() -> None:
        nonlocal calls
        calls += 1
        _raise(ValueError("bad input"))

    with pytest.raises(ValueError, match="bad input"):
        policy.copy(sleep=sleeps.append)(fail_value)

    assert calls == 1
    assert sleeps == []


def test_fixed_retries_with_constant_delay() -> None:
    sleeps: list[float] = []
    calls = 0
    policy = retries.fixed(OSError, attempts=3, wait=0.25)

    for attempt in policy.copy(sleep=sleeps.append):
        with attempt:
            calls += 1
            if calls < 3:
                _raise(OSError("busy"))

    assert calls == 3
    assert sleeps == [0.25, 0.25]

    sleeps.clear()
    default_policy = retries.fixed(OSError)
    with pytest.raises(OSError, match="stuck"):
        default_policy.copy(sleep=sleeps.append)(_raise, OSError("stuck"))

    assert sleeps == [1.0, 1.0]


def test_rejects_fewer_than_one_attempt() -> None:
    with pytest.raises(ValueError, match="at least 1"):
        retries.backoff(OSError, attempts=0)
    with pytest.raises(ValueError, match="at least 1"):
        retries.fixed(OSError, attempts=0)
