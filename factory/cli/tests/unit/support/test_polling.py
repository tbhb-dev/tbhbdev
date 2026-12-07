"""Tests for the deadline polling loop."""

import time
from typing import TYPE_CHECKING

from tbhbdev.support import polling

if TYPE_CHECKING:
    import pytest


def test_until_checks_once_after_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(time, "monotonic", lambda: 10)
    checks: list[int] = []

    def condition() -> bool:
        checks.append(1)
        return True

    assert polling.until(condition, deadline=0, interval=1) is True
    assert checks == [1]


def test_until_sleeps_the_interval_until_the_condition_holds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(time, "monotonic", lambda: 0)
    monkeypatch.setattr(time, "sleep", sleeps.append)
    answers = iter([False, False, True])

    assert polling.until(lambda: next(answers), deadline=5, interval=0.25) is True
    assert sleeps == [0.25, 0.25]


def test_until_returns_false_at_the_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    now = iter([0, 1, 2])
    monkeypatch.setattr(time, "monotonic", lambda: next(now))
    monkeypatch.setattr(time, "sleep", sleeps.append)

    assert polling.until(lambda: False, deadline=2, interval=3) is False
    assert sleeps == [3, 3]
