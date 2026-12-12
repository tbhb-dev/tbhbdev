"""Test condition polling with a deterministic clock."""

import pytest

from tbhbdev.support import polling


def test_until_checks_once_after_deadline() -> None:
    sleeps: list[float] = []
    clock = {"monotonic": lambda: 10, "sleep": sleeps.append}
    checks: list[int] = []

    def condition() -> bool:
        checks.append(1)
        return True

    assert polling.until(condition, deadline=0, interval=1, **clock) is True
    assert checks == [1]


def test_until_sleeps_the_interval_until_the_condition_holds() -> None:
    sleeps: list[float] = []
    clock = {"monotonic": lambda: 0, "sleep": sleeps.append}
    answers = iter([False, False, True])

    assert (
        polling.until(lambda: next(answers), deadline=5, interval=0.25, **clock) is True
    )
    assert sleeps == [0.25, 0.25]


def test_until_returns_false_at_the_deadline() -> None:
    sleeps: list[float] = []
    now = iter([0, 1, 2])
    clock = {"monotonic": lambda: next(now), "sleep": sleeps.append}

    assert polling.until(lambda: False, deadline=2, interval=3, **clock) is False
    assert sleeps == [3, 3]


def test_until_propagates_a_condition_error_without_sleeping() -> None:
    sleeps: list[float] = []

    def failed() -> bool:
        message = "probe failed"
        raise ValueError(message)

    with pytest.raises(ValueError, match="probe failed"):
        polling.until(failed, deadline=5, interval=1, sleep=sleeps.append)
    assert sleeps == []
